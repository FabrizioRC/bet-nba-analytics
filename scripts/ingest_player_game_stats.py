#!/usr/bin/env python3

from __future__ import annotations

import argparse
import logging
import re
import time
import uuid
from datetime import datetime, timezone
from typing import Any

from ingestion_common import (
    LOGGER,
    create_supabase_client,
    current_season,
    fetch_finished_games,
    fetch_players,
    fetch_teams,
    insert_ingestion_log,
    json_safe,
    load_environment,
    parse_optional_int,
    parse_optional_pct,
    retry,
    update_ingestion_log,
    utc_now,
)
from nba_api.stats.endpoints import BoxScoreTraditionalV3
from supabase import Client


SOURCE = "nba_api"
DATASET = "player_game_stats"
JOB = "player_game_stats"
UPSERT_BATCH_SIZE = 100
MINUTES_PATTERN = re.compile(
    r"^(?:(?P<colon>\d+):(?P<colon_seconds>\d{1,2})|"
    r"PT(?P<iso_minutes>\d+)M(?P<iso_seconds>\d+(?:\.\d+)?)S)$"
)


def source_player_stats(game_id: str) -> list[dict[str, Any]]:
    def request() -> list[dict[str, Any]]:
        endpoint = BoxScoreTraditionalV3(game_id=game_id, timeout=60)
        frame = endpoint.player_stats.get_data_frame()
        return frame.to_dict("records")

    rows = retry(request, f"BoxScoreTraditionalV3 {game_id}")
    if not rows:
        raise RuntimeError(f"BoxScoreTraditionalV3 no devolvió jugadores")
    return rows


def parse_minutes(value: Any) -> float | None:
    text = str(value or "").strip()
    if not text:
        return None

    match = MINUTES_PATTERN.fullmatch(text)
    if match is None:
        raise ValueError(f"Formato de minutos inválido: {text}")

    if match.group("colon") is not None:
        minutes = int(match.group("colon"))
        seconds = int(match.group("colon_seconds"))
    else:
        minutes = int(match.group("iso_minutes"))
        seconds = float(match.group("iso_seconds"))

    if seconds < 0 or seconds > 60:
        raise ValueError(f"Segundos inválidos: {text}")
    total_seconds = minutes * 60 + seconds
    return round(total_seconds / 60, 2)


def validate_player_game_stat(
    source_stat: dict[str, Any],
    game: dict[str, Any],
    players_by_external_id: dict[int, str],
    teams_by_external_id: dict[int, str],
    ingested_at: str,
) -> tuple[dict[str, Any] | None, str | None]:
    game_external_id = str(game["external_id"])

    try:
        player_external_id = int(source_stat["personId"])
        team_external_id = int(source_stat["teamId"])
    except (KeyError, TypeError, ValueError):
        return None, f"Partido {game_external_id} con jugador/equipo inválido"

    player_id = players_by_external_id.get(player_external_id)
    team_id = teams_by_external_id.get(team_external_id)
    if player_id is None:
        return (
            None,
            "SKIP_MISSING_PLAYER: "
            f"Partido {game_external_id}: jugador externo "
            f"{player_external_id} no existe en players",
        )
    if team_id is None:
        return (
            None,
            f"Partido {game_external_id}: equipo externo "
            f"{team_external_id} no existe en teams",
        )

    try:
        minutes = parse_minutes(source_stat.get("minutes"))
        points = parse_optional_int(source_stat.get("points"))
        rebounds = parse_optional_int(source_stat.get("reboundsTotal"))
        assists = parse_optional_int(source_stat.get("assists"))
        steals = parse_optional_int(source_stat.get("steals"))
        blocks = parse_optional_int(source_stat.get("blocks"))
        turnovers = parse_optional_int(source_stat.get("turnovers"))
        field_goals_made = parse_optional_int(
            source_stat.get("fieldGoalsMade")
        )
        field_goals_attempted = parse_optional_int(
            source_stat.get("fieldGoalsAttempted")
        )
        free_throws_made = parse_optional_int(
            source_stat.get("freeThrowsMade")
        )
        free_throws_attempted = parse_optional_int(
            source_stat.get("freeThrowsAttempted")
        )
        offensive_rebounds = parse_optional_int(
            source_stat.get("reboundsOffensive")
        )
        defensive_rebounds = parse_optional_int(
            source_stat.get("reboundsDefensive")
        )
        personal_fouls = parse_optional_int(
            source_stat.get("foulsPersonal")
        )
        field_goal_pct = parse_optional_pct(
            source_stat.get("fieldGoalsPercentage")
        )
        free_throw_pct = parse_optional_pct(
            source_stat.get("freeThrowsPercentage")
        )
    except ValueError as error:
        return (
            None,
            f"Partido {game_external_id}, jugador "
            f"{player_external_id}: {error}",
        )

    comment = str(source_stat.get("comment") or "").strip()
    did_not_play = bool(comment)
    # `position` defaults to "" for non-starters and holds "G", "F", "C" etc. for starters.
    starter = str(source_stat.get("position") or "").strip() != ""
    raw_payload = json_safe(source_stat)
    raw_payload["personal_fouls"] = personal_fouls
    raw_payload["field_goal_pct"] = field_goal_pct
    raw_payload["free_throw_pct"] = free_throw_pct

    payload = {
        "game_id": game["id"],
        "player_id": player_id,
        "team_id": team_id,
        "season": game["season"],
        "started": starter,
        "did_not_play": did_not_play,
        "minutes": minutes,
        "points": points,
        "rebounds": rebounds,
        "assists": assists,
        "steals": steals,
        "blocks": blocks,
        "turnovers": turnovers,
        "field_goals_made": field_goals_made,
        "field_goals_attempted": field_goals_attempted,
        "free_throws_made": free_throws_made,
        "free_throws_attempted": free_throws_attempted,
        "offensive_rebounds": offensive_rebounds,
        "defensive_rebounds": defensive_rebounds,
        "raw_payload": raw_payload,
        "source_updated_at": ingested_at,
        "updated_at": ingested_at,
    }
    return payload, None


