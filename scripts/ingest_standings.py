#!/usr/bin/env python3

from __future__ import annotations

import argparse
import logging
import math
import re
import uuid
from datetime import date, datetime, timezone
from typing import Any

from ingestion_common import (
    LOGGER,
    create_supabase_client,
    current_season,
    fetch_teams,
    insert_ingestion_log,
    load_environment,
    retry,
    update_ingestion_log,
    utc_now,
)
from nba_api.stats.endpoints import LeagueStandings
from supabase import Client


SOURCE = "nba_api"
DATASET = "standings"
JOB = "standings"
UPSERT_BATCH_SIZE = 100
SEASON_PATTERN = re.compile(r"^\d{4}-\d{2}$")


def is_missing(value: Any) -> bool:
    if value is None:
        return True
    try:
        return bool(value != value)
    except (TypeError, ValueError):
        return False


def to_int(value: Any) -> int | None:
    if is_missing(value):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def to_float(value: Any) -> float | None:
    if is_missing(value):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def parse_record(value: Any) -> tuple[int, int] | None:
    if is_missing(value):
        return None
    match = re.fullmatch(r"\s*(\d+)\s*-\s*(\d+)\s*", str(value))
    if match is None:
        return None
    return int(match.group(1)), int(match.group(2))


def source_standings(season: str) -> list[dict[str, Any]]:
    def request() -> list[dict[str, Any]]:
        endpoint = LeagueStandings(season=season, timeout=60)
        rows = endpoint.get_data_frames()[0].to_dict("records")
        if not rows:
            raise RuntimeError(f"La fuente no devolvió standings para {season}")
        return rows

    return retry(request, f"LeagueStandings {season}")


def build_standings_rows(
    source_rows: list[dict[str, Any]],
    season: str,
    snapshot_date: date,
    ingested_at: str,
    teams_by_external_id: dict[int, str],
) -> tuple[list[dict[str, Any]], list[str]]:
    records: list[dict[str, Any]] = []
    errors: list[str] = []

    for index, row in enumerate(source_rows, start=1):
        try:
            team_external_id = int(row["TeamID"])
        except (KeyError, TypeError, ValueError):
            errors.append(f"Fila {index}: TeamID inválido")
            continue

        team_id = teams_by_external_id.get(team_external_id)
        if team_id is None:
            errors.append(f"Fila {index}: equipo NBA {team_external_id} no mapeado")
            continue

        wins = to_int(row.get("WINS"))
        losses = to_int(row.get("LOSSES"))
        if wins is None or losses is None:
            errors.append(f"Fila {index}: WINS/LOSSES inválidos")
            continue

        conference = row.get("Conference")
        if is_missing(conference):
            errors.append(f"Fila {index}: Conference vacía")
            continue

        win_pct = to_float(row.get("WinPCT"))
        if win_pct is None:
            total = wins + losses
            win_pct = round(wins / total, 4) if total else 0.0

        records.append(
            {
                "season": season,
                "snapshot_date": snapshot_date.isoformat(),
                "team_id": team_id,
                "conference": str(conference),
                "division": None if is_missing(row.get("Division")) else str(row.get("Division")),
                "conference_rank": None,
                "division_rank": to_int(row.get("DivisionRank")),
                "wins": wins,
                "losses": losses,
                "win_pct": win_pct,
                "current_streak": None if is_missing(row.get("CurrentStreak")) else str(row.get("CurrentStreak")),
                "home_record": None if is_missing(row.get("HOME")) else str(row.get("HOME")),
                "away_record": None if is_missing(row.get("ROAD")) else str(row.get("ROAD")),
                "last_ten_record": None if is_missing(row.get("L10")) else str(row.get("L10")),
                "source_updated_at": ingested_at,
            }
        )

    by_conference: dict[str, list[dict[str, Any]]] = {}
    for record in records:
        by_conference.setdefault(record["conference"], []).append(record)

    for conference_records in by_conference.values():
        ordered = sorted(
            conference_records,
            key=lambda item: (-item["win_pct"], -item["wins"], item["losses"]),
        )
        previous_key: tuple[float, int] | None = None
        rank = 0
        for position, record in enumerate(ordered, start=1):
            key = (record["win_pct"], record["wins"])
            if key != previous_key:
                rank = position
                previous_key = key
            record["conference_rank"] = rank

    return records, errors


