#!/usr/bin/env python3

from __future__ import annotations

import argparse
import logging
import re
import uuid
from collections import Counter
from datetime import datetime, timezone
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
from nba_api.stats.library.http import NBAStatsHTTP
from supabase import Client


SOURCE = "nba_api"
DATASET = "games"
JOB = "games"
UPSERT_BATCH_SIZE = 100
SEASON_PATTERN = re.compile(r"^\d{4}-\d{2}$")
NBA_TEAM_ID_MIN = 1610612737
NBA_TEAM_ID_MAX = 1610612766


def source_games(season: str) -> list[dict[str, Any]]:
    def request() -> dict[str, Any]:
        response = NBAStatsHTTP().send_api_request(
            "scheduleleaguev2",
            {"LeagueID": "00", "Season": season},
            timeout=60,
            raise_exception_on_error=True,
        )
        return response.get_dict()

    payload = retry(request, f"scheduleleaguev2 {season}")
    schedule = payload.get("leagueSchedule")
    if not isinstance(schedule, dict):
        raise RuntimeError("scheduleleaguev2 no devolvió leagueSchedule")

    returned_season = str(schedule.get("seasonYear") or "")
    if returned_season != season:
        raise RuntimeError(
            f"Temporada inesperada: esperada {season}, recibida "
            f"{returned_season}"
        )

    game_dates = schedule.get("gameDates")
    if not isinstance(game_dates, list):
        raise RuntimeError("scheduleleaguev2 no devolvió gameDates")

    games = [
        game
        for game_date in game_dates
        if isinstance(game_date, dict)
        for game in (game_date.get("games") or [])
        if isinstance(game, dict)
    ]
    if not games:
        raise RuntimeError(f"scheduleleaguev2 no devolvió partidos para {season}")
    return games


def parse_game_datetime(value: Any) -> datetime:
    text = str(value or "").strip()
    if not text:
        raise ValueError("Fecha y hora ausente")
    normalized = text.replace("Z", "+00:00")
    parsed = datetime.fromisoformat(normalized)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def normalize_game_status(
    game_status: Any,
    status_text: Any,
    postponed_status: Any,
) -> str:
    text = str(status_text or "").strip().lower()
    postponed = str(postponed_status or "").strip().upper()

    if postponed in {"P", "POSTPONED"} or "postpon" in text:
        return "postponed"
    if "cancel" in text:
        return "cancelled"

    try:
        status_code = int(game_status)
    except (TypeError, ValueError) as error:
        raise ValueError("gameStatus inválido") from error

    statuses = {
        1: "scheduled",
        2: "in_progress",
        3: "finished",
    }
    if status_code not in statuses:
        raise ValueError(f"gameStatus no soportado: {status_code}")
    return statuses[status_code]


