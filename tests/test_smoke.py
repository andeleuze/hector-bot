"""Offline smoke tests — the whole toolset runs from the bundled JSON, no DB."""

import pytest

from hector.bot import _MAPS_URL_RE, _qr_png
from hector.tools import (
    SCHEDULE,
    SCHEDULE_CATEGORIES,
    STRUCTURES,
    TOOL_DECLARATIONS,
    run_tool,
)
from hector.tools import _norm as _n  # accent/case-fold helper, for assertions


def test_tool_surface_is_exactly_four():
    assert {d["name"] for d in TOOL_DECLARATIONS} == {
        "find_structures",
        "nearest_structures",
        "nearest_to_me",
        "festival_schedule",
    }


def test_data_snapshots_are_populated():
    assert len(STRUCTURES) > 400
    assert len(SCHEDULE) > 200


def test_find_structures_filters_by_name():
    r = run_tool("find_structures", {"name_contains": "protection civile"})
    names = [s["name"] for s in r["structures"]]
    assert any("Protection Civile" in n for n in names) and len(names) <= 5
    assert r["structures"][0]["maps_url"].startswith("https://www.google.com/maps?q=")


def test_nearest_structures_from_landmark():
    r = run_tool(
        "nearest_structures",
        {"reference_name": "Glenmor", "target_type_slug": "first_aid_station"},
    )
    assert r["results"] and r["results"][0]["distance_m"] < 500


def test_nearest_to_me_uses_shared_location():
    r = run_tool(
        "nearest_to_me",
        {"type_slug": "toilets"},
        context={"shared_location": {"lat": 48.268, "lng": -3.561}},
    )
    assert r["results"] and r["results"][0]["distance_m"] is not None
    # And refuses politely without a position.
    r2 = run_tool("nearest_to_me", {"type_slug": "toilets"}, context={})
    assert "error" in r2


def test_festival_schedule_allowlist():
    ok = run_tool("festival_schedule", {"category": "concert"})
    assert ok["total"] > 0
    for cat in ("as_vip", "circulation", "pcms", ""):
        res = run_tool("festival_schedule", {"category": cat})
        assert "error" in res
        assert set(res["allowed_categories"]) == set(SCHEDULE_CATEGORIES)


def test_festival_schedule_zone_filter():
    """« Qui joue sur la scène Gwernig ? » — filtering by stage uses the zone
    argument. Every returned entry must belong to that zone, the whole day's
    line-up must come back un-truncated (no silent 40-row cap swallowing later
    days), and the name argument must NOT be (mis)used for the stage."""
    r = run_tool("festival_schedule", {"category": "concert", "zone": "Gwernig"})
    assert r["total"] > 0
    assert r["returned"] == r["total"]  # nothing truncated away
    assert all(e["zone"] == "Gwernig" for e in r["entries"])
    # The stage name is the zone, not the entry name — the old failure mode.
    assert run_tool(
        "festival_schedule", {"category": "concert", "name": "Gwernig"}
    )["total"] == 0


def test_intro_examples_are_answerable():
    """Every example question in the /start message must be answerable by the
    toolset against the bundled data — guards against a data re-export or intro
    rewrite silently breaking the advertised examples."""
    # « Où se trouve le PC Protection Civile ? »
    r = run_tool("find_structures", {"name_contains": "PC Protection Civile"})
    assert r["total"] >= 1
    assert all(s["maps_url"] for s in r["structures"])

    # « Où se trouve la safe zone site ? »
    r = run_tool("find_structures", {"name_contains": "safe zone site"})
    assert r["total"] >= 1
    assert all(s["maps_url"] for s in r["structures"])

    # « Où sont les toilettes les plus proches du PS Kerouac ? »
    r = run_tool(
        "nearest_structures",
        {"reference_name": "PS Kerouac", "target_type_slug": "toilets"},
    )
    assert r["reference"].startswith("PS Kerouac")
    assert r["results"] and r["results"][0]["maps_url"]

    # « Qui joue ce soir sur Kerouac ? » — the concert entries carry the stage
    # in `zone`; Gemini filters on it, so Kerouac must exist in the data.
    r = run_tool("festival_schedule", {"category": "concert"})
    zones = {e["zone"] for e in r["entries"]}
    assert "Kerouac" in zones

    # « À quelle heure ouvre la crêperie ? »
    r = run_tool("festival_schedule", {"category": "restauration", "name": "crêperie"})
    assert r["total"] >= 1
    assert r["entries"][0]["start"] and r["entries"][0]["end"]

    # « Où se trouve le stand VHSS ? » — a mapped structure. The festival spells
    # it both VSS and VHSS; it must be findable under the operator's « VHSS »
    # spelling and return a maps link.
    r = run_tool("find_structures", {"name_contains": "VHSS"})
    assert r["total"] >= 1 and all(s["maps_url"] for s in r["structures"])

    # « Où trouver des bouchons d'oreilles ? » — no entry named "bouchons"; the
    # system prompt routes Hector to the harm-reduction stand, which is a mapped
    # structure, so it must be findable WITH a Google Maps link.
    r = run_tool("find_structures", {"name_contains": "réduction des risques"})
    assert r["total"] >= 1 and all(s["maps_url"] for s in r["structures"])


