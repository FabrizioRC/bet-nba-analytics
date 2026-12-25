#!/usr/bin/env python3
"""Rellena `player_game_stats.started` con la titularidad real de nba_api.

`BoxScoreTraditionalV3` trae `position` con el puesto del quinteto inicial
("G", "F", "C"...) y vacío para suplentes. La ingesta original guardaba
`started` siempre en false; este backfill corrige los partidos ya finalizados.

Uso:
    .\.venv\Scripts\python.exe scripts\backfill_starters.py --season 2026-27
    .\.venv\Scripts\python.exe scripts\backfill_starters.py --season 2026-27 --dry-run
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from generar_datos_nba import SupabaseREST, fetch_finished_games  # noqa: E402
from nba_api.stats.endpoints import BoxScoreTraditionalV3  # noqa: E402

LOGGER = logging.getLogger("bet-nba-backfill")


def fetch_starters(game_id: str) -> dict[int, bool]:
    """Mapa player_external_id (personId) -> es titular."""
    endpoint = BoxScoreTraditionalV3(game_id=game_id, timeout=60)
    frame = endpoint.player_stats.get_data_frame()
    starter = frame["position"].fillna("").astype(str).str.strip() != ""
    return {int(person_id): bool(value) for person_id, value in zip(frame["personId"], starter)}


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description="Backfill de titularidad real en player_game_stats")
    parser.add_argument("--season", default=None, help="Temporada; por defecto la actual")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    client = SupabaseREST.from_env()
    players_external = {
        str(row["id"]): int(row["external_id"])
        for row in client.select("players", "id,external_id")
    }
    season = args.season or "2026-27"
    games = fetch_finished_games(client, season)
    LOGGER.info("Partidos finalizados: %s", len(games))

    updated = 0
    for index, game in enumerate(games):
        external_id = str(game["external_id"])
        try:
            starters = fetch_starters(external_id)
        except Exception as error:  # noqa: BLE001
            LOGGER.warning("Partido %s: box score no disponible: %s", external_id, error)
            continue
        rows = client.select(
            "player_game_stats",
            "player_id,started",
            {"game_id": f"eq.{game['id']}"},
        )
        payload = []
        for row in rows:
            player_external = players_external.get(str(row["player_id"]))
            if player_external is None:
                continue
            should_start = starters.get(player_external, False)
            if bool(row.get("started")) != should_start:
                payload.append(
                    {"game_id": game["id"], "player_id": row["player_id"], "started": should_start}
                )
        if args.dry_run:
            updated += len(payload)
            continue
        for start in range(0, len(payload), 100):
            batch = payload[start : start + 100]
            if not batch:
                continue
            try:
                client.upsert("player_game_stats", batch, "game_id,player_id")
                updated += len(batch)
            except Exception as error:  # noqa: BLE001
                LOGGER.warning("Partido %s: upsert falló: %s", external_id, error)
        if index % 25 == 0:
            LOGGER.info("Progreso: %s/%s partidos (%s filas actualizadas)", index + 1, len(games), updated)
        time.sleep(0.15)

    LOGGER.info("Fin: filas actualizadas=%s", updated)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
