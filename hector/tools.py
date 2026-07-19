"""Hector's four read-only tools, served from the bundled JSON snapshots.

No database: `data/structures.json` and `data/schedule.json` (produced by
scripts/export_data.py from the Palamedes DB) are loaded at import time and
everything is computed in Python. Distances are great-circle (haversine) —
straight-line "à vol d'oiseau", which is exactly what the bot announces. For
polygonal structures the exported point is the centroid, so distances are to
the centre rather than the nearest edge (a fine approximation at site scale).

Same tool names / argument shapes / result shapes as the Palamedes originals,
so the prompt guidance carries over unchanged. The festival_schedule category
allowlist is enforced HERE, in code.
"""

import json
import math
import unicodedata
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

MAX_ROWS = 40
_LOCAL_TZ = ZoneInfo("Europe/Paris")


def _norm(s: str | None) -> str:
    """Casefolded, accent-stripped form for tolerant text matching, so a query
    with accents matches data without them and vice-versa (« réduction » ↔
    « REDUCTION », « crêperie » ↔ « creperie », « sûreté » ↔ « surete »)."""
    decomposed = unicodedata.normalize("NFKD", str(s or ""))
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold().strip()
_DATA = Path(__file__).resolve().parent.parent / "data"

# festival_schedule's HARD category allowlist.
SCHEDULE_CATEGORIES = ("concert", "restauration", "as_festivalier", "site_festival")

STRUCTURES: list[dict] = json.loads(
    (_DATA / "structures.json").read_text(encoding="utf-8")
)
_SCHEDULE_RAW: list[dict] = json.loads(
    (_DATA / "schedule.json").read_text(encoding="utf-8")
)


def _parse(iso: str | None) -> datetime | None:
    return datetime.fromisoformat(iso) if iso else None


SCHEDULE: list[dict] = [
    {**e, "start": _parse(e["start_utc"]), "end": _parse(e["end_utc"])}
    for e in _SCHEDULE_RAW
]

TOOL_DECLARATIONS: list[dict] = [
    {
        "name": "find_structures",
        "description": (
            "Look up site structures (first-aid posts, stages, gates, toilets, "
            "parkings, zones, bars='food_beverage'…) by type and/or name. "
            "Returns names with clickable Google Maps links. Pass "
            "count_only=true for 'combien de …'."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "type_slug": {
                    "type": "STRING",
                    "description": "Structure type slug, e.g. 'first_aid_station', "
                    "'toilets', 'stage', 'food_beverage', 'parking_zone'.",
                },
                "name_contains": {
                    "type": "STRING",
                    "description": "Name (or part), case-insensitive.",
                },
                "count_only": {"type": "BOOLEAN"},
                "limit": {"type": "NUMBER"},
            },
        },
    },
    {
        "name": "nearest_structures",
        "description": (
            "The structures of a type nearest to a NAMED reference structure "
            "('PS le plus proche de la scène Glenmor'). Distances are "
            "straight-line metres."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "reference_name": {
                    "type": "STRING",
                    "description": "Name (or part) of the landmark to measure from.",
                },
                "target_type_slug": {
                    "type": "STRING",
                    "description": "Structure type wanted, e.g. 'first_aid_station'.",
                },
                "limit": {"type": "NUMBER", "description": "How many (default 1)."},
            },
            "required": ["reference_name", "target_type_slug"],
        },
    },
    {
        "name": "nearest_to_me",
        "description": (
            "The structures nearest to the OPERATOR'S OWN position — use when "
            "they shared their GPS location (given to you as a note). If no "
            "position is available it says so; then ask them to share it "
            "(trombone → Position) or use nearest_structures with a landmark."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "type_slug": {
                    "type": "STRING",
                    "description": "Structure type wanted, e.g. 'toilets', "
                    "'first_aid_station'.",
                },
                "lat": {"type": "NUMBER", "description": "Only if given explicitly."},
                "lng": {"type": "NUMBER", "description": "Only if given explicitly."},
                "limit": {"type": "NUMBER", "description": "How many (default 3)."},
            },
        },
    },
    {
        "name": "festival_schedule",
        "description": (
            "Timeline programme entries for EXACTLY ONE of the allowed "
            "categories: 'concert' (concert programme), 'restauration' (food "
            "service windows), 'as_festivalier' (stands pour les festivaliers), "
            "'site_festival' (site opening windows). Other timeline categories "
            "are NOT accessible. To narrow to one stage/area (« sur la scène "
            "Gwernig », « sur Kerouac ») pass zone, NOT name. Use ongoing_only "
            "for 'en ce moment', upcoming_only for what's next."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "category": {
                    "type": "STRING",
                    "enum": list(SCHEDULE_CATEGORIES),
                },
                "name": {
                    "type": "STRING",
                    "description": "Entry name (or part), case-insensitive.",
                },
                "zone": {
                    "type": "STRING",
                    "description": "Stage / area, e.g. 'Gwernig', 'Kerouac', "
                    "'Glenmor', 'Grall'. Use for « sur la scène X ».",
                },
                "upcoming_only": {"type": "BOOLEAN"},
                "ongoing_only": {"type": "BOOLEAN"},
                "limit": {"type": "NUMBER"},
            },
            "required": ["category"],
        },
    },
]


