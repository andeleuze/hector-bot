"""End-to-end bot test — boots the real long-poll loop, drives updates through
the actual dispatch path, then kills it.

Only the two external network boundaries are stubbed: Telegram's HTTP surface
(``_get_updates`` / ``_send`` / ``_send_photo``) and the Gemini call
(``run_turn``). Everything in between — the poll loop, the allowlist, ``/start``,
question dispatch, per-chat memory, the QR follow-up and the cancellation
shutdown — runs for real. No pytest-asyncio: the scenario is driven with
``asyncio.run`` inside a sync test.
"""

import asyncio
import contextlib
from dataclasses import replace

from hector import bot

_CHAT_ID = 777
# A reply carrying exactly one Google Maps link → the loop must follow up with a
# QR photo (see bot._maybe_send_qr).
_STUB_REPLY = "Le PS est ici : https://www.google.com/maps?q=48.27,-3.56 (120 m)"


def _msg(text: str) -> dict:
    return {
        "update_id": 0,  # overwritten per update below
        "message": {
            "chat": {"id": _CHAT_ID},
            "from": {"username": "operateur"},
            "text": text,
        },
    }


def test_bot_boots_dispatches_and_shuts_down(monkeypatch):
    # Authorise our fake chat (Settings is a frozen dataclass → rebuild it).
    monkeypatch.setattr(
        bot, "settings", replace(bot.settings, allowed_chat_ids=frozenset({str(_CHAT_ID)}))
    )

    sent: list[tuple[int, str]] = []
    photos: list[tuple[int, bytes, str]] = []

    async def fake_send(chat_id, text):
        sent.append((chat_id, text))

    async def fake_send_photo(chat_id, png, caption):
        photos.append((chat_id, png, caption))

    async def fake_run_turn(convo, context=None):
        return _STUB_REPLY, {"tokens_in": 1, "tokens_out": 1, "model": "stub"}

    # Feed exactly two updates on the first poll, then idle forever (until we
    # cancel). Update ids must advance so the loop's offset bookkeeping is real.
    updates = [_msg("/start"), _msg("PS le plus proche de la scène Glenmor ?")]
    for i, upd in enumerate(updates, start=1):
        upd["update_id"] = i
    polls = {"n": 0}

    async def fake_get_updates(offset):
        polls["n"] += 1
        if polls["n"] == 1:
            return updates
        await asyncio.sleep(0.01)  # idle poll — yield so cancellation lands here
        return []

    monkeypatch.setattr(bot, "_get_updates", fake_get_updates)
    monkeypatch.setattr(bot, "_send", fake_send)
    monkeypatch.setattr(bot, "_send_photo", fake_send_photo)
    monkeypatch.setattr(bot, "run_turn", fake_run_turn)
    monkeypatch.setattr(bot, "_append_log", lambda *a, **k: None)  # no log.txt writes
    bot.reset_memory()

    async def scenario():
        task = asyncio.create_task(bot.loop())  # start the bot
        # Wait (≤5s) for both replies + the QR follow-up to land.
        for _ in range(500):
            if len(sent) >= 2 and photos:
                break
            await asyncio.sleep(0.01)
        task.cancel()  # kill the bot
        with contextlib.suppress(asyncio.CancelledError):
            await task
        return task

    task = asyncio.run(scenario())

    # It shut down on cancellation (loop() re-raises CancelledError cleanly).
    assert task.cancelled()

    # /start reply went to the right chat and advertises the four examples.
    assert sent, "bot came up but never replied"
    start_chat, start_text = sent[0]
    assert start_chat == _CHAT_ID
    assert "Hector" in start_text
    for example in ("Protection Civile", "safe zone", "Kerouac", "crêperie", "VHSS", "bouchons"):
        assert example in start_text

    # The question was dispatched through run_turn and the reply relayed.
    assert sent[1] == (_CHAT_ID, _STUB_REPLY)

    # The single Maps link triggered exactly one QR photo, a real PNG.
    assert len(photos) == 1
    photo_chat, png, _caption = photos[0]
    assert photo_chat == _CHAT_ID
    assert png[:8] == b"\x89PNG\r\n\x1a\n"


def test_bot_refuses_unknown_chat(monkeypatch):
    """A non-allowlisted chat sending a real question gets the onboarding refusal
    (quoting its id) and never reaches the agent."""
    monkeypatch.setattr(
        bot, "settings", replace(bot.settings, allowed_chat_ids=frozenset())
    )

    sent: list[tuple[int, str]] = []

    async def fake_send(chat_id, text):
        sent.append((chat_id, text))

    async def boom(*a, **k):  # run_turn must never be called for a denied chat
        raise AssertionError("agent reached for an unauthorised chat")

    upd = _msg("Où se trouve la safe zone ?")
    upd["update_id"] = 1
    polls = {"n": 0}

    async def fake_get_updates(offset):
        polls["n"] += 1
        if polls["n"] == 1:
            return [upd]
        await asyncio.sleep(0.01)
        return []

    monkeypatch.setattr(bot, "_get_updates", fake_get_updates)
    monkeypatch.setattr(bot, "_send", fake_send)
    monkeypatch.setattr(bot, "run_turn", boom)
    bot.reset_memory()

    async def scenario():
        task = asyncio.create_task(bot.loop())
        for _ in range(500):
            if sent:
                break
            await asyncio.sleep(0.01)
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    asyncio.run(scenario())

    assert sent, "no refusal sent"
    chat_id, text = sent[0]
    assert chat_id == _CHAT_ID
    assert str(_CHAT_ID) in text  # the onboarding path quotes the chat id
