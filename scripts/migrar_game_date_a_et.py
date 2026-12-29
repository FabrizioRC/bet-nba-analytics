#!/usr/bin/env python3
"""Migra `games.game_date` de fecha UTC a la fecha oficial ET del partido.

Contexto: `ingest_games.py` guardaba `game_date` como la fecha UTC de
`start_time_utc`. Los partidos nocturnos de EE. UU. caen al día siguiente en
UTC, así que 983 de 1297 partidos tenían la fecha desplazada respecto a la
fecha oficial del calendario NBA (día de juego en horario del Este).

Esta migración:
- recalcula `game_date` desde `start_time_utc` usando la zona America/New_York;
- es idempotente (recalcular dos veces da el mismo resultado);
- guarda un respaldo JSON verificable de las filas que cambian antes de tocar
  la base de datos;
- no borra ni reasigna otras columnas;
- imprime el antes/después y un resumen de verificación.

Uso:
    python scripts/migrar_game_date_a_et.py --dry-run
    python scripts/migrar_game_date_a_et.py
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from game_dates import official_game_date_et  # noqa: E402
from ingestion_common import (  # noqa: E402
    PAGE_SIZE,
    create_supabase_client,
    load_environment,
    utc_now,
)

BACKUP_DIR = Path(__file__).resolve().parents[1] / "backups"
BATCH_SIZE = 100


def fetch_all_games(client: Any) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    start = 0
    while True:
        response = (
            client.table("games")
            .select("id,external_id,game_date,start_time_utc,season")
            .order("id")
            .range(start, start + PAGE_SIZE - 1)
            .execute()
        )
        page = response.data or []
        rows.extend(page)
        if len(page) < PAGE_SIZE:
            break
        start += PAGE_SIZE
    return rows


def build_plan(games: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Devuelve (filas_a_actualizar, filas_sin_start_time)."""
    changes: list[dict[str, Any]] = []
    missing_start: list[dict[str, Any]] = []
    for game in games:
        start_time = game.get("start_time_utc")
        if not start_time:
            missing_start.append(game)
            continue
        expected = official_game_date_et(str(start_time))
        current = str(game.get("game_date") or "")[:10]
        if expected != current:
            changes.append(
                {
                    "id": game["id"],
                    "external_id": game["external_id"],
                    "season": game.get("season"),
                    "game_date_antes": current,
                    "game_date_despues": expected,
                    "start_time_utc": str(start_time),
                }
            )
    return changes, missing_start


def write_backup(changes: list[dict[str, Any]]) -> Path:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    path = BACKUP_DIR / f"game_date_backup_{stamp}.json"
    payload = {
        "created_at": utc_now(),
        "table": "games",
        "columns": ["id", "external_id", "game_date", "start_time_utc", "season"],
        "rows": changes,
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def apply_changes(client: Any, changes: list[dict[str, Any]]) -> int:
    """Actualiza en lotes agrupados por la misma fecha destino (in_ sobre ids).

    Idempotente: solo toca filas cuyo game_date actual es el valor esperado.
    """
    updated = 0
    by_target: dict[str, list[str]] = {}
    for row in changes:
        by_target.setdefault(row["game_date_despues"], []).append(row["id"])
    for target_date, ids in by_target.items():
        for start in range(0, len(ids), BATCH_SIZE):
            batch = ids[start : start + BATCH_SIZE]
            response = (
                client.table("games")
                .update({"game_date": target_date})
                .in_("id", batch)
                .execute()
            )
            updated += len(response.data or [])
    return updated


def summarize(changes: list[dict[str, Any]]) -> dict[str, Any]:
    shifts = Counter()
    for row in changes:
        before = datetime.fromisoformat(row["game_date_antes"])
        after = datetime.fromisoformat(row["game_date_despues"])
        shifts[(after - before).days] += 1
    return {
        "filas": len(changes),
        "desplazamientos_dias": dict(shifts),
        "ejemplos": changes[:5],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="Solo calcula y muestra, sin escribir")
    args = parser.parse_args()

    load_environment()
    client = create_supabase_client(require_service_role=not args.dry_run)
    games = fetch_all_games(client)
    changes, missing_start = build_plan(games)

    print(f"partidos_total={len(games)} con_cambio={len(changes)} sin_start_time={len(missing_start)}")
    print(json.dumps(summarize(changes), ensure_ascii=False, indent=2))

    if args.dry_run:
        return 0

    if not changes:
        print("Sin cambios: la migración ya está aplicada (idempotente).")
        return 0

    backup_path = write_backup(changes)
    print(f"respaldo={backup_path}")
    if not backup_path.exists() or backup_path.stat().st_size == 0:
        print("ERROR: no se pudo crear el respaldo; abortando sin cambios.")
        return 1

    updated = apply_changes(client, changes)
    print(f"actualizadas={updated}")

    # Verificación posterior
    after_games = fetch_all_games(client)
    remaining, _ = build_plan(after_games)
    print(f"despues: pendientes_de_cambio={len(remaining)}")
    return 0 if not remaining else 1


if __name__ == "__main__":
    raise SystemExit(main())