def _maps_url(lat: float | None, lon: float | None) -> str | None:
    if lat is None or lon is None:
        return None
    return f"https://www.google.com/maps?q={lat},{lon}"


def _fmt_local(dt: datetime | None) -> str | None:
    """Genuine-UTC instant → Europe/Paris wall-clock string."""
    return dt.astimezone(_LOCAL_TZ).strftime("%Y-%m-%d %H:%M") if dt else None


def _clamp(v: Any, default: int, lo: int = 1, hi: int = MAX_ROWS) -> int:
    return max(lo, min(int(v or default), hi))


def _haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in metres."""
    rlat1, rlat2 = math.radians(lat1), math.radians(lat2)
    dlat = rlat2 - rlat1
    dlon = math.radians(lon2 - lon1)
    a = math.sin(dlat / 2) ** 2 + math.cos(rlat1) * math.cos(rlat2) * math.sin(dlon / 2) ** 2
    return 6371000.0 * 2 * math.asin(math.sqrt(a))


def _located() -> list[dict]:
    return [s for s in STRUCTURES if s["lat"] is not None and s["lon"] is not None]


def _find_structures(args: dict) -> dict:
    type_slug = (args.get("type_slug") or "").strip()
    name = _norm(args.get("name_contains"))
    limit = _clamp(args.get("limit"), MAX_ROWS)
    out = [
        s
        for s in STRUCTURES
        if (not type_slug or s["type"] == type_slug)
        and (not name or name in _norm(s["name"]))
    ]
    if args.get("count_only"):
        return {"type": type_slug or None, "count": len(out)}
    return {
        "total": len(out),
        "returned": min(len(out), limit),
        "structures": [
            {
                "name": s["name"],
                "type": s["type"],
                "maps_url": _maps_url(s["lat"], s["lon"]),
            }
            for s in out[:limit]
        ],
    }


def _resolve_structure(name: str) -> dict | None:
    """Substring match; shortest name wins as the tightest fit."""
    n = _norm(name)
    if not n:
        return None
    # Prefer a tight contiguous substring; fall back to "all query words present
    # in any order" so « poste de secours Grall » resolves « PS Grall (Poste de
    # secours) » even though it isn't a contiguous match. Shortest name wins.
    matches = [s for s in _located() if n in _norm(s["name"])]
    if not matches:
        tokens = n.split()
        matches = [
            s for s in _located() if all(tok in _norm(s["name"]) for tok in tokens)
        ]
    return min(matches, key=lambda s: len(s["name"])) if matches else None


def _rank_nearest(lat: float, lon: float, type_slug: str, limit: int, exclude: str = "") -> list[dict]:
    candidates = [
        s
        for s in _located()
        if (not type_slug or s["type"] == type_slug) and s["name"] != exclude
    ]
    candidates.sort(key=lambda s: _haversine_m(lat, lon, s["lat"], s["lon"]))
    return [
        {
            "name": s["name"],
            "distance_m": round(_haversine_m(lat, lon, s["lat"], s["lon"]), 1),
            "maps_url": _maps_url(s["lat"], s["lon"]),
        }
        for s in candidates[:limit]
    ]


def _nearest_structures(args: dict) -> dict:
    ref = _resolve_structure(str(args.get("reference_name") or ""))
    if ref is None:
        return {
            "error": f"No structure found matching '{args.get('reference_name')}'.",
            "results": [],
        }
    limit = _clamp(args.get("limit"), 1)
    target = str(args.get("target_type_slug") or "")
    return {
        "reference": ref["name"],
        "target_type": target,
        "note": "distance_m is straight-line (à vol d'oiseau).",
        "results": _rank_nearest(ref["lat"], ref["lon"], target, limit, exclude=ref["name"]),
    }


def _nearest_to_me(args: dict, context: dict) -> dict:
    lat, lng = args.get("lat"), args.get("lng")
    if lat is None or lng is None:
        shared = (context or {}).get("shared_location") or {}
        lat, lng = shared.get("lat"), shared.get("lng")
    if lat is None or lng is None:
        return {
            "error": "No position available. Ask the operator to share their "
            "location (Telegram: 📎 → Position), or name a nearby landmark and "
            "use nearest_structures instead.",
            "results": [],
        }
    type_slug = (args.get("type_slug") or "").strip()
    limit = _clamp(args.get("limit"), 3)
    results = _rank_nearest(float(lat), float(lng), type_slug, limit)
    if not results:
        return {
            "error": f"No structures of type '{type_slug}' found."
            if type_slug
            else "No structures found.",
            "results": [],
        }
    return {
        "from_position": {"lat": round(float(lat), 5), "lng": round(float(lng), 5)},
        "note": "distance_m is straight-line (à vol d'oiseau).",
        "results": results,
    }


def _festival_schedule(args: dict) -> dict:
    category = str(args.get("category") or "").strip().lower()
    if category not in SCHEDULE_CATEGORIES:
        return {
            "error": f"category '{category}' is unknown or not accessible",
            "allowed_categories": list(SCHEDULE_CATEGORIES),
        }
    now = datetime.now(UTC)
    entries = [e for e in SCHEDULE if e["category"] == category]
    name = _norm(args.get("name"))
    if name:
        entries = [e for e in entries if name in _norm(e["name"])]
    zone = _norm(args.get("zone"))
    if zone:
        entries = [e for e in entries if zone in _norm(e["zone"])]

    def _active(e: dict) -> bool:
        return bool(e["start"] and e["end"] and e["start"] <= now <= e["end"])

    if args.get("ongoing_only"):
        entries = [e for e in entries if _active(e)]
    if args.get("upcoming_only"):
        entries = [e for e in entries if e["start"] and e["start"] >= now]
    limit = _clamp(args.get("limit"), MAX_ROWS)
    return {
        "category": category,
        "total": len(entries),
        "returned": min(len(entries), limit),
        "note": (
            "start/end are local festival times (Europe/Paris) — repeat them "
            "as-is. For countdowns use starts_in_minutes; never subtract times "
            "yourself."
        ),
        "entries": [
            {
                "name": e["name"],
                "zone": e["zone"],
                "start": _fmt_local(e["start"]),
                "end": _fmt_local(e["end"]),
                "active_now": _active(e),
                "starts_in_minutes": (
                    round((e["start"] - now).total_seconds() / 60)
                    if e["start"]
                    else None
                ),
            }
            for e in entries[:limit]
        ],
    }


def run_tool(name: str, args: dict, context: dict | None = None) -> dict:
    """Execute one tool; soft errors, never raises to the model loop."""
    try:
        if name == "find_structures":
            return _find_structures(args)
        if name == "nearest_structures":
            return _nearest_structures(args)
        if name == "nearest_to_me":
            return _nearest_to_me(args, context or {})
        if name == "festival_schedule":
            return _festival_schedule(args)
        return {"error": f"unknown tool '{name}'"}
    except Exception as exc:  # noqa: BLE001 — surfaced to the model as data
        return {"error": f"{type(exc).__name__}: {exc}"}


def structure_preamble() -> str:
    """Structure-type vocabulary + current time, appended to the system prompt."""
    slugs = sorted({s["type"] for s in STRUCTURES})
    now = datetime.now(UTC)
    local = now.astimezone(_LOCAL_TZ)
    return (
        f"\n\nCurrent server time (UTC): {now.isoformat()}.\n"
        f"Current festival-local time (Europe/Paris): "
        f"{local.strftime('%Y-%m-%d %H:%M')} ({local.strftime('%A')}).\n"
        "Structure type slugs: " + "; ".join(slugs) + ". "
        "Bars are structure type 'food_beverage'; stages are 'stage'."
    )
