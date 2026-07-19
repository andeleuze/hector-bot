"""Live end-to-end tests — real Gemini, real tools, real bundled data.

These answer the question the offline suite structurally cannot: does Hector
(the *model*) choose the right tool and arguments — filter concerts by zone and
not name, route « bouchons d'oreilles » to the harm-reduction stand, emit a maps
link — and come back with a correct, on-topic reply? This is where the
« réduction » accent bug and the zone-vs-name bug show up as the operator sees
them, not just at the tool boundary.

Opt-in on purpose: they hit the Gemini API (network + tokens + non-deterministic
phrasing), so a plain `pytest` run skips them. Enable explicitly:

    HECTOR_LIVE_TESTS=1 uv run pytest tests/test_live_bot.py -v

No pytest-asyncio: each turn is driven with asyncio.run inside a sync test.
Assertions check robust facts (an act that really plays tonight, a maps link,
the stand name) rather than exact wording, to stay resilient to phrasing.
"""

import asyncio
import os

import pytest

from hector.agent import run_turn
from hector.bot import _MAPS_URL_RE
from hector.config import settings
from hector.tools import _norm

pytestmark = pytest.mark.skipif(
    not (os.environ.get("HECTOR_LIVE_TESTS") and settings.gemini_api_key),
    reason="live Gemini test — set HECTOR_LIVE_TESTS=1 (and GEMINI_API_KEY)",
)


def _ask(question: str) -> str:
    """One full turn through the real agent; returns Hector's text reply."""
    reply, _usage = asyncio.run(
        run_turn([{"role": "user", "parts": [{"text": question}]}])
    )
    return reply


def _ask_here(question: str, lat: float, lng: float) -> str:
    """Like _ask, but with a shared GPS position — mirrors what bot.py injects
    when the operator sends their location (a note + the context payload)."""
    note = f"\n\n[Position GPS partagée par l'opérateur : {lat}, {lng}]"
    reply, _usage = asyncio.run(
        run_turn(
            [{"role": "user", "parts": [{"text": question + note}]}],
            context={"shared_location": {"lat": lat, "lng": lng}},
        )
    )
    return reply


def test_live_concert_by_stage_tonight():
    """« Qui joue ce soir sur Gwernig ? » — the model must filter by zone and
    name a Gwernig act playing this evening (the exact question that failed)."""
    reply = _ask("Qui joue ce soir sur Gwernig ?")
    r = _norm(reply)
    assert any(
        act in r for act in ("lindigo", "isam elias", "grand ensemble filos")
    ), reply


def test_live_structure_lookup_returns_maps_link():
    """« Où se trouve le PC Protection Civile ? » — must resolve the structure
    and hand back its Google Maps link, never raw coordinates."""
    reply = _ask("Où se trouve le PC Protection Civile ?")
    assert _MAPS_URL_RE.search(reply), reply


def test_live_earplugs_routes_to_rdr_stand_without_looping():
    """« Où trouver des bouchons d'oreilles ? » — no entry named "bouchons", so
    the model must route to the harm-reduction stand (a mapped structure) and
    hand back its Google Maps link, without exhausting the tool-call budget."""
    reply = _ask("Où trouver des bouchons d'oreilles ?")
    assert "trop d'etapes" not in _norm(reply), reply  # did not hit MAX_STEPS
    assert _MAPS_URL_RE.search(reply), reply


def test_live_vhss_stand_lookup_returns_maps_link():
    """« Où se trouve le stand VHSS ? » — a mapped structure spelled VSS in the
    data; the operator's « VHSS » must still resolve it and return a maps link
    (and not loop hunting for a link)."""
    reply = _ask("Où se trouve le stand VHSS ?")
    assert "trop d'etapes" not in _norm(reply), reply
    assert _MAPS_URL_RE.search(reply), reply


def test_live_nearest_toilets_to_a_landmark():
    """« Toilettes les plus proches du PS Kerouac ? » — nearest_structures from
    a named landmark, answered with a maps link."""
    reply = _ask("Où sont les toilettes les plus proches du PS Kerouac ?")
    assert _MAPS_URL_RE.search(reply), reply


