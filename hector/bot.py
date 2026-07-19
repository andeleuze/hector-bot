"""The Telegram bridge: long-poll loop, per-chat memory, GPS position, QR codes.

Extracted from palamedes.telegram_protec. Text in, text out (+ a QR photo when
the answer carries exactly one Google Maps link). The allowlist is the security
model: unknown chats get a refusal quoting their chat id (the onboarding path).
"""

import asyncio
import io
import json
import logging
import re
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import segno

from hector.agent import AgentUnavailable, run_turn
from hector.config import settings

logger = logging.getLogger(__name__)

MAX_TURNS = 20  # ~10 exchanges of per-chat memory
IDLE_EXPIRY_SECONDS = 3600
LOCATION_TTL_SECONDS = 900
_LONGPOLL_TIMEOUT = 50
_HTTP_TIMEOUT = _LONGPOLL_TIMEOUT + 10
_ERROR_BACKOFF = 3.0

_MAPS_URL_RE = re.compile(r"https://www\.google\.com/maps\?q=[0-9.,\-]+")


@dataclass
class ChatState:
    contents: deque = field(default_factory=lambda: deque(maxlen=MAX_TURNS))
    last_activity: float = 0.0
    pending_location: dict | None = None


_memory: dict[int, ChatState] = {}


def reset_memory() -> None:
    _memory.clear()


def _sweep_idle() -> None:
    now = time.monotonic()
    for st in _memory.values():
        if st.contents and now - st.last_activity > IDLE_EXPIRY_SECONDS:
            st.contents.clear()
            st.pending_location = None


def _get_state(chat_id: int) -> ChatState:
    _sweep_idle()
    st = _memory.get(chat_id)
    if st is None:
        st = ChatState()
        _memory[chat_id] = st
    st.last_activity = time.monotonic()
    return st


def _build_convo(state: ChatState) -> list[dict]:
    convo = list(state.contents)
    while convo and convo[0].get("role") == "model":
        convo.pop(0)
    return convo


# --------------------------------------------------------------------------- #
# Messages
# --------------------------------------------------------------------------- #
def _denied_message(chat_id: int) -> str:
    return (
        "👋 Bonjour ! Ce bot est réservé aux équipes autorisées. Communique cet "
        f"identifiant de chat à l'administrateur pour être ajouté : {chat_id}"
    )


def _start_message(chat_id: int, allowed: bool) -> str:
    if allowed:
        return (
            "👋 Salut la Protec ! Je suis Hector, de la cellule Analyse & "
            "Anticipation. Je localise les structures du site (poste de "
            "secours, scène, WC, parking, portail…) avec un lien Google Maps, "
            "et je connais le programme : concerts, restauration, stands pour "
            "les festivaliers, horaires du site.\n\n"
            "Par exemple :\n"
            "• « Où se trouve le PC Protection Civile ? »\n"
            "• « Où se trouve la safe zone site ? »\n"
            "• « Où sont les toilettes les plus proches du PS Kerouac ? »\n"
            "• « Qui joue ce soir sur Kerouac ? »\n"
            "• « À quelle heure ouvre la crêperie ? »\n"
            "• « Où se trouve le stand VHSS ? »\n"
            "• « Où trouver des bouchons d'oreilles ? »\n\n"
            "📎 Astuce : envoie ta position GPS (trombone → Position) puis "
            "demande « WC les plus proches ? ».\n"
            "⚠️ Les distances indiquées sont à vol d'oiseau.\n\n"
            "Bon poste !\n— PCMS x Protec"
        )
    return (
        "👋 Je suis Hector, le Protec bot (localisation des structures du "
        "site). Ton chat n'est pas encore autorisé. Donne cet identifiant à "
        f"l'administrateur pour être ajouté : {chat_id}"
    )


# --------------------------------------------------------------------------- #
# Telegram HTTP
# --------------------------------------------------------------------------- #
def _base() -> str:
    return f"https://api.telegram.org/bot{settings.telegram_bot_token}"


async def _get_updates(offset: int | None) -> list[dict]:
    params: dict = {
        "timeout": _LONGPOLL_TIMEOUT,
        "allowed_updates": json.dumps(["message"]),
    }
    if offset is not None:
        params["offset"] = offset
    async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT) as client:
        resp = await client.get(f"{_base()}/getUpdates", params=params)
        resp.raise_for_status()
        data = resp.json()
    if not data.get("ok"):
        logger.warning("getUpdates not ok: %s", data)
        return []
    return data.get("result", [])


async def _send(chat_id: int, text: str) -> None:
    async with httpx.AsyncClient(timeout=15.0) as client:
        try:
            resp = await client.post(
                f"{_base()}/sendMessage", json={"chat_id": chat_id, "text": text}
            )
            resp.raise_for_status()
        except Exception:
            logger.exception("sendMessage failed for chat %s", chat_id)


async def _send_photo(chat_id: int, png: bytes, caption: str) -> None:
    async with httpx.AsyncClient(timeout=15.0) as client:
        try:
            resp = await client.post(
                f"{_base()}/sendPhoto",
                data={"chat_id": chat_id, "caption": caption},
                files={"photo": ("qr.png", png, "image/png")},
            )
            resp.raise_for_status()
        except Exception:
            logger.exception("sendPhoto failed for chat %s", chat_id)


