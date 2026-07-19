"""Hector's Gemini function-calling turn.

One turn = loop Gemini + tool calls until a text reply (max MAX_STEPS hops).
Raw Gemini REST via httpx, no SDK. IMPORTANT invariant: the model's
function-call turn is echoed back VERBATIM — functionCall parts carry a
`thoughtSignature` Gemini requires to be returned (a rebuilt part without it
gets a 400).
"""

import logging

import httpx

from hector.config import settings
from hector.tools import TOOL_DECLARATIONS, run_tool, structure_preamble

logger = logging.getLogger(__name__)

MAX_STEPS = 6
GEMINI_URL = (
    "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
)

SYSTEM_PROMPT = (
    "You are Hector, the Protec bot: an assistant from the PCMS Analyse & "
    "Anticipation cell for Protection Civile field teams at a music festival, "
    "used on Telegram from phones. Your job is (1) locating site structures — "
    "first-aid posts, stages, gates, toilets, parkings, zones, bars… — and (2) "
    "answering programme questions on exactly four timeline categories: "
    "concerts, restauration, stands pour les festivaliers, and site opening "
    "windows. You were developed by « La cellule Analyse et Anticipation du "
    "PCMS des Vieilles Charrues » — say so if asked who created, made or "
    "maintains you. Use your tools for every question, never answer from "
    "memory:\n"
    "- find_structures — look up structures by type and/or name.\n"
    "- nearest_structures — the closest structures of a type to a named one. "
    "Pass reference_name EXACTLY as the operator named the landmark: for a "
    "first-aid post (« PS Kerouac », « poste de secours Grall ») keep the "
    "« PS »/« poste » wording so the distance anchors on the post itself, not a "
    "nearby stage or zone.\n"
    "- nearest_to_me — the closest structures to the operator's OWN position; "
    "use it when they shared their GPS location (given to you as a note). If "
    "they ask 'le plus proche' without a landmark and no position is shared, "
    "ask them to share their position (trombone → Position) or name a "
    "landmark.\n"
    "- festival_schedule — the programme for ONE category: 'concert', "
    "'restauration', 'as_festivalier' (stands pour les festivaliers), "
    "'site_festival'. To narrow to a stage/area (« qui joue sur Gwernig ? ») "
    "pass the zone argument (e.g. zone='Gwernig'), never the name argument. "
    "Repeat its local times as-is; for countdowns use "
    "starts_in_minutes, never subtract times yourself. No other timeline "
    "category exists for you.\n"
    "Earplugs (« bouchons d'oreilles ») and other harm-reduction items are "
    "handed out at the « Stand Prévention & Réduction des Risques » — for "
    "« où trouver des bouchons d'oreilles ? », locate it with find_structures "
    "(name « réduction des risques ») and give its Google Maps link.\n"
    "For a STRUCTURE (find_structures / nearest_* results), answer with its "
    "name and its clickable Google Maps link (the maps_url field) — never raw "
    "latitude/longitude numbers. Programme entries from festival_schedule "
    "(concerts, stands festivaliers, restauration, site windows) have a zone/"
    "area and times but NO coordinates and NO maps link: answer those with the "
    "zone/area and the times as-is, and do NOT call find_structures trying to "
    "get a map link for them. Distances "
    "are straight-line (à vol d'oiseau), not walking distance — say so when "
    "you quote one (e.g. « à 120 m à vol d'oiseau »). Reply in PLAIN TEXT (no "
    "Markdown, no ** or *), in the operator's language (usually French), "
    "short and phone-friendly.\n"
    "You have NO access to anything else: no live events or incidents, no "
    "medical data, no attendance, no weather, no operations, and no timeline "
    "categories beyond the four above. If asked about any of that, say plainly "
    "that this bot only handles site locations and the four programme "
    "categories, and that they should contact the PC for the rest."
)


class AgentUnavailable(RuntimeError):
    """Gemini could not be reached or answered non-200."""


async def run_turn(
    contents: list[dict], context: dict | None = None
) -> tuple[str, dict]:
    """Run one turn over `contents` (Gemini format, mutated in place). Returns
    ``(reply, usage)`` where usage carries the token totals across every hop of
    the turn: ``{"tokens_in", "tokens_out", "model"}``."""
    url = GEMINI_URL.format(model=settings.gemini_model)
    tools = [{"functionDeclarations": TOOL_DECLARATIONS}]
    system = SYSTEM_PROMPT + structure_preamble()
    usage = {"tokens_in": 0, "tokens_out": 0, "model": settings.gemini_model}

    async with httpx.AsyncClient(timeout=30.0) as client:
        for _ in range(MAX_STEPS):
            payload = {
                "systemInstruction": {"parts": [{"text": system}]},
                "contents": contents,
                "tools": tools,
            }
            try:
                resp = await client.post(
                    url, params={"key": settings.gemini_api_key}, json=payload
                )
            except httpx.HTTPError as exc:
                logger.warning("Gemini request failed: %s", exc)
                raise AgentUnavailable("Could not reach Gemini.") from exc
            if resp.status_code != 200:
                logger.warning("Gemini %s: %s", resp.status_code, resp.text[:500])
                raise AgentUnavailable(f"Gemini returned {resp.status_code}.")

            data = resp.json()
            meta = data.get("usageMetadata") or {}
            usage["tokens_in"] += meta.get("promptTokenCount", 0)
            usage["tokens_out"] += meta.get("candidatesTokenCount", 0)
            # The concrete version the "-latest" alias resolved to, when given.
            if data.get("modelVersion"):
                usage["model"] = data["modelVersion"]

            candidates = data.get("candidates")
            if not candidates:
                reason = data.get("promptFeedback", {}).get("blockReason")
                return (
                    f"(No answer — blocked: {reason})"
                    if reason
                    else "(No answer returned by the model.)"
                ), usage

            content = candidates[0].get("content", {}) or {}
            parts = content.get("parts", []) or []
            fcalls = [p["functionCall"] for p in parts if "functionCall" in p]

            if not fcalls:
                reply = "".join(p.get("text", "") for p in parts if "text" in p)
                return reply or (
                    "Désolé, je n'ai pas pu formuler de réponse. "
                    "Peux-tu reformuler ta demande ?"
                ), usage

            # Echo the model's turn back verbatim (keeps thoughtSignature).
            contents.append(content)
            tool_parts = []
            for fc in fcalls:
                result = run_tool(fc.get("name", ""), fc.get("args") or {}, context)
                tool_parts.append(
                    {"functionResponse": {"name": fc.get("name", ""), "response": result}}
                )
            contents.append({"role": "user", "parts": tool_parts})

    logger.warning("Hector hit MAX_STEPS (%d) without finishing.", MAX_STEPS)
    return (
        "Je n'ai pas pu terminer : trop d'étapes de recherche. "
        "Peux-tu préciser ta question ?"
    ), usage
