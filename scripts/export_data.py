"""One-shot export of Hector's data from the Palamedes PostGIS database.

Produces the two JSON snapshots the bot serves offline:
  data/structures.json — every structure: name, type slug, centroid lat/lon
  data/schedule.json   — timeline entries of the four allowed categories

Run it (needs network access to the DB + psycopg2, e.g. via uv):
  DATABASE_URL=postgresql://… uv run --with psycopg2-binary --with sqlalchemy \
      python scripts/export_data.py
Re-run whenever structures or the programme change, then restart the bot.
"""

import json
import os
import sys
from pathlib import Path

from sqlalchemy import create_engine, text

CATEGORIES = ("concert", "restauration", "as_festivalier", "site_festival")
OUT = Path(__file__).resolve().parent.parent / "data"


def main() -> None:
    url = os.environ.get("DATABASE_URL", "")
    if not url:
        sys.exit("Set DATABASE_URL to the Palamedes Postgres.")
    engine = create_engine(url)
    OUT.mkdir(exist_ok=True)

    with engine.connect() as db:
        rows = db.execute(
            text(
                """
                SELECT s.name, st.slug AS type_slug,
                       ST_Y(ST_Centroid(s.location)) AS lat,
                       ST_X(ST_Centroid(s.location)) AS lon
                FROM structure s
                JOIN structure_type st ON st.id = s.structure_type_id
                ORDER BY s.name
                """
            )
        ).fetchall()
        structures = [
            {
                "name": r.name,
                "type": r.type_slug,
                "lat": round(r.lat, 6) if r.lat is not None else None,
                "lon": round(r.lon, 6) if r.lon is not None else None,
            }
            for r in rows
        ]

        rows = db.execute(
            text(
                """
                SELECT et.slug AS category, e.name,
                       e.attributes->>'zone' AS zone,
                       e.occurred_at, e.resolved_at
                FROM event e JOIN event_type et ON et.id = e.event_type_id
                WHERE e.source = 'schedule' AND et.slug = ANY(:cats)
                ORDER BY e.occurred_at
                """
            ),
            {"cats": list(CATEGORIES)},
        ).fetchall()
        schedule = [
            {
                "category": r.category,
                "name": r.name,
                "zone": r.zone,
                "start_utc": r.occurred_at.isoformat() if r.occurred_at else None,
                "end_utc": r.resolved_at.isoformat() if r.resolved_at else None,
            }
            for r in rows
        ]

    (OUT / "structures.json").write_text(
        json.dumps(structures, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    (OUT / "schedule.json").write_text(
        json.dumps(schedule, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    print(f"structures: {len(structures)} → {OUT / 'structures.json'}")
    print(f"schedule:   {len(schedule)} → {OUT / 'schedule.json'}")


if __name__ == "__main__":
    main()
