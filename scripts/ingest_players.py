#!/usr/bin/env python3

from __future__ import annotations

import argparse
import logging
import uuid
from typing import Any

import requests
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
from nba_api.stats.endpoints import CommonAllPlayers
from nba_api.stats.library.http import NBAStatsHTTP
from nba_api.stats.static import players as nba_players
from supabase import Client


SOURCE = "nba_api"
JOB = "players"
UPSERT_BATCH_SIZE = 100
STATS_CONNECT_TIMEOUT = 15.0
STATS_READ_TIMEOUT = 45.0


def source_players() -> tuple[list[dict[str, Any]], set[int]]:
    all_players = nba_players.get_players()
    season = current_season()

    def fetch_current_players() -> Any:
        # Sesión propia y limpia para no reutilizar cookies/estado de otros
        # procesos o de la sesión global de nba_api en el mismo runner.
        session = requests.Session()
        try:
            http = NBAStatsHTTP()
            http.set_session(session)
            endpoint = CommonAllPlayers(
                is_only_current_season=1,
                season=season,
                timeout=(STATS_CONNECT_TIMEOUT, STATS_READ_TIMEOUT),
            )
            return endpoint.common_all_players.get_data_frame()
        finally:
            session.close()

    current_frame = retry(fetch_current_players, "CommonAllPlayers")
    current_rows = current_frame.to_dict("records")

    source_by_id: dict[int, dict[str, Any]] = {}
    for player in all_players:
        external_id = int(player["id"])
        if external_id in source_by_id:
            raise RuntimeError(
                f"nba_api devolvió external_id duplicado: {external_id}"
            )
        source_by_id[external_id] = dict(player)
    active_ids: set[int] = set()

    for row in current_rows:
        if int(row["ROSTERSTATUS"]) != 1:
            continue

        external_id = int(row["PERSON_ID"])
        if external_id in active_ids:
            raise RuntimeError(
                f"CommonAllPlayers devolvió external_id duplicado: "
                f"{external_id}"
            )
        active_ids.add(external_id)
        full_name = str(row.get("DISPLAY_FIRST_LAST") or "").strip()
        display_last_first = str(
            row.get("DISPLAY_LAST_COMMA_FIRST") or ""
        ).strip()
        first_name = ""
        last_name = ""
        if "," in display_last_first:
            last_name, first_name = (
                part.strip()
                for part in display_last_first.split(",", 1)
            )

        current_player = {
            "id": external_id,
            "full_name": full_name,
            "first_name": first_name or None,
            "last_name": last_name or None,
            "team_id": int(row["TEAM_ID"]) or None,
        }
        source_by_id[external_id] = {
            **source_by_id.get(external_id, {}),
            **current_player,
        }

    if not all_players:
        raise RuntimeError("nba_api no devolvió jugadores")
    if not active_ids:
        raise RuntimeError("nba_api no devolvió jugadores activos")
    return list(source_by_id.values()), active_ids


def validate_player(
    source_player: dict[str, Any],
    active_ids: set[int],
    teams_by_external_id: dict[int, str],
    ingested_at: str,
) -> tuple[dict[str, Any] | None, str | None]:
    try:
        external_id = int(source_player["id"])
    except (KeyError, TypeError, ValueError):
        return None, "Jugador sin external_id válido"

    if external_id <= 0:
        return None, f"external_id inválido: {external_id}"

    full_name = str(source_player.get("full_name") or "").strip()
    if not full_name:
        return None, f"Jugador {external_id} sin full_name"

    first_name = (
        str(source_player.get("first_name") or "").strip() or full_name
    )
    last_name = str(source_player.get("last_name") or "").strip() or None
    is_active = external_id in active_ids

    team_id: str | None = None
    raw_team_id = source_player.get("team_id")
    if raw_team_id not in (None, "", 0, "0"):
        try:
            team_external_id = int(raw_team_id)
        except (TypeError, ValueError):
            return None, f"Jugador {external_id} con team_id inválido"

        team_id = teams_by_external_id.get(team_external_id)
        if team_id is None and is_active:
            return (
                None,
                f"Jugador activo {external_id} sin equipo NBA válido "
                f"(team_id={team_external_id})",
            )

    payload = {
        "external_id": external_id,
        "full_name": full_name,
        "first_name": first_name,
        "last_name": last_name,
        "team_id": team_id,
        "is_active": is_active,
        "source_updated_at": ingested_at,
        "updated_at": ingested_at,
    }
    return payload, None