def parse_optional_score(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        score = int(value)
    except (TypeError, ValueError) as error:
        raise ValueError("Puntuación inválida") from error
    if score < 0:
        raise ValueError("Puntuación negativa")
    return score


def validate_game(
    source_game: dict[str, Any],
    season: str,
    teams_by_external_id: dict[int, str],
    ingested_at: str,
) -> tuple[dict[str, Any] | None, str | None]:
    external_id = str(source_game.get("gameId") or "").strip()
    if not external_id:
        return None, "Partido sin gameId válido"

    if not SEASON_PATTERN.fullmatch(season):
        return None, f"Temporada inválida: {season}"

    try:
        game_datetime = parse_game_datetime(
            source_game.get("gameDateTimeUTC")
        )
    except (TypeError, ValueError) as error:
        return None, f"Partido {external_id} con fecha inválida: {error}"

    try:
        status = normalize_game_status(
            source_game.get("gameStatus"),
            source_game.get("gameStatusText"),
            source_game.get("postponedStatus"),
        )
    except ValueError as error:
        return None, f"Partido {external_id}: {error}"

    away_team = source_game.get("awayTeam")
    home_team = source_game.get("homeTeam")
    if not isinstance(away_team, dict) or not isinstance(home_team, dict):
        return None, f"Partido {external_id} sin equipos"

    try:
        away_external_id = int(away_team["teamId"])
        home_external_id = int(home_team["teamId"])
    except (KeyError, TypeError, ValueError):
        return None, f"Partido {external_id} con teamId inválido"

    away_team_id = teams_by_external_id.get(away_external_id)
    home_team_id = teams_by_external_id.get(home_external_id)
    if away_team_id is None or home_team_id is None:
        non_nba_ids = [
            team_id
            for team_id in (away_external_id, home_external_id)
            if team_id < NBA_TEAM_ID_MIN or team_id > NBA_TEAM_ID_MAX
        ]
        if non_nba_ids:
            return (
                None,
                "NON_NBA_TEAM: "
                f"Partido {external_id} usa equipo no NBA "
                f"(teamId={non_nba_ids[0]})",
            )
        return (
            None,
            f"Partido {external_id} sin equipo NBA válido "
            f"(away={away_external_id}, home={home_external_id})",
        )
    if away_team_id == home_team_id:
        return None, f"Partido {external_id} tiene el mismo equipo local y visitante"

    if status == "scheduled":
        away_score = None
        home_score = None
    elif status in {"in_progress", "finished"}:
        try:
            away_score = parse_optional_score(away_team.get("score"))
            home_score = parse_optional_score(home_team.get("score"))
        except ValueError as error:
            return None, f"Partido {external_id}: {error}"
        if away_score is None or home_score is None:
            return None, f"Partido {external_id} sin puntuación disponible"
    else:
        away_score = None
        home_score = None

    payload = {
        "external_id": external_id,
        "season": season,
        "game_date": game_datetime.date().isoformat(),
        "start_time_utc": game_datetime.isoformat(),
        "status": status,
        "away_team_id": away_team_id,
        "home_team_id": home_team_id,
        "away_score": away_score,
        "home_score": home_score,
        "period": None,
        "game_clock": None,
        "source_updated_at": ingested_at,
        "updated_at": ingested_at,
    }
    return payload, None


def build_game_rows(
    source_games: list[dict[str, Any]],
    season: str,
    teams_by_external_id: dict[int, str],
    ingested_at: str,
) -> tuple[
    list[dict[str, Any]],
    list[str],
    Counter[str],
    list[str],
]:
    rows: list[dict[str, Any]] = []
    errors: list[str] = []
    status_counts: Counter[str] = Counter()
    skipped: list[str] = []
    seen_external_ids: set[str] = set()

    for source_game in source_games:
        external_id = str(source_game.get("gameId") or "").strip()
        if external_id in seen_external_ids:
            errors.append(f"gameId duplicado: {external_id}")
            continue
        seen_external_ids.add(external_id)

        row, error = validate_game(
            source_game,
            season,
            teams_by_external_id,
            ingested_at,
        )
        if error:
            if error.startswith("NON_NBA_TEAM:"):
                skipped.append(error)
                continue
            errors.append(error)
            continue
        if row is None:
            raise RuntimeError("validate_game devolvió una fila vacía")
        rows.append(row)
        status_counts[row["status"]] += 1

    return rows, errors, status_counts, skipped


def upsert_games(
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
                client.table("games")
                .upsert(batch, on_conflict="external_id")
                .execute()
            )

        try:
            response = retry(
                request,
                f"upsert games {start}-{start + len(batch)}",
            )
            upserted += len(response.data or batch)
        except Exception as error:
            errors.append(
                f"Lote {start}-{start + len(batch)}: {error}"
            )
            failed_records += len(batch)

    return upserted, errors, failed_records


def run_ingestion(client: Client, season: str) -> int:
    started_at = utc_now()
    run_id = str(uuid.uuid4())
    insert_ingestion_log(
        client,
        run_id,
        started_at,
        SOURCE,
        DATASET,
        JOB,
    )

    try:
        source = source_games(season)
        teams_by_external_id = fetch_teams(client)
        rows, validation_errors, status_counts, skipped = build_game_rows(
            source,
            season,
            teams_by_external_id,
            started_at,
        )
        upserted, upsert_errors, failed_records = upsert_games(client, rows)
        errors = validation_errors + upsert_errors
        failed = len(validation_errors) + failed_records
        status = "success" if not errors else "partial"
        if upserted == 0 and errors:
            status = "failed"

        error_message = "; ".join(errors[:10]) if errors else None
        metadata = {
            "season": season,
            "status_counts": dict(status_counts),
            "teams_mapped": len(teams_by_external_id),
            "skipped_non_nba": len(skipped),
            "error_samples": errors[:10],
        }
        update_ingestion_log(
            client,
            run_id,
            status,
            utc_now(),
            len(source),
            upserted,
            failed,
            error_message,
            metadata,
        )

        LOGGER.info(
            "Ingesta terminada: procesados=%s, upserted=%s, "
            "errores=%s, estado=%s",
            len(source),
            upserted,
            failed,
            status,
        )
        return 0 if status != "failed" else 1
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
            {"season": season, "phase": "failed", "error": str(error)},
        )
        LOGGER.error("Ingesta fallida: %s", error)
        return 1


def run_dry_run(client: Client, season: str) -> int:
    source = source_games(season)
    teams_by_external_id = fetch_teams(client)
    rows, errors, status_counts, skipped = build_game_rows(
        source,
        season,
        teams_by_external_id,
        utc_now(),
    )
    LOGGER.info(
        "Dry-run: fuente=%s, equipos=%s, filas_validas=%s, "
        "errores=%s, omitidos_no_nba=%s, estados=%s",
        len(source),
        len(teams_by_external_id),
        len(rows),
        len(errors),
        len(skipped),
        dict(status_counts),
    )
    for error in errors[:10]:
        LOGGER.warning(error)
    return 1 if errors else 0


def run_check_only(client: Client, season: str) -> int:
    source = source_games(season)
    teams_by_external_id = fetch_teams(client)
    LOGGER.info(
        "Check-only: Supabase OK, equipos=%s, partidos_fuente=%s, "
        "temporada=%s",
        len(teams_by_external_id),
        len(source),
        season,
    )
    return 0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Ingesta de partidos NBA desde nba_api hacia Supabase"
    )
    parser.add_argument(
        "--season",
        default=current_season(),
        help="Temporada NBA, por ejemplo 2026-27",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--check-only",
        action="store_true",
        help="Comprueba Supabase y nba_api sin escribir",
    )
    mode.add_argument(
        "--dry-run",
        action="store_true",
        help="Valida partidos y equipos sin escribir",
    )
    return parser.parse_args()


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    args = parse_args()
    load_environment()

    try:
        if args.check_only:
            return run_check_only(
                create_supabase_client(False),
                args.season,
            )
        if args.dry_run:
            return run_dry_run(
                create_supabase_client(False),
                args.season,
            )
        return run_ingestion(
            create_supabase_client(True),
            args.season,
        )
    except Exception as error:
        LOGGER.error("Ingesta abortada: %s", error)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
