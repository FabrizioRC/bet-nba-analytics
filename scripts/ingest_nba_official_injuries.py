#!/usr/bin/env python3
"""Ingesta del NBA Official Injury Report (PDF) hacia Supabase.

Escribe en la misma tabla `injury_snapshots` que la ingesta de ESPN, con
`source = "nba_official"`. El índice único `(player_id, snapshot_at, source)`
evita duplicados y conserva el historial (upsert, sin deletes).

Cada fila guarda:
- `snapshot_at`: hora real de publicación del reporte (PDF + Last-Modified).
- `status`: estado oficial tal cual (Available / Out / Questionable / Probable / Doubtful).
- `designation`: mismo estado canónico.
- `reason`: motivo publicado (p. ej. "Injury/Illness - Right Thumb Sprain").
- `source`: "nba_official".
- `source_url`: URL del PDF del reporte.
- `raw_payload`: `report` (slot, fecha/hora de publicación, url), `row` (partido,
  fecha, hora ET, equipo, jugador, estado, motivo) y `derived` (frescura).

Los equipos `NOT YET SUBMITTED` y los jugadores que no aparecen en el reporte
NO generan fila (no son un estado de ningún jugador y nunca equivalen a
`Available`). Los metadatos del reporte (partidos, equipos pendientes) se
guardan en `ingestion_logs.metadata`.

Uso:
    python scripts/ingest_nba_official_injuries.py --dry-run
    python scripts/ingest_nba_official_injuries.py
    python scripts/ingest_nba_official_injuries.py --game-day 2027-01-01
"""

from __future__ import annotations

import argparse
import json
import logging
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from feed_quality import clean_scalar  # noqa: E402
from ingestion_common import (  # noqa: E402
    LOGGER,
    create_supabase_client,
    insert_ingestion_log,
    json_safe,
    load_environment,
    retry,
    update_ingestion_log,
    utc_now,
)
from nba_injury_report import (  # noqa: E402
    EASTERN,
    OfficialPlayerRow,
    OfficialReport,
    load_reports_for_date,
    normalize_player_name,
    parse_pdf,
    select_report_for_game,
)
from supabase import Client  # noqa: E402

SOURCE = "nba_official"
DATASET = "injury_snapshots"
JOB = "injury_snapshots_nba_official"
UPSERT_BATCH_SIZE = 100

# Estados oficiales -> `status` en Supabase. Se conserva el texto oficial; el
# feed/MCP lo normaliza igual que ESPN (Available/Out/Questionable/...).
REPORTABLE_STATUSES = {"Available", "Out", "Questionable", "Probable", "Doubtful"}


def fetch_active_players(client: Client) -> list[dict[str, Any]]:
    """Jugadores activos con su equipo (id, nombre y abreviatura del equipo)."""
    rows: list[dict[str, Any]] = []
    start = 0
    while True:
        end = start + 999

        def request() -> Any:
            return (
                client.table("players")
                .select("id,full_name,team_id,is_active")
                .eq("is_active", True)
                .order("full_name")
                .range(start, end)
                .execute()
            )

        page = retry(request, f"consulta jugadores activos {start}-{end}").data or []
        rows.extend(page)
        if len(page) < 1000:
            break
        start += 1000
    return rows


def fetch_teams(client: Client) -> dict[str, dict[str, Any]]:
    """Equipos indexados por id: {name, abbreviation, external_id}."""
    teams: dict[str, dict[str, Any]] = {}
    start = 0
    while True:
        end = start + 999

        def request() -> Any:
            return (
                client.table("teams")
                .select("id,external_id,name,abbreviation")
                .order("external_id")
                .range(start, end)
                .execute()
            )

        page = retry(request, f"consulta equipos {start}-{end}").data or []
        for row in page:
            teams[str(row["id"])] = {
                "name": row.get("name"),
                "abbreviation": row.get("abbreviation"),
                "external_id": row.get("external_id"),
            }
        if len(page) < 1000:
            break
        start += 1000
    return teams


# ---------------------------------------------------------------------------
# Construcción de filas (pura, testeable)
# ---------------------------------------------------------------------------


