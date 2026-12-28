#!/usr/bin/env python3
"""Respaldo JSON de una tabla Supabase antes de cambios masivos (solo lectura).

Uso:
    python scripts/backup_tabla.py player_season_stats
    python scripts/backup_tabla.py player_game_stats
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from ingestion_common import (  # noqa: E402
    PAGE_SIZE,
    create_supabase_client,
    load_environment,
    utc_now,
)

BACKUP_DIR = Path(__file__).resolve().parents[1] / "backups"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("table", help="Nombre de la tabla a respaldar")
    args = parser.parse_args()

    load_environment()
    client = create_supabase_client(require_service_role=False)

    rows = []
    start = 0
    while True:
        response = (
            client.table(args.table)
            .select("*")
            .order("id")
            .range(start, start + PAGE_SIZE - 1)
            .execute()
        )
        page = response.data or []
        rows.extend(page)
        if len(page) < PAGE_SIZE:
            break
        start += PAGE_SIZE

    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = BACKUP_DIR / f"{args.table}_backup_{stamp}.json"
    payload = {"created_at": utc_now(), "table": args.table, "rows": rows}
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    # Verifica que el respaldo se puede releer y tiene las mismas filas.
    reloaded = json.loads(path.read_text(encoding="utf-8"))
    assert len(reloaded["rows"]) == len(rows), "respaldo incompleto"
    print(f"respaldo={path} filas={len(rows)} bytes={path.stat().st_size}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