def build_player_rows(
    all_players: list[dict[str, Any]],
    active_ids: set[int],
    teams_by_external_id: dict[int, str],
    ingested_at: str,
) -> tuple[list[dict[str, Any]], list[str], int, int]:
    rows: list[dict[str, Any]] = []
    errors: list[str] = []
    active_count = 0
    inactive_count = 0

    for source_player in all_players:
        row, error = validate_player(
            source_player,
            active_ids,
            teams_by_external_id,
            ingested_at,
        )
        if error:
            errors.append(error)
            continue
        if row is None:
            raise RuntimeError("validate_player devolvió una fila vacía")
        rows.append(row)
        if row["is_active"]:
            active_count += 1
        else:
            inactive_count += 1

    return rows, errors, active_count, inactive_count


def upsert_players(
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
                client.table("players")
                .upsert(batch, on_conflict="external_id")
                .execute()
            )

        try:
            response = retry(request, f"upsert players {start}-{start + len(batch)}")
            upserted += len(response.data or batch)
        except Exception as error:
            errors.append(
                f"Lote {start}-{start + len(batch)}: {error}"
            )
            failed_records += len(batch)

    return upserted, errors, failed_records


def run_ingestion(client: Client) -> int:
    started_at = utc_now()
    run_id = str(uuid.uuid4())
    insert_ingestion_log(
        client,
        run_id,
        started_at,
        SOURCE,
        "players",
        JOB,
    )

    try:
        all_players, active_ids = source_players()
        teams_by_external_id = fetch_teams(client)
        rows, validation_errors, _, _ = build_player_rows(
            all_players,
            active_ids,
            teams_by_external_id,
            started_at,
        )
        upserted, upsert_errors, failed_records = upsert_players(
            client,
            rows,
        )
        errors = validation_errors + upsert_errors
        failed = len(validation_errors) + failed_records
        status = "success" if not errors else "partial"
        if upserted == 0 and errors:
            status = "failed"

        error_message = "; ".join(errors[:10]) if errors else None
        metadata = {
            "active_source_count": len(active_ids),
            "inactive_source_count": len(all_players) - len(active_ids),
            "teams_mapped": len(teams_by_external_id),
            "error_samples": errors[:10],
        }
        update_ingestion_log(
            client,
            run_id,
            status,
            utc_now(),
            len(all_players),
            upserted,
            failed,
            error_message,
            metadata,
        )

        LOGGER.info(
            "Ingesta terminada: procesados=%s, upserted=%s, "
            "errores=%s, estado=%s",
            len(all_players),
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
            {"phase": "failed", "error": str(error)},
        )
        LOGGER.error("Ingesta fallida: %s", error)
        return 1


def run_dry_run(client: Client) -> int:
    all_players, active_ids = source_players()
    teams_by_external_id = fetch_teams(client)
    rows, errors, active_count, inactive_count = build_player_rows(
        all_players,
        active_ids,
        teams_by_external_id,
        utc_now(),
    )
    LOGGER.info(
        "Dry-run: fuente=%s, activos=%s, inactivos=%s, "
        "equipos=%s, filas_validas=%s, errores=%s",
        len(all_players),
        active_count,
        inactive_count,
        len(teams_by_external_id),
        len(rows),
        len(errors),
    )
    for error in errors[:10]:
        LOGGER.warning(error)
    return 0


def run_check_only(client: Client) -> int:
    all_players, active_ids = source_players()
    teams_by_external_id = fetch_teams(client)
    LOGGER.info(
        "Check-only: Supabase OK, equipos=%s, jugadores_fuente=%s, activos=%s",
        len(teams_by_external_id),
        len(all_players),
        len(active_ids),
    )
    return 0


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Ingesta de jugadores NBA desde nba_api hacia Supabase"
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
        help="Valida jugadores y equipos sin escribir",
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
            return run_check_only(create_supabase_client(False))
        if args.dry_run:
            return run_dry_run(create_supabase_client(False))
        return run_ingestion(create_supabase_client(True))
    except Exception as error:
        LOGGER.error("Ingesta abortada: %s", error)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