# --------------------------------------------------------------------------- #
# QR follow-up
# --------------------------------------------------------------------------- #
# One human-readable block per request, appended next to the .env.
LOG_PATH = Path(__file__).resolve().parent.parent / "log.txt"


def _append_log(
    sender: str, question: str, reply: str, elapsed_s: float, usage: dict
) -> None:
    """Append one entry to log.txt: who asked what, the answer, the response
    time, the token spend and the Gemini model. Best-effort."""
    try:
        stamp = datetime.now(ZoneInfo("Europe/Paris")).strftime("%Y-%m-%d %H:%M:%S")
        entry = (
            f"[{stamp}] de: {sender} | {elapsed_s:.1f}s | "
            f"tokens in: {usage.get('tokens_in', 0)} | "
            f"tokens out: {usage.get('tokens_out', 0)} | "
            f"modèle: {usage.get('model', '?')}\n"
            f"Q: {question}\n"
            f"R: {reply}\n"
            "---\n"
        )
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(entry)
    except Exception:
        logger.exception("log.txt append failed")


def _qr_png(url: str) -> bytes:
    buf = io.BytesIO()
    segno.make(url, error="m").save(buf, kind="png", scale=8, border=2)
    return buf.getvalue()


async def _maybe_send_qr(chat_id: int, reply: str) -> None:
    """Exactly ONE Maps link in the reply → follow up with its QR code (the
    secouriste shows their screen; the festival-goer scans it)."""
    links = list(dict.fromkeys(_MAPS_URL_RE.findall(reply)))
    if len(links) != 1:
        return
    try:
        png = _qr_png(links[0])
    except Exception:
        logger.exception("QR generation failed")
        return
    await _send_photo(
        chat_id,
        png,
        "📱 À faire scanner au festivalier — ouvre l'itinéraire dans Google Maps.",
    )


# --------------------------------------------------------------------------- #
# Dispatch
# --------------------------------------------------------------------------- #
async def _handle_update(upd: dict) -> None:
    msg = upd.get("message")
    if not msg:
        return
    chat_id = (msg.get("chat") or {}).get("id")
    if chat_id is None:
        return

    allowed = str(chat_id) in settings.allowed_chat_ids
    text_in = (msg.get("text") or "").strip()

    if text_in.startswith("/start"):
        await _send(chat_id, _start_message(chat_id, allowed))
        return
    if not allowed:
        await _send(chat_id, _denied_message(chat_id))
        return
    if text_in.startswith("/reset"):
        state = _get_state(chat_id)
        state.contents.clear()
        state.pending_location = None
        await _send(chat_id, "🧹 Contexte de conversation effacé.")
        return

    if msg.get("location"):
        loc = msg["location"]
        state = _get_state(chat_id)
        state.pending_location = {
            "lat": loc["latitude"],
            "lng": loc["longitude"],
            "ts": time.monotonic(),
        }
        await _send(
            chat_id,
            "📍 Position enregistrée. Demande-moi ce qui est le plus proche — "
            "ex. « PS le plus proche ? », « WC les plus proches ? ».",
        )
        return

    if not text_in:
        await _send(
            chat_id,
            "Je ne comprends que le texte (et ta position GPS) — décris la "
            "structure que tu cherches.",
        )
        return

    state = _get_state(chat_id)
    shared = None
    if state.pending_location:
        if time.monotonic() - state.pending_location["ts"] <= LOCATION_TTL_SECONDS:
            shared = {
                "lat": state.pending_location["lat"],
                "lng": state.pending_location["lng"],
            }
    note = ""
    if shared:
        note = (
            f"\n\n[Position GPS partagée par l'opérateur : {shared['lat']}, "
            f"{shared['lng']}]"
        )
    convo = _build_convo(state) + [
        {"role": "user", "parts": [{"text": text_in + note}]}
    ]

    t0 = time.perf_counter()
    try:
        reply, usage = await run_turn(convo, context={"shared_location": shared})
    except AgentUnavailable:
        await _send(chat_id, "Le bot est momentanément indisponible. Réessaie.")
        return
    except Exception:
        logger.exception("Turn failed for chat %s", chat_id)
        await _send(chat_id, "Désolé, une erreur est survenue.")
        return

    state.contents.append({"role": "user", "parts": [{"text": text_in}]})
    state.contents.append({"role": "model", "parts": [{"text": reply}]})
    elapsed = time.perf_counter() - t0
    frm = msg.get("from") or {}
    sender = frm.get("username") or frm.get("first_name") or str(chat_id)
    logger.info("chat %s Q: %.80r → A: %.80r", chat_id, text_in, reply)
    _append_log(sender, text_in, reply, elapsed, usage)
    await _send(chat_id, reply)
    await _maybe_send_qr(chat_id, reply)


async def loop() -> None:
    """Long-poll Telegram forever."""
    offset: int | None = None
    logger.info("Hector bridge started")
    while True:
        try:
            updates = await _get_updates(offset)
            for upd in updates:
                offset = upd["update_id"] + 1
                await _handle_update(upd)
        except asyncio.CancelledError:
            logger.info("Hector bridge stopped")
            raise
        except Exception:
            logger.exception("Poll cycle failed")
            await asyncio.sleep(_ERROR_BACKOFF)