def build_player_game_stats_rows(
    game: dict[str, Any],
    source_stats: list[dict[str, Any]],
    players_by_external_id: dict[int, str],
    teams_by_external_id: dict[int, str],
    ingested_at: str,
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    rows: list[dict[str, Any]] = []
    errors: list[str] = []
    skipped: list[str] = []
    seen_player_ids: set[int] = set()

    for source_stat in source_stats:
        try:
            player_external_id = int(source_stat["personId"])
        except (KeyError, TypeError, ValueError):
            errors.append(
                f"Partido {game['external_id']} con jugador inválido"
            )
            continue

        if player_external_id in seen_player_ids:
            errors.append(
                f"Partido {game['external_id']}: jugador externo "
                f"duplicado {player_external_id}"
            )
            continue
        seen_player_ids.add(player_external_id)

        row, error = validate_player_game_stat(
            source_stat,
            game,
            players_by_external_id,
            teams_by_external_id,
            ingested_at,
        )
        if error:
            if error.startswith("SKIP_MISSING_PLAYER:"):
                skipped.append(error)
                continue
            errors.append(error)
            continue
        if row is None:
            raise RuntimeError("validate_player_game_stat devolvió fila vacía")
        rows.append(row)

    return rows, errors, skipped


def upsert_player_game_stats(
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
                client.table("player_game_stats")
                .upsert(batch, on_conflict="game_id,player_id")
                .execute()
            )

        try:
            response = retry(
                request,
                f"upsert player_game_stats {start}-{start + len(batch)}",
            )
            upserted += len(response.data or batch)
        except Exception as error:
            errors.append(
                f"Lote {start}-{start + len(batch)}: {error}"
            )
            failed_records += len(batch)

    return upserted, errors, failed_records


def run_ingestion(
    client: Client,
    season: str | None,
    game_id: str | None,
    limit: int,
    offset: int,
    request_delay: float,
) -> int:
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
        games = fetch_finished_games(
            client,
            season,
            game_id,
            limit,
            offset,
        )
        if not games:
            raise RuntimeError("No se encontraron partidos finalizados")

        players_by_external_id = fetch_players(client)
        teams_by_external_id = fetch_teams(client)
        all_rows: list[dict[str, Any]] = []
        errors: list[str] = []
        skipped_missing_players: list[str] = []
        validation_failed = 0
        source_rows = 0
        games_failed = 0

        for game in games:
            try:
                source_stats = source_player_stats(game["external_id"])
                source_rows += len(source_stats)
                rows, validation_errors, skipped = build_player_game_stats_rows(
                    game,
                    source_stats,
                    players_by_external_id,
                    teams_by_external_id,
                    started_at,
                )
                all_rows.extend(rows)
                errors.extend(validation_errors)
                validation_failed += len(validation_errors)
                skipped_missing_players.extend(skipped)
            except Exception as error:
                games_failed += 1
                errors.append(
                    f"Partido {game['external_id']}: {error}"
                )

            if request_delay > 0:
                time.sleep(request_delay)

        upserted, upsert_errors, failed_records = upsert_player_game_stats(
            client,
            all_rows,
        )
        errors.extend(upsert_errors)
        failed = validation_failed + games_failed + failed_records
        status = "success" if not errors else "partial"
        if upserted == 0 and errors:
            status = "failed"

        error_message = "; ".join(errors[:10]) if errors else None
        metadata = {
            "season": season or "all",
            "game_id": game_id,
            "games_selected": len(games),
            "games_failed": games_failed,
            "source_rows": source_rows,
            "skipped_missing_players": len(skipped_missing_players),
            "players_mapped": len(players_by_external_id),
            "teams_mapped": len(teams_by_external_id),
            "error_samples": errors[:10],
        }
        update_ingestion_log(
            client,
            run_id,
            status,
            utc_now(),
            source_rows,
            upserted,
            failed,
            error_message,
            metadata,
        )

        LOGGER.info(
            "Ingesta terminada: partidos=%s, fuente=%s, upserted=%s, "
            "errores=%s, estado=%s",
            len(games),
            source_rows,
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
            {
                "season": season or "all",
                "game_id": game_id,
                "phase": "failed",
                "error": str(error),
            },
        )
        LOGGER.error("Ingesta fallida: %s", error)
        return 1


def run_dry_run(
    client: Client,
    season: str | None,
    game_id: str | None,
    limit: int,
    offset: int,
    request_delay: float,
) -> int:
    games = fetch_finished_games(
        client,
        season,
        game_id,
        limit,
        offset,
    )
    if not games:
        LOGGER.error("No se encontraron partidos finalizados")
        return 1

    players_by_external_id = fetch_players(client)
    teams_by_external_id = fetch_teams(client)
    valid_rows = 0
    errors: list[str] = []
    skipped_missing_players: list[str] = []
    source_rows = 0

    for game in games:
        try:
            source_stats = source_player_stats(game["external_id"])
            source_rows += len(source_stats)
            rows, validation_errors, skipped = build_player_game_stats_rows(
                game,
                source_stats,
                players_by_external_id,
                teams_by_external_id,
                utc_now(),
            )
            valid_rows += len(rows)
            errors.extend(validation_errors)
            skipped_missing_players.extend(skipped)
        except Exception as error:
            errors.append(f"Partido {game['external_id']}: {error}")
        if request_delay > 0:
            time.sleep(request_delay)

    LOGGER.info(
        "Dry-run: partidos=%s, fuente=%s, filas_validas=%s, "
        "errores=%s, omitidos_jugador_no_existente=%s",
        len(games),
        source_rows,
        valid_rows,
        len(errors),
        len(skipped_missing_players),
    )
    for error in errors[:10]:
        LOGGER.warning(error)
    return 1 if errors else 0


def run_check_only(
    client: Client,
    season: str | None,
    game_id: str | None,
) -> int:
    games = fetch_finished_games(
        client,
        season,
        game_id,
        limit=1,
    )
    if not games:
        LOGGER.error("No se encontraron partidos finalizados")
        return 1
    source_stats = source_player_stats(games[0]["external_id"])
    LOGGER.info(
        "Check-only: Supabase OK, partido=%s, filas_fuente=%s",
        games[0]["external_id"],
        len(source_stats),
    )
    return 0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Ingesta de estadísticas individuales NBA"
    )
    parser.add_argument(
        "--season",
        default=current_season(),
        help="Temporada, 'all' para histórico, o omitir para actual",
    )
    parser.add_argument("--game-id", help="Procesa solo este gameId")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--offset", type=int, default=0)
    parser.add_argument("--request-delay", type=float, default=0.25)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--check-only",
        action="store_true",
        help="Comprueba Supabase y una fuente sin escribir",
    )
    mode.add_argument(
        "--dry-run",
        action="store_true",
        help="Valida estadísticas sin escribir",
    )
    return parser.parse_args()


def resolve_season(value: str) -> str | None:
    if value.lower() == "all":
        return None
    if not re.fullmatch(r"\d{4}-\d{2}", value):
        raise ValueError("Temporada inválida; usa 2026-27 o all")
    return value


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    args = parse_args()
    load_environment()

    try:
        season = resolve_season(args.season)
        if args.limit < 0 or args.offset < 0:
            raise ValueError("limit y offset deben ser >= 0")
        if args.request_delay < 0:
            raise ValueError("request-delay debe ser >= 0")

        client = create_supabase_client(
            require_service_role=not (args.check_only or args.dry_run)
        )
        if args.check_only:
            return run_check_only(client, season, args.game_id)
        if args.dry_run:
            return run_dry_run(
                client,
                season,
                args.game_id,
                args.limit,
                args.offset,
                args.request_delay,
            )
        return run_ingestion(
            client,
            season,
            args.game_id,
            args.limit,
            args.offset,
            args.request_delay,
        )
    except Exception as error:
        LOGGER.error("Ingesta abortada: %s", error)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