def _team_matches(report_team: str | None, player_team: dict[str, Any] | None) -> bool:
    if not report_team or not player_team:
        return False
    report = str(report_team).strip().lower()
    name = str(player_team.get("name") or "").strip().lower()
    abbreviation = str(player_team.get("abbreviation") or "").strip().lower()
    return report in {name, abbreviation} if (name or abbreviation) else False


def _game_for_player(
    games: list[dict[str, Any]],
    *,
    game_date: str | None,
    matchup: str | None,
    team_abbreviation: str | None,
) -> dict[str, Any] | None:
    """Partido del jugador que casa con la fila oficial (fecha + equipos)."""
    if not matchup or "@" not in matchup:
        return None
    away_abbr, home_abbr = (part.strip().upper() for part in matchup.split("@", 1))
    for game in games:
        away = str((game.get("away") or {}).get("abbreviation") or "").upper()
        home = str((game.get("home") or {}).get("abbreviation") or "").upper()
        if {away, home} != {away_abbr, home_abbr}:
            continue
        if game_date and str(game.get("date") or "")[:10] and str(game.get("date"))[:10] != str(game_date)[:10]:
            continue
        if team_abbreviation and team_abbreviation.upper() not in {away, home}:
            continue
        return game
    return None


def build_rows(
    report: OfficialReport,
    players: list[dict[str, Any]],
    *,
    teams: dict[str, dict[str, Any]] | None = None,
    games: list[dict[str, Any]] | None = None,
    now_utc: str | None = None,
    game_day: str | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Convierte un ``OfficialReport`` en filas para `injury_snapshots`.

    - Solo se escriben jugadores que el reporte lista con un estado official
      reconocido. Liga cada fila con su equipo activo/partido por nombre/abbr.
    - Si el mismo jugador aparece en el reporte para otro partido, solo se usa
      la fila del partido/equipo que corresponde al jugador.
    - `Not Yet Submitted` / jugadores no listados no generan filas.
    """
    teams = teams or {}
    games = games or []
    snapshot_at = report.report_published_at or (now_utc or utc_now())
    if snapshot_at.endswith("Z"):
        snapshot_at = snapshot_at[:-1] + "+00:00"
    parsed_snapshot = datetime.fromisoformat(snapshot_at)
    if parsed_snapshot.tzinfo is None:
        parsed_snapshot = parsed_snapshot.replace(tzinfo=timezone.utc)
    snapshot_at = parsed_snapshot.astimezone(timezone.utc).isoformat()
    now_utc = now_utc or snapshot_at
    if game_day is None:
        game_day = report.report_date or parsed_snapshot.astimezone(EASTERN).date().isoformat()

    players_by_name: dict[str, list[dict[str, Any]]] = {}
    for player in players:
        key = normalize_player_name(str(player.get("full_name") or ""))
        if key:
            players_by_name.setdefault(key, []).append(player)

    def _candidates(row: OfficialPlayerRow) -> tuple[list[dict[str, Any]], bool]:
        key = normalize_player_name(row.player_name)
        direct = players_by_name.get(key) or []
        if direct:
            return direct, False
        # Fallback conservador: algunos catálogos tienen first/last invertidos
        # frente al reporte oficial (p. ej. "Yang Hansen" vs "Yang, Hansen").
        # Solo si el nombre tiene dos partes únicas: se prueba la clave con las
        # partes invertidas, y si hay varios candidatos se desempata por equipo.
        parts = key.split()
        if len(parts) == 2 and parts[0] != parts[1]:
            reverse_key = f"{parts[1]} {parts[0]}"
            reversed_candidates = players_by_name.get(reverse_key) or []
            if reversed_candidates:
                if len(reversed_candidates) == 1:
                    return reversed_candidates, True
                team_matches = [
                    candidate
                    for candidate in reversed_candidates
                    if _team_matches(
                        row.team,
                        teams.get(str(candidate.get("team_id"))) if candidate.get("team_id") else None,
                    )
                ]
                if len(team_matches) == 1:
                    return team_matches, True
        return [], False

    rows: list[dict[str, Any]] = []
    stats: dict[str, Any] = {
        "report": {
            "report_date": report.report_date,
            "report_time_et": report.report_time_et,
            "report_published_at": report.report_published_at,
            "source_url": report.source_url,
        },
        "rows": 0,
        "sin_matching": [],
        "sin_equipo": [],
        "sin_partido": [],
        "sin_jugador_reconocible": 0,
        "duplicados_descartados": 0,
        "por_estado": {},
        "not_yet_submitted": list(report.not_yet_submitted),
        "matchups": list(report.matchups),
    }
    matched: set[str] = set()
    seen_keys: set[tuple[str, str]] = set()
    for row in report.rows:
        if row.status not in REPORTABLE_STATUSES:
            stats["sin_jugador_reconocible"] += 1
            continue
        candidates, reversed_match = _candidates(row)
        if not candidates:
            stats["sin_matching"].append(row.player_name)
            continue
        if reversed_match:
            stats["coincidencia_nombre_invertido"] = stats.get("coincidencia_nombre_invertido", 0) + 1
            stats.setdefault("nombres_invertidos", []).append(row.player_name)
        # Elegir el jugador del equipo del reporte (si hay homónimos).
        selected = None
        for candidate in candidates:
            team = teams.get(str(candidate.get("team_id"))) if candidate.get("team_id") else None
            if _team_matches(row.team, team):
                selected = candidate
                break
        if selected is None and len(candidates) == 1:
            selected = candidates[0]
        if selected is None:
            stats["sin_equipo"].append(row.player_name)
            continue
        player_id = str(selected["id"])
        team_id = str(selected.get("team_id")) if selected.get("team_id") else None
        team = teams.get(team_id or "") or {}
        game = _game_for_player(
            games,
            game_date=row.game_date,
            matchup=row.matchup,
            team_abbreviation=team.get("abbreviation"),
        )
        if games and game is None:
            stats["sin_partido"].append(row.player_name)
            continue
        # Mismo jugador + mismo snapshot (el mismo reporte puede repetirlo en
        # dos páginas): no se duplica.
        key = (player_id, snapshot_at)
        if key in seen_keys:
            stats["duplicados_descartados"] += 1
            continue
        seen_keys.add(key)
        matched.add(player_id)
        status = clean_scalar(row.status) or "Unknown"
        reason = clean_scalar(row.reason)
        payload = {
            "report": {
                "report_date": report.report_date,
                "report_time_et": report.report_time_et,
                "report_published_at": report.report_published_at,
                "source_url": report.source_url,
                "slot": getattr(report, "report_slot", None),
            },
            "row": {
                "player_name": row.player_name,
                "team": row.team,
                "status": status,
                "reason": reason,
                "game_date": row.game_date,
                "game_time_et": row.game_time_et,
                "matchup": row.matchup,
                "away_abbr": row.away_abbr,
                "home_abbr": row.home_abbr,
                "page": row.page,
            },
            "derived": {
                "reported": True,
                "designation": status,
                "game_id": (game or {}).get("game_id"),
                "note_published_at": snapshot_at,
                "team_name": team.get("name") or row.team,
                "game_day": game_day,
            },
        }
        rows.append(
            {
                "player_id": player_id,
                "team_id": team_id,
                "snapshot_at": snapshot_at,
                "status": status,
                "designation": status,
                "reason": reason,
                "source": SOURCE,
                "source_url": report.source_url,
                "raw_payload": json_safe(payload),
            }
        )
        stats["por_estado"][status] = stats["por_estado"].get(status, 0) + 1
    stats["rows"] = len(rows)
    return rows, stats


def upsert_rows(client: Client, rows: list[dict[str, Any]]) -> tuple[int, int]:
    upserted = 0
    failed = 0
    for start in range(0, len(rows), UPSERT_BATCH_SIZE):
        batch = rows[start : start + UPSERT_BATCH_SIZE]

        def request() -> Any:
            return (
                client.table("injury_snapshots")
                .upsert(batch, on_conflict="player_id,snapshot_at,source")
                .execute()
            )

        try:
            retry(request, f"upsert lesiones oficiales {start}-{start + len(batch)}")
            upserted += len(batch)
        except Exception:  # noqa: BLE001
            failed += len(batch)
            LOGGER.exception("No se pudo guardar el lote oficial de lesiones")
    return upserted, failed


def resolve_reports(
    game_day: str,
    games: list[dict[str, Any]],
    *,
    now_utc: str,
) -> list[OfficialReport]:
    """Reportes oficiales del día que aplican a los partidos (pre-inicio).

    Se carga el reporte más reciente de la fecha que sea anterior al inicio de
    cada partido; variantes: se cargan todos los reportes del día y se elige
    por partido en `build_rows`/cruce. Aquí se devuelve la lista completa (más
    reciente primero) para que el `snapshot_at` y los partidos se validen.
    """
    from datetime import date as _date

    leading_day = game_day
    reports = load_reports_for_date(leading_day)
    reports.sort(key=lambda item: str(item.report_published_at or ""), reverse=True)
    return reports


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description="Ingesta NBA Official Injury Report hacia Supabase")
    parser.add_argument("--dry-run", action="store_true", help="Descarga y valida sin escribir")
    parser.add_argument("--game-day", default=None, help="Fecha ET de la jornada (YYYY-MM-DD)")
    parser.add_argument("--max-reports", type=int, default=0, help="Límite de reportes a procesar (0 = todos)")
    args = parser.parse_args(argv)
    load_environment()

    client = create_supabase_client(not args.dry_run)
    now_utc = utc_now()
    if args.game_day:
        game_day = args.game_day
    else:
        game_day = datetime.now(EASTERN).date().isoformat()

    run_id = str(uuid.uuid4())
    started_at = now_utc
    if not args.dry_run:
        insert_ingestion_log(client, run_id, started_at, SOURCE, DATASET, JOB)

    try:
        reports = resolve_reports(game_day, [], now_utc=now_utc)
        if args.max_reports > 0:
            reports = reports[: args.max_reports]
        if not reports:
            LOGGER.warning("Sin reportes oficiales publicados para %s", game_day)
            if not args.dry_run:
                update_ingestion_log(
                    client, run_id, "success", utc_now(), 0, 0, 0, None,
                    {"game_day": game_day, "reports": 0},
                )
            return 0

        players = fetch_active_players(client)
        teams = fetch_teams(client)
        total_rows = 0
        total_upserted = 0
        total_failed = 0
        per_report: list[dict[str, Any]] = []
        # Se ingiere cada reporte del día (su snapshot_at = hora real de
        # publicación); el cruce conservador (pre-inicio por partido) lo hace
        # el feed. Así el historial conserva todas las versiones del día.
        for report in reports:
            rows, stats = build_rows(
                report,
                players,
                teams=teams,
                games=[],
                now_utc=now_utc,
                game_day=game_day,
            )
            LOGGER.info(
                "Reporte %s (%s): filas=%s sin_matching=%s sin_equipo=%s estados=%s",
                report.report_time_et,
                report.report_published_at,
                stats["rows"],
                len(stats["sin_matching"]),
                len(stats["sin_equipo"]),
                stats["por_estado"],
            )
            per_report.append(
                {
                    "report_time_et": report.report_time_et,
                    "report_published_at": report.report_published_at,
                    "source_url": report.source_url,
                    "rows": stats["rows"],
                    "por_estado": stats["por_estado"],
                    "sin_matching": stats["sin_matching"][:20],
                    "sin_equipo": stats["sin_equipo"][:20],
                }
            )
            total_rows += len(rows)
            if args.dry_run:
                continue
            upserted, failed = upsert_rows(client, rows)
            total_upserted += upserted
            total_failed += failed

        if args.dry_run:
            LOGGER.info(
                "Dry-run oficial: reportes=%s filas=%s",
                len(reports),
                total_rows,
            )
            return 0

        status = "success" if total_failed == 0 else "partial"
        update_ingestion_log(
            client,
            run_id,
            status,
            utc_now(),
            total_rows,
            total_upserted,
            total_failed,
            None if total_failed == 0 else "Algunos registros no se pudieron guardar",
            {
                "game_day": game_day,
                "reports": len(reports),
                "por_estado": {
                    status_name: sum(
                        item["por_estado"].get(status_name, 0) for item in per_report
                    )
                    for status_name in REPORTABLE_STATUSES
                },
                "per_report": per_report,
            },
        )
        return 0 if total_failed == 0 else 1
    except Exception as error:  # noqa: BLE001
        LOGGER.exception("Ingesta oficial de lesiones falló")
        if not args.dry_run:
            update_ingestion_log(
                client, run_id, "failed", utc_now(), 0, 0, 1, str(error), {"phase": "failed"}
            )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