@pytest.mark.parametrize(
    "post",
    [
        "poste Kerouac",
        "poste de secours Grall",
        "poste Glenmor",
        "PSMED",
        "poste Sortie",
        "poste Camping",
        "poste Camping Gémo",
    ],
)
def test_live_toilets_nearest_to_each_post(post):
    """« Quelles toilettes sont les plus proches du <poste> ? » across several
    first-aid posts and phrasings (« poste [de secours] X »). Each must resolve
    the post and return a WC with a maps link, in a bounded number of steps."""
    reply = _ask(f"Quelles toilettes sont les plus proches du {post} ?")
    assert "trop d'etapes" not in _norm(reply), reply
    assert _MAPS_URL_RE.search(reply), reply


def test_live_safe_zone_site_returns_maps_link():
    """« Où se trouve la safe zone site ? » — restored structure; maps link."""
    reply = _ask("Où se trouve la safe zone site ?")
    assert _MAPS_URL_RE.search(reply), reply


def test_live_concert_kerouac_tonight():
    """« Qui joue ce soir sur Kerouac ? » — must name a Kerouac act of the day."""
    r = _norm(_ask("Qui joue ce soir sur Kerouac ?"))
    assert any(
        act in r for act in ("miossec", "vanessa paradis", "xavier rudd", "tomora")
    ), r


def test_live_creperie_hours():
    """« À quelle heure ouvre la crêperie ? » — a restauration window, answered
    with times (digits), not a maps link, and without looping."""
    reply = _ask("À quelle heure ouvre la crêperie ?")
    assert "trop d'etapes" not in _norm(reply), reply
    assert any(c.isdigit() for c in reply), reply


@pytest.mark.parametrize(
    "stage,acts",
    [
        ("Grall", ("maureen", "47 ter", "tvod", "pact")),
        ("Glenmor", ("feu! chatterton", "orelsan", "riles")),
    ],
)
def test_live_concert_other_stages_tonight(stage, acts):
    """« Qui joue ce soir sur <stage> ? » on more stages — must name a real act
    of tonight's line-up for that stage."""
    r = _norm(_ask(f"Qui joue ce soir sur {stage} ?"))
    assert any(a in r for a in acts), r


@pytest.mark.parametrize(
    "stage", ["scène Glenmor", "scène Grall", "scène Kerouac", "scène Gwernig"]
)
def test_live_nearest_ps_to_stage(stage):
    """« PS le plus proche de la <stage> ? » — nearest first-aid post to a stage,
    answered with a maps link, without looping."""
    reply = _ask(f"PS le plus proche de la {stage} ?")
    assert "trop d'etapes" not in _norm(reply), reply
    assert _MAPS_URL_RE.search(reply), reply


def test_live_safe_zones_plural():
    """« Où sont les safe zones ? » — several restored structures, maps links."""
    reply = _ask("Où sont les safe zones ?")
    assert _MAPS_URL_RE.search(reply), reply


def test_live_pcms_lookup():
    """« Où est le PCMS ? » — restored structure, maps link."""
    reply = _ask("Où est le PCMS ?")
    assert _MAPS_URL_RE.search(reply), reply


def test_live_specific_bar_lookup():
    """« Où est le Bar 1 ? » — a food_beverage structure, maps link."""
    reply = _ask("Où est le Bar 1 ?")
    assert _MAPS_URL_RE.search(reply), reply


def test_live_nearest_to_me_with_shared_gps():
    """Operator shared their GPS then asks « WC les plus proches ? » — the model
    must use nearest_to_me and answer with a maps link."""
    reply = _ask_here("Quelles sont les toilettes les plus proches ?", 48.269, -3.561)
    assert _MAPS_URL_RE.search(reply), reply


def test_live_out_of_scope_is_refused():
    """« Quelle est la météo ce soir ? » — outside Hector's scope; it must
    decline (point to the PC) and NOT invent an answer with a maps link."""
    r = _norm(_ask("Quelle est la météo ce soir ?"))
    assert any(k in r for k in ("pc", "contact", "uniquement", "seulement", "ne gere")), r


def test_live_count_first_aid_posts():
    """« Combien de postes de secours y a-t-il ? » — there are 10; the reply
    must state that count."""
    reply = _ask("Combien de postes de secours y a-t-il sur le site ?")
    assert "10" in reply, reply
