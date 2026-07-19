"""Import structures into Hector's data/structures.json from Vieilles Charrues
uMap datalayers (the festival's authoritative site map).

Each uMap datalayer is a GeoJSON FeatureCollection; one layer maps to one Hector
structure type (e.g. the WC layer -> ``toilets``). Importing a layer REPLACES
every structure of that type in structures.json and leaves the other types
untouched, so layers can be imported one at a time as their links arrive.

The datalayer endpoint sits behind Cloudflare, so it needs the browser cookie
(csrftoken + cf_clearance) from a logged-in session — pass it via UMAP_COOKIE.

Usage:
  UMAP_COOKIE='csrftoken=…; cf_clearance=…' \\
      uv run python scripts/import_umap.py \\
      --url https://umap.vieillescharrues.bzh/fr/datalayer/74/<uuid>/ \\
      --type toilets [--strip-prefix 'WC - '] [--dry-run]

Then restart the bot so it reloads the snapshot.
"""

import argparse
import json
import os
import sys
from pathlib import Path

import httpx

DATA = Path(__file__).resolve().parent.parent / "data" / "structures.json"
_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/144.0.0.0 Safari/537.36"
)


def _fetch(url: str, cookie: str) -> dict:
    headers = {"user-agent": _UA, "accept": "application/json, */*"}
    if cookie:
        headers["cookie"] = cookie
    resp = httpx.get(url, headers=headers, timeout=30.0)
    resp.raise_for_status()
    return resp.json()


def _coords(geometry: dict) -> list[list[float]]:
    """Every ``[lon, lat]`` pair in a GeoJSON geometry, at any nesting depth."""
    out: list[list[float]] = []

    def walk(node) -> None:
        if (
            isinstance(node, (list, tuple))
            and len(node) >= 2
            and all(isinstance(n, (int, float)) for n in node[:2])
        ):
            out.append([float(node[0]), float(node[1])])
            return
        if isinstance(node, (list, tuple)):
            for child in node:
                walk(child)

    walk(geometry.get("coordinates"))
    return out


def _centroid(geometry: dict) -> tuple[float, float] | None:
    """Label point for a feature: the geometry itself if a Point, else the mean
    of its vertices (a good-enough centroid for a marker/label)."""
    pts = _coords(geometry)
    if not pts:
        return None
    lon = sum(p[0] for p in pts) / len(pts)
    lat = sum(p[1] for p in pts) / len(pts)
    return lat, lon


def _to_structures(geojson: dict, type_slug: str, strip_prefix: str) -> list[dict]:
    structures = []
    skipped = 0
    for feat in geojson.get("features", []):
        geom = feat.get("geometry") or {}
        centroid = _centroid(geom)
        name = ((feat.get("properties") or {}).get("name") or "").strip()
        if centroid is None or not name:
            skipped += 1
            continue
        if strip_prefix and name.startswith(strip_prefix):
            name = name[len(strip_prefix):].strip()
        lat, lon = centroid
        structures.append(
            {"name": name, "type": type_slug, "lat": round(lat, 6), "lon": round(lon, 6)}
        )
    if skipped:
        print(f"  ! skipped {skipped} feature(s) with no geometry or name")
    return structures


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--url", required=True, action="append",
        help="uMap datalayer URL (repeatable — several layers can feed one type)",
    )
    ap.add_argument("--type", required=True, help="Hector structure type slug")
    ap.add_argument("--strip-prefix", default="", help="prefix to drop from names")
    ap.add_argument("--dry-run", action="store_true", help="print, do not write")
    args = ap.parse_args()

    cookie = os.environ.get("UMAP_COOKIE", "")
    if not cookie:
        print("warning: UMAP_COOKIE unset — request may be blocked by Cloudflare")

    incoming: list[dict] = []
    for url in args.url:
        layer = _to_structures(_fetch(url, cookie), args.type, args.strip_prefix)
        print(f"  fetched {len(layer):3d} from {url}")
        incoming.extend(layer)
    if not incoming:
        sys.exit("No structures parsed from the layer — aborting (nothing changed).")

    existing = json.loads(DATA.read_text(encoding="utf-8"))
    kept = [s for s in existing if s.get("type") != args.type]
    removed = len(existing) - len(kept)
    merged = sorted(kept + incoming, key=lambda s: (s["type"], s["name"]))

    print(
        f"type '{args.type}': -{removed} old, +{len(incoming)} from uMap "
        f"→ {len(merged)} structures total"
    )
    for s in incoming:
        print(f"  + {s['name']}  ({s['lat']}, {s['lon']})")

    if args.dry_run:
        print("dry-run: structures.json unchanged.")
        return
    DATA.write_text(
        json.dumps(merged, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    print(f"wrote {DATA}")


if __name__ == "__main__":
    main()