def test_text_matching_is_accent_insensitive():
    """Queries and data must match regardless of accents/case, so Gemini's
    naturally-accented query (« réduction ») finds un-accented data
    (« REDUCTION ») instead of looping to MAX_STEPS on empty results."""
    accented = run_tool(
        "festival_schedule",
        {"category": "as_festivalier", "name": "réduction des risques"},
    )
    plain = run_tool(
        "festival_schedule",
        {"category": "as_festivalier", "name": "reduction des risques"},
    )
    assert accented["total"] == plain["total"] > 0
    # Structure name lookups fold accents + case too.
    assert run_tool("find_structures", {"name_contains": "protection civile"})["total"] >= 1


# Realistic phone-typed questions (different stages, dropped accents, wrong
# case, partial names) → (tool, args, predicate on the result). These guard the
# whole answer, not just "no crash": the kind of regression that shipped as the
# accent bug (« réduction » → 0 hits → MAX_STEPS) must fail HERE, offline.
_QUESTION_SCENARIOS = [
    (
        "qui joue sur glenmor (minuscule)",
        "festival_schedule", {"category": "concert", "zone": "glenmor"},
        lambda r: r["total"] > 0 and all(e["zone"] == "Glenmor" for e in r["entries"]),
    ),
    (
        "qui joue sur KEROUAC (majuscules)",
        "festival_schedule", {"category": "concert", "zone": "KEROUAC"},
        lambda r: r["total"] > 0 and all(e["zone"] == "Kerouac" for e in r["entries"]),
    ),
    (
        "qui joue sur Grall",
        "festival_schedule", {"category": "concert", "zone": "grall"},
        lambda r: r["total"] > 0 and all(e["zone"] == "Grall" for e in r["entries"]),
    ),
    (
        "qui joue sur gwernig (le bug d'origine)",
        "festival_schedule", {"category": "concert", "zone": "gwernig"},
        lambda r: r["total"] > 0 and all(e["zone"] == "Gwernig" for e in r["entries"]),
    ),
    (
        "PS le plus proche de glenmor (partiel, minuscule)",
        "nearest_structures",
        {"reference_name": "glenmor", "target_type_slug": "first_aid_station"},
        lambda r: bool(r["results"]) and "PS" in r["results"][0]["name"],
    ),
    (
        "à quelle heure la creperie (sans accent)",
        "festival_schedule", {"category": "restauration", "name": "creperie"},
        lambda r: r["total"] > 0,
    ),
    (
        "où trouver des bouchons d'oreilles → stand réduction des risques (map link)",
        "find_structures", {"name_contains": "réduction des risques"},
        lambda r: r["total"] >= 1 and bool(r["structures"][0]["maps_url"]),
    ),
    (
        "où est le stand vhss (minuscule, orthographe VHSS≠VSS)",
        "find_structures", {"name_contains": "vhss"},
        lambda r: r["total"] >= 1 and bool(r["structures"][0]["maps_url"]),
    ),
    (
        "où est le pc protection civile (minuscule, partiel)",
        "find_structures", {"name_contains": "protection civile"},
        lambda r: r["total"] >= 1 and bool(r["structures"][0]["maps_url"]),
    ),
    # « quelles toilettes sont les plus proches du poste XXX » — the reference is
    # phrased « poste [de secours] X », which is NOT a contiguous substring of
    # « PS X (Poste de secours) »; token resolution must find the exact post, and
    # the answer must be the ACTUAL nearest WC (checked by name, not just "a WC").
    (
        "toilettes les plus proches du ps kerouac",
        "nearest_structures", {"reference_name": "ps kerouac", "target_type_slug": "toilets"},
        lambda r: r["reference"].startswith("PS Kerouac")
        and "Zone sanitaire n°6" in r["results"][0]["name"],
    ),
    (
        "toilettes les plus proches du poste de secours Grall",
        "nearest_structures",
        {"reference_name": "poste de secours Grall", "target_type_slug": "toilets"},
        lambda r: r["reference"].startswith("PS Grall")
        and "Zone sanitaire n°4" in r["results"][0]["name"],
    ),
    (
        "toilettes les plus proches du poste Kerouac",
        "nearest_structures",
        {"reference_name": "poste Kerouac", "target_type_slug": "toilets"},
        lambda r: r["reference"].startswith("PS Kerouac")
        and "Zone sanitaire n°6" in r["results"][0]["name"],
    ),
    (
        "toilettes les plus proches du poste Glenmor",
        "nearest_structures",
        {"reference_name": "poste Glenmor", "target_type_slug": "toilets"},
        lambda r: r["reference"].startswith("PS Glenmor")
        and "Zone sanitaire n°6" in r["results"][0]["name"],
    ),
    (
        "toilettes les plus proches du poste de secours médicalisé (PSMED)",
        "nearest_structures",
        {"reference_name": "poste de secours médicalisé", "target_type_slug": "toilets"},
        lambda r: r["reference"].startswith("PSMED")
        and "Zone sanitaire n°4" in r["results"][0]["name"],
    ),
    (
        "toilettes les plus proches du poste Sortie",
        "nearest_structures",
        {"reference_name": "poste Sortie", "target_type_slug": "toilets"},
        lambda r: r["reference"].startswith("PS Sortie")
        and "Zone sanitaire n°3" in r["results"][0]["name"],
    ),
    (
        "toilettes les plus proches du poste Camping",
        "nearest_structures",
        {"reference_name": "poste Camping", "target_type_slug": "toilets"},
        lambda r: r["reference"].startswith("PS Camping")
        and "Zone sanitaire n°7" in r["results"][0]["name"],
    ),
    # More stages / areas.
    (
        "qui joue au Dôme (Guinguette du Park)",
        "festival_schedule", {"category": "concert", "zone": "dôme"},
        lambda r: r["total"] > 0 and all("dome" in _n(e["zone"]) for e in r["entries"]),
    ),
    (
        "qui joue sur l'Esplanade",
        "festival_schedule", {"category": "concert", "zone": "esplanade"},
        lambda r: r["total"] > 0 and all("esplanade" in _n(e["zone"]) for e in r["entries"]),
    ),
    # More structure lookups (all restored DB structures, must carry a maps link).
    (
        "où se trouve la safe zone site",
        "find_structures", {"name_contains": "safe zone site"},
        lambda r: r["total"] >= 1 and bool(r["structures"][0]["maps_url"]),
    ),
    (
        "où est le PCMS",
        "find_structures", {"name_contains": "PCMS"},
        lambda r: r["total"] >= 1 and all(s["maps_url"] for s in r["structures"]),
    ),
    (
        "où sont les safe zones (plusieurs)",
        "find_structures", {"name_contains": "safe zone"},
        lambda r: r["total"] >= 2 and all(s["maps_url"] for s in r["structures"]),
    ),
    # Restauration by name.
    (
        "à quelle heure le stand burger",
        "festival_schedule", {"category": "restauration", "name": "burger"},
        lambda r: r["total"] > 0,
    ),
    # Nearest first-aid post to a stage (the operator's most common need).
    (
        "PS le plus proche de la scène Grall",
        "nearest_structures",
        {"reference_name": "Grall", "target_type_slug": "first_aid_station"},
        lambda r: bool(r["results"]) and r["results"][0]["name"].startswith("PS")
        and bool(r["results"][0]["maps_url"]),
    ),
    (
        "PS le plus proche de la scène Kerouac",
        "nearest_structures",
        {"reference_name": "Kerouac", "target_type_slug": "first_aid_station"},
        lambda r: bool(r["results"]) and r["results"][0]["name"].startswith("PS"),
    ),
]


@pytest.mark.parametrize(
    "tool,args,check",
    [(t, a, c) for _, t, a, c in _QUESTION_SCENARIOS],
    ids=[desc for desc, *_ in _QUESTION_SCENARIOS],
)
def test_realistic_questions_answered_correctly(tool, args, check):
    result = run_tool(tool, args)
    assert check(result), result


def test_maps_regex_and_qr():
    reply = "Ici : https://www.google.com/maps?q=48.27,-3.56 (120 m à vol d'oiseau)"
    links = _MAPS_URL_RE.findall(reply)
    assert links == ["https://www.google.com/maps?q=48.27,-3.56"]
    png = _qr_png(links[0])
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