def upsert_standings(
    client: Client,
    rows: list[dict[str, Any]],
) -> tuple[int, list[str], int]:
    upserted = 0
    errors: list[str] = []
    failed_records = 0

    for start in range(0, len(rows), UPSERT_BATCH_SIZE):
        batch = rows[start : start + UPSERT_BATCH_SIZE]

        def request() -> Any:
            return (
                client.table("standings")
                .upsert(batch, on_conflict="season,snapshot_date,team_id")
                .execute()
            )

        try:
            response = retry(
                request,
                f"upsert standings {start}-{start + len(batch)}",
            )
            upserted += len(response.data or batch)
        except Exception as error:
            errors.append(f"Lote {start}-{start + len(batch)}: {error}")
            failed_records += len(batch)

    return upserted, errors, failed_records


def run_ingestion(client: Client, season: str) -> int:
    started_at = utc_now()
    run_id = str(uuid.uuid4())
    insert_ingestion_log(client, run_id, started_at, SOURCE, DATASET, JOB)

    try:
        teams_by_external_id = fetch_teams(client)
        source_rows = source_standings(season)
        snapshot_date = datetime.now(timezone.utc).date()
        rows, errors = build_standings_rows(
            source_rows,
            season,
            snapshot_date,
            started_at,
            teams_by_external_id,
        )
        if errors:
            raise RuntimeError("; ".join(errors[:10]))

        upserted, upsert_errors, failed_records = upsert_standings(client, rows)
        if upsert_errors:
            raise RuntimeError("; ".join(upsert_errors[:10]))

        update_ingestion_log(
            client,
            run_id,
            "success",
            utc_now(),
            len(rows),
            upserted,
            failed_records,
            None,
            {"season": season, "snapshot_date": snapshot_date.isoformat()},
        )
        LOGGER.info(
            "Standings actualizados: temporada=%s, fecha=%s, equipos=%s",
            season,
            snapshot_date.isoformat(),
            upserted,
        )
        return 0
    except Exception as error:
        update_ingestion_log(
            client,
            run_id,
            "failed",
            utc_now(),
            0,
            0,
            1,
            str(error),
            {"season": season, "phase": "failed"},
        )
        LOGGER.error("Ingesta fallida: %s", error)
        return 1


def run_check_only(client: Client, season: str) -> int:
    teams_by_external_id = fetch_teams(client)
    source_rows = source_standings(season)
    rows, errors = build_standings_rows(
        source_rows,
        season,
        datetime.now(timezone.utc).date(),
        utc_now(),
        teams_by_external_id,
    )
    LOGGER.info(
        "Check-only: Supabase OK, temporada=%s, fuente=%s, equipos=%s, errores=%s",
        season,
        len(source_rows),
        len(rows),
        len(errors),
    )
    for error in errors[:10]:
        LOGGER.warning(error)
    return 1 if errors else 0


def run_dry_run(client: Client, season: str) -> int:
    teams_by_external_id = fetch_teams(client)
    source_rows = source_standings(season)
    snapshot_date = datetime.now(timezone.utc).date()
    rows, errors = build_standings_rows(
        source_rows,
        season,
        snapshot_date,
        utc_now(),
        teams_by_external_id,
    )
    LOGGER.info(
        "Dry-run: temporada=%s, fecha=%s, fuente=%s, filas_validas=%s, errores=%s",
        season,
        snapshot_date.isoformat(),
        len(source_rows),
        len(rows),
        len(errors),
    )
    for error in errors[:10]:
        LOGGER.warning(error)
    return 1 if errors else 0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Ingesta de standings de la NBA")
    parser.add_argument(
        "--season",
        default=current_season(),
    )
    parser.add_argument("--check-only", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    return parser.parse_args()


def validate_args(season: str) -> None:
    if not SEASON_PATTERN.fullmatch(season):
        raise ValueError("Temporada inválida; usa formato 2026-27")


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    args = parse_args()
    load_environment()

    try:
        validate_args(args.season)
        client = create_supabase_client(
            require_service_role=not (args.check_only or args.dry_run)
        )
        if args.check_only:
            return run_check_only(client, args.season)
        if args.dry_run:
            return run_dry_run(client, args.season)
        return run_ingestion(client, args.season)
    except Exception as error:
        LOGGER.error("Ingesta abortada: %s", error)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())