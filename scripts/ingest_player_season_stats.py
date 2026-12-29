#!/usr/bin/env python3

from __future__ import annotations

import argparse
import logging
import re
import uuid
from typing import Any

from ingestion_common import (
    LOGGER,
    PAGE_SIZE,
    create_supabase_client,
    current_season,
    fetch_players,
    fetch_teams,
    insert_ingestion_log,
    json_safe,
    load_environment,
    parse_optional_decimal,
    parse_optional_int,
    parse_optional_pct,
    parse_optional_signed_decimal,
    parse_optional_signed_int,
    retry,
    update_ingestion_log,
    utc_now,
)
from nba_api.stats.endpoints import LeagueDashPlayerStats
from supabase import Client


SOURCE = "nba_api"
DATASET = "player_season_stats"
JOB = "player_season_stats"
UPSERT_BATCH_SIZE = 100
SEASON_PATTERN = re.compile(r"^\d{4}-\d{2}$")
SEASON_TYPES = {
    "Preseason",
    "Regular Season",
    "Playoffs",
    "All Star",
}


def source_season_stats(
    season: str,
    season_type: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    def request(per_mode: str) -> list[dict[str, Any]]:
        endpoint = LeagueDashPlayerStats(
            season=season,
            season_type_all_star=season_type,
            per_mode_detailed=per_mode,
            plus_minus="Y",
            timeout=60,
        )
        frame = endpoint.league_dash_player_stats.get_data_frame()
        return frame.to_dict("records")

    totals = retry(
        lambda: request("Totals"),
        f"LeagueDashPlayerStats Totals {season} {season_type}",
    )
    per_game = retry(
        lambda: request("PerGame"),
        f"LeagueDashPlayerStats PerGame {season} {season_type}",
    )

    if not totals:
        raise RuntimeError(
            f"No se encontraron estadísticas totales para {season}"
        )
    if not per_game:
        raise RuntimeError(
            f"No se encontraron estadísticas por partido para {season}"
        )
    return totals, per_game


def row_key(row: dict[str, Any]) -> tuple[int, int]:
    try:
        return int(row["PLAYER_ID"]), int(row["TEAM_ID"])
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError("PLAYER_ID o TEAM_ID inválido") from error


def parse_source_rows(
    rows: list[dict[str, Any]],
) -> tuple[dict[tuple[int, int], dict[str, Any]], list[str]]:
    by_key: dict[tuple[int, int], dict[str, Any]] = {}
    errors: list[str] = []

    for row in rows:
        try:
            key = row_key(row)
        except ValueError as error:
            errors.append(str(error))
            continue
        if key in by_key:
            errors.append(
                f"Fila fuente duplicada para jugador/equipo {key}"
            )
            continue
        by_key[key] = row

    return by_key, errors


def validate_season_stat(
    totals_row: dict[str, Any],
    per_game_row: dict[str, Any],
    season: str,
    season_type: str,
    players_by_external_id: dict[int, str],
    teams_by_external_id: dict[int, str],
    ingested_at: str,
) -> tuple[dict[str, Any] | None, str | None]:
    try:
        player_external_id, team_external_id = row_key(totals_row)
    except ValueError as error:
        return None, str(error)

    player_id = players_by_external_id.get(player_external_id)
    if player_id is None:
        return (
            None,
            f"Jugador externo {player_external_id} no existe en players",
        )

    if team_external_id == 0:
        return (
            None,
            "SKIP_NO_TEAM: "
            f"Jugador {player_external_id} no tiene equipo único "
            "en la fuente",
        )

    team_id = teams_by_external_id.get(team_external_id)
    if team_id is None:
        return (
            None,
            f"Equipo externo {team_external_id} no existe en teams",
        )

    try:
        games_played = parse_optional_int(totals_row.get("GP"))
        minutes_total = parse_optional_decimal(totals_row.get("MIN"))
        points_total = parse_optional_int(totals_row.get("PTS"))
        rebounds_total = parse_optional_int(totals_row.get("REB"))
        assists_total = parse_optional_int(totals_row.get("AST"))
        steals_total = parse_optional_int(totals_row.get("STL"))
        blocks_total = parse_optional_int(totals_row.get("BLK"))
        turnovers_total = parse_optional_int(totals_row.get("TOV"))
        field_goals_made = parse_optional_int(totals_row.get("FGM"))
        field_goals_attempted = parse_optional_int(totals_row.get("FGA"))
        three_pointers_made = parse_optional_int(totals_row.get("FG3M"))
        three_pointers_attempted = parse_optional_int(totals_row.get("FG3A"))
        free_throws_made = parse_optional_int(totals_row.get("FTM"))
        free_throws_attempted = parse_optional_int(totals_row.get("FTA"))
        offensive_rebounds_total = parse_optional_int(
            totals_row.get("OREB")
        )
        defensive_rebounds_total = parse_optional_int(
            totals_row.get("DREB")
        )
        personal_fouls_total = parse_optional_int(totals_row.get("PF"))
        plus_minus_total = parse_optional_signed_int(
            totals_row.get("PLUS_MINUS")
        )

        minutes_per_game = parse_optional_decimal(per_game_row.get("MIN"))
        points_per_game = parse_optional_decimal(per_game_row.get("PTS"))
        rebounds_per_game = parse_optional_decimal(per_game_row.get("REB"))
        assists_per_game = parse_optional_decimal(per_game_row.get("AST"))
        steals_per_game = parse_optional_decimal(per_game_row.get("STL"))
        blocks_per_game = parse_optional_decimal(per_game_row.get("BLK"))
        turnovers_per_game = parse_optional_decimal(per_game_row.get("TOV"))
        offensive_rebounds_per_game = parse_optional_decimal(
            per_game_row.get("OREB")
        )
        defensive_rebounds_per_game = parse_optional_decimal(
            per_game_row.get("DREB")
        )
        personal_fouls_per_game = parse_optional_decimal(
            per_game_row.get("PF")
        )
        plus_minus_per_game = parse_optional_signed_decimal(
            per_game_row.get("PLUS_MINUS")
        )

        field_goal_pct = parse_optional_pct(totals_row.get("FG_PCT"))
        three_point_pct = parse_optional_pct(totals_row.get("FG3_PCT"))
        free_throw_pct = parse_optional_pct(totals_row.get("FT_PCT"))
    except ValueError as error:
        return (
            None,
            f"Jugador {player_external_id}: {error}",
        )

    payload = {
        "player_id": player_id,
        "team_id": team_id,
        "season": season,
        "season_type": season_type,
        "games_played": games_played,
        "games_started": None,
        "minutes_total": minutes_total,
        "minutes_per_game": minutes_per_game,
        "points_total": points_total,
        "points_per_game": points_per_game,
        "rebounds_total": rebounds_total,
        "rebounds_per_game": rebounds_per_game,
        "assists_total": assists_total,
        "assists_per_game": assists_per_game,
        "steals_total": steals_total,
        "steals_per_game": steals_per_game,
        "blocks_total": blocks_total,
        "blocks_per_game": blocks_per_game,
        "turnovers_total": turnovers_total,
        "turnovers_per_game": turnovers_per_game,
        "field_goals_made": field_goals_made,
        "field_goals_attempted": field_goals_attempted,
        "field_goal_pct": field_goal_pct,
        "three_pointers_made": three_pointers_made,
        "three_pointers_attempted": three_pointers_attempted,
        "three_point_pct": three_point_pct,
        "free_throws_made": free_throws_made,
        "free_throws_attempted": free_throws_attempted,
        "free_throw_pct": free_throw_pct,
        "offensive_rebounds_total": offensive_rebounds_total,
        "offensive_rebounds_per_game": offensive_rebounds_per_game,
        "defensive_rebounds_total": defensive_rebounds_total,
        "defensive_rebounds_per_game": defensive_rebounds_per_game,
        "personal_fouls_total": personal_fouls_total,
        "personal_fouls_per_game": personal_fouls_per_game,
        "plus_minus_total": plus_minus_total,
        "plus_minus_per_game": plus_minus_per_game,
        "raw_payload": {
            "totals": json_safe(totals_row),
            "per_game": json_safe(per_game_row),
        },
        "source_updated_at": ingested_at,
        "updated_at": ingested_at,
    }
    return payload, None


def build_season_rows(
    totals_rows: list[dict[str, Any]],
    per_game_rows: list[dict[str, Any]],
    season: str,
    season_type: str,
    players_by_external_id: dict[int, str],
    teams_by_external_id: dict[int, str],
    ingested_at: str,
) -> tuple[list[dict[str, Any]], list[str], list[str]]:
    totals_by_key, source_errors = parse_source_rows(totals_rows)
    per_game_by_key, per_game_errors = parse_source_rows(per_game_rows)
    errors = source_errors + per_game_errors
    skipped: list[str] = []
    rows: list[dict[str, Any]] = []

    for key in totals_by_key:
        if key not in per_game_by_key:
            errors.append(
                f"Sin datos por partido para jugador/equipo {key}"
            )
            continue

        row, error = validate_season_stat(
            totals_by_key[key],
            per_game_by_key[key],
            season,
            season_type,
            players_by_external_id,
            teams_by_external_id,
            ingested_at,
        )
        if error:
            if error.startswith("SKIP_NO_TEAM:"):
                skipped.append(error)
            else:
                errors.append(error)
            continue
        if row is None:
            raise RuntimeError("validate_season_stat devolvió fila vacía")
        rows.append(row)

    for key in per_game_by_key:
        if key not in totals_by_key:
            errors.append(
                f"Sin datos totales para jugador/equipo {key}"
            )

    return rows, errors, skipped


def upsert_season_stats(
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
                client.table("player_season_stats")
                .upsert(
                    batch,
                    on_conflict="player_id,season,season_type,team_id",
                )
                .execute()
            )

        try:
            response = retry(
                request,
                f"upsert player_season_stats {start}-{start + len(batch)}",
            )
            upserted += len(response.data or batch)
        except Exception as error:
            errors.append(
                f"Lote {start}-{start + len(batch)}: {error}"
            )
            failed_records += len(batch)

    return upserted, errors, failed_records


def prune_stale_season_rows(
    client: Client,
    season: str,
    season_type: str,
    kept_keys: set[tuple[str, str]],
) -> tuple[int, list[str]]:
    """Elimina filas de temporada que la fuente oficial ya no reporta.

    Tras un upsert completo con LeagueDashPlayerStats, `kept_keys` contiene los
    pares (player_id, team_id) que el oficial reporta hoy para esa temporada y
    tipo. Cualquier otra fila (p. ej. un equipo anterior de un jugador
    traspasado) es obsoleta y se elimina para no mezclar equipos.
    """
    deleted = 0
    errors: list[str] = []

    def request() -> Any:
        return (
            client.table("player_season_stats")
            .select("id,player_id,team_id")
            .eq("season", season)
            .eq("season_type", season_type)
            .execute()
        )

    try:
        response = retry(request, f"filas player_season_stats {season} {season_type}")
    except Exception as error:  # noqa: BLE001
        return 0, [f"No se pudieron leer filas de temporada: {error}"]

    stale_ids = [
        row["id"]
        for row in (response.data or [])
        if (str(row.get("player_id")), str(row.get("team_id"))) not in kept_keys
    ]
    for start in range(0, len(stale_ids), UPSERT_BATCH_SIZE):
        batch = stale_ids[start : start + UPSERT_BATCH_SIZE]

        def delete_request() -> Any:
            return (
                client.table("player_season_stats")
                .delete()
                .in_("id", batch)
                .execute()
            )

        try:
            retry(delete_request, f"eliminar filas temporada obsoletas {season}")
            deleted += len(batch)
        except Exception as error:  # noqa: BLE001
            errors.append(f"No se pudieron eliminar filas de temporada obsoletas: {error}")

    return deleted, errors


def source_season_stats_from_game_logs(
    client: Client,
    season: str,
    players_by_external_id: dict[int, str],
    teams_by_external_id: dict[int, str],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Respaldo real: agrega `player_game_stats` en función (formato LeagueDashPlayerStats).

    Se usa cuando stats.nba.com (LeagueDashPlayerStats) no responde. Solo
    agrega partidos finalizados de temporada regular de la temporada vigente,
    para jugadores activos con equipo. No inventa valores: un jugador sin
    partidos no aparece.
    """
    # IDs internos de partidos finalizados de temporada regular con su fecha
    games: list[dict[str, Any]] = []
    start = 0
    while True:
        end = start + PAGE_SIZE - 1

        def request_games() -> Any:
            return (
                client.table("games")
                .select("id,external_id")
                .eq("season", season)
                .eq("status", "finished")
                .order("external_id")
                .range(start, end)
                .execute()
            )

        page = retry(request_games, f"consulta games {start}-{end}").data or []
        if not page:
            break
        games.extend(
            game
            for game in page
            if str(game.get("external_id") or "").startswith(("002", "004"))
        )
        if len(page) < PAGE_SIZE:
            break
        start += PAGE_SIZE
    finished_ids = {str(game["id"]) for game in games}
    if not finished_ids:
        return [], []

    internal_by_player_external = {
        external_id: internal_id
        for external_id, internal_id in players_by_external_id.items()
    }
    internal_ids = set(internal_by_player_external.values())

    agg: dict[tuple[int, int], dict[str, float]] = {}
    start = 0
    while True:
        end = start + PAGE_SIZE - 1

        def request_stats() -> Any:
            return (
                client.table("player_game_stats")
                .select(
                    "player_id,team_id,game_id,minutes,points,rebounds,assists,"
                    "steals,blocks,turnovers,field_goals_made,field_goals_attempted,"
                    "free_throws_made,free_throws_attempted,offensive_rebounds,"
                    "defensive_rebounds,did_not_play"
                )
                .eq("season", season)
                .order("id")
                .range(start, end)
                .execute()
            )

        page = retry(request_stats, f"consulta player_game_stats {start}-{end}").data or []
        if not page:
            break
        for row in page:
            if str(row.get("game_id")) not in finished_ids:
                continue
            player_id = str(row.get("player_id") or "")
            if player_id not in internal_ids:
                continue
            if row.get("did_not_play") or row.get("minutes") is None:
                continue
            team_id = str(row.get("team_id") or "")
            key = (player_id, team_id)
            bucket = agg.setdefault(
                key,
                {
                    "gp": 0,
                    "min": 0.0,
                    "pts": 0.0,
                    "reb": 0.0,
                    "ast": 0.0,
                    "stl": 0.0,
                    "blk": 0.0,
                    "tov": 0.0,
                    "fgm": 0.0,
                    "fga": 0.0,
                    "ftm": 0.0,
                    "fta": 0.0,
                    "oreb": 0.0,
                    "dreb": 0.0,
                },
            )
            bucket["gp"] += 1
            bucket["min"] += float(row.get("minutes") or 0)
            bucket["pts"] += float(row.get("points") or 0)
            bucket["reb"] += float(row.get("rebounds") or 0)
            bucket["ast"] += float(row.get("assists") or 0)
            bucket["stl"] += float(row.get("steals") or 0)
            bucket["blk"] += float(row.get("blocks") or 0)
            bucket["tov"] += float(row.get("turnovers") or 0)
            bucket["fgm"] += float(row.get("field_goals_made") or 0)
            bucket["fga"] += float(row.get("field_goals_attempted") or 0)
            bucket["ftm"] += float(row.get("free_throws_made") or 0)
            bucket["fta"] += float(row.get("free_throws_attempted") or 0)
            bucket["oreb"] += float(row.get("offensive_rebounds") or 0)
            bucket["dreb"] += float(row.get("defensive_rebounds") or 0)
        if len(page) < PAGE_SIZE:
            break
        start += PAGE_SIZE

    external_by_internal = {
        internal_id: external_id
        for external_id, internal_id in players_by_external_id.items()
    }
    team_external_by_internal = {
        internal_id: int(external_id)
        for external_id, internal_id in teams_by_external_id.items()
    }

    def pair(made: float, attempted: float) -> float | None:
        if attempted <= 0:
            return None
        return round(made / attempted, 4)

    totals_rows: list[dict[str, Any]] = []
    per_game_rows: list[dict[str, Any]] = []
    for (player_internal, team_internal), values in agg.items():
        player_external = external_by_internal.get(player_internal)
        team_external = team_external_by_internal.get(team_internal)
        if not player_external or not team_external:
            continue
        gp = values["gp"] or 1
        base = {
            "PLAYER_ID": player_external,
            "TEAM_ID": team_external,
            "GP": gp,
        }
        totals_rows.append(
            {
                **base,
                "MIN": values["min"],
                "PTS": values["pts"],
                "REB": values["reb"],
                "AST": values["ast"],
                "STL": values["stl"],
                "BLK": values["blk"],
                "TOV": values["tov"],
                "FGM": values["fgm"],
                "FGA": values["fga"],
                "FG_PCT": pair(values["fgm"], values["fga"]),
                "FTM": values["ftm"],
                "FTA": values["fta"],
                "FT_PCT": pair(values["ftm"], values["fta"]),
                "OREB": values["oreb"],
                "DREB": values["dreb"],
            }
        )
        per_game_rows.append(
            {
                **base,
                "MIN": round(values["min"] / gp, 2),
                "PTS": round(values["pts"] / gp, 2),
                "REB": round(values["reb"] / gp, 2),
                "AST": round(values["ast"] / gp, 2),
                "STL": round(values["stl"] / gp, 2),
                "BLK": round(values["blk"] / gp, 2),
                "TOV": round(values["tov"] / gp, 2),
                "OREB": round(values["oreb"] / gp, 2),
                "DREB": round(values["dreb"] / gp, 2),
            }
        )
    return totals_rows, per_game_rows


def source_season_stats_with_fallback(
    client: Client,
    season: str,
    season_type: str,
    players_by_external_id: dict[int, str],
    teams_by_external_id: dict[int, str],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str]:
    """stats.nba.com y, si falla, agregado real desde player_game_stats."""
    try:
        totals, per_game = source_season_stats(season, season_type)
        return totals, per_game, "stats.nba.com"
    except Exception as error:  # noqa: BLE001
        LOGGER.warning(
            "LeagueDashPlayerStats %s falló (%s); se agrega desde player_game_stats",
            season,
            error,
        )
    if season_type != "Regular Season":
        raise RuntimeError(
            f"No hay respaldo para season_type={season_type!r}: solo temporada regular"
        )
    totals, per_game = source_season_stats_from_game_logs(
        client,
        season,
        players_by_external_id,
        teams_by_external_id,
    )
    if not totals:
        raise RuntimeError(
            f"No hay respaldo de estadísticas de temporada desde player_game_stats para {season}"
        )
    return totals, per_game, "player_game_stats"


def run_ingestion(
    client: Client,
    season: str,
    season_type: str,
    limit: int,
    offset: int,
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
        players_by_external_id = fetch_players(client)
        teams_by_external_id = fetch_teams(client)
        totals, per_game, source = source_season_stats_with_fallback(
            client,
            season,
            season_type,
            players_by_external_id,
            teams_by_external_id,
        )
        selected_totals = totals[offset : offset + limit] if limit > 0 else totals[offset:]
        selected_keys = {row_key(row) for row in selected_totals}
        selected_per_game = [
            row for row in per_game if row_key(row) in selected_keys
        ]

        rows, validation_errors, skipped = build_season_rows(
            selected_totals,
            selected_per_game,
            season,
            season_type,
            players_by_external_id,
            teams_by_external_id,
            started_at,
        )
        upserted, upsert_errors, failed_records = upsert_season_stats(
            client,
            rows,
        )
        errors = validation_errors + upsert_errors
        failed = len(validation_errors) + failed_records

        # Solo en una pasada completa con la fuente oficial (no con limit/
        # offset y no con el agregado de respaldo) se podan las filas que la
        # fuente ya no reporta para esa temporada/tipo.
        pruned = 0
        if (
            source == "stats.nba.com"
            and limit == 0
            and offset == 0
            and rows
            and not errors
        ):
            kept_keys = {(row["player_id"], row["team_id"]) for row in rows}
            pruned, prune_errors = prune_stale_season_rows(
                client, season, season_type, kept_keys
            )
            errors.extend(prune_errors)
        status = "success" if not errors else "partial"
        if upserted == 0 and errors:
            status = "failed"

        error_message = "; ".join(errors[:10]) if errors else None
        metadata = {
            "season": season,
            "season_type": season_type,
            "source": source,
            "source_totals": len(totals),
            "source_per_game": len(per_game),
            "selected": len(selected_totals),
            "skipped_no_team": len(skipped),
            "players_mapped": len(players_by_external_id),
            "teams_mapped": len(teams_by_external_id),
            "pruned_rows": pruned,
            "error_samples": errors[:10],
        }
        update_ingestion_log(
            client,
            run_id,
            status,
            utc_now(),
            len(selected_totals),
            upserted,
            failed,
            error_message,
            metadata,
        )

        LOGGER.info(
            "Ingesta terminada: fuente=%s, procesados=%s, upserted=%s, "
            "errores=%s, estado=%s",
            source,
            len(selected_totals),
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
                "season": season,
                "season_type": season_type,
                "phase": "failed",
                "error": str(error),
            },
        )
        LOGGER.error("Ingesta fallida: %s", error)
        return 1


def run_dry_run(
    client: Client,
    season: str,
    season_type: str,
    limit: int,
    offset: int,
) -> int:
    players_by_external_id = fetch_players(client)
    teams_by_external_id = fetch_teams(client)
    totals, per_game, source = source_season_stats_with_fallback(
        client,
        season,
        season_type,
        players_by_external_id,
        teams_by_external_id,
    )
    selected_totals = totals[offset : offset + limit] if limit > 0 else totals[offset:]
    selected_keys = {row_key(row) for row in selected_totals}
    selected_per_game = [
        row for row in per_game if row_key(row) in selected_keys
    ]

    rows, errors, skipped = build_season_rows(
        selected_totals,
        selected_per_game,
        season,
        season_type,
        players_by_external_id,
        teams_by_external_id,
        utc_now(),
    )

    LOGGER.info(
        "Dry-run: fuente=%s, fuente_totales=%s, fuente_per_game=%s, "
        "seleccionados=%s, filas_validas=%s, errores=%s, "
        "omitidos_sin_equipo=%s",
        source,
        len(totals),
        len(per_game),
        len(selected_totals),
        len(rows),
        len(errors),
        len(skipped),
    )
    for error in errors[:10]:
        LOGGER.warning(error)
    return 1 if errors else 0


def run_check_only(
    client: Client,
    season: str,
    season_type: str,
) -> int:
    players_by_external_id = fetch_players(client)
    teams_by_external_id = fetch_teams(client)
    totals, per_game, source = source_season_stats_with_fallback(
        client,
        season,
        season_type,
        players_by_external_id,
        teams_by_external_id,
    )
    LOGGER.info(
        "Check-only: Supabase OK, temporada=%s, tipo=%s, fuente=%s, "
        "totales=%s, per_game=%s",
        season,
        season_type,
        source,
        len(totals),
        len(per_game),
    )
    return 0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Ingesta de estadísticas de temporada por jugador"
    )
    parser.add_argument(
        "--season",
        default=current_season(),
        help="Temporada NBA, por ejemplo 2026-27",
    )
    parser.add_argument(
        "--season-type",
        default="Regular Season",
        choices=sorted(SEASON_TYPES),
    )
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--offset", type=int, default=0)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--check-only",
        action="store_true",
        help="Comprueba Supabase y nba_api sin escribir",
    )
    mode.add_argument(
        "--dry-run",
        action="store_true",
        help="Valida estadísticas sin escribir",
    )
    return parser.parse_args()


def validate_args(season: str, limit: int, offset: int) -> None:
    if not SEASON_PATTERN.fullmatch(season):
        raise ValueError("Temporada inválida; usa formato 2026-27")
    if limit < 0 or offset < 0:
        raise ValueError("limit y offset deben ser >= 0")


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    args = parse_args()
    load_environment()

    try:
        validate_args(args.season, args.limit, args.offset)
        client = create_supabase_client(
            require_service_role=not (args.check_only or args.dry_run)
        )
        if args.check_only:
            return run_check_only(
                client,
                args.season,
                args.season_type,
            )
        if args.dry_run:
            return run_dry_run(
                client,
                args.season,
                args.season_type,
                args.limit,
                args.offset,
            )
        return run_ingestion(
            client,
            args.season,
            args.season_type,
            args.limit,
            args.offset,
        )
    except Exception as error:
        LOGGER.error("Ingesta abortada: %s", error)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
