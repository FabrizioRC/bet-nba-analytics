#!/usr/bin/env python3

from __future__ import annotations

import argparse
import logging
import re
import threading
import time
import unicodedata
import uuid
from collections import defaultdict
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import requests
from ingestion_common import (
    LOGGER,
    PAGE_SIZE,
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

# Fuente de respaldo alternativa: ESPN Boxscore (summary público de cada
# partido). stats.nba.com/BoxScoreTraditionalV3 se cuelga en GitHub Actions y
# ESPN responde sin claves con MIN, PTS, REB, AST, STL, BLK, TOV, OREB, DREB,
# FG/3PT/FT, PF, +/-, titularidad (`starter`) y DNP.
ESPN_SUMMARY_URL = (
    "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary"
)
ESPN_SCOREBOARD_URL = (
    "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard"
)
ESPN_TEAM_ABBREVIATIONS = {
    "GS": "GSW",
    "NY": "NYK",
    "SA": "SAS",
    "NO": "NOP",
    "UTAH": "UTA",
    "PHO": "PHX",
    "WSH": "WAS",
    "BKL": "BKN",
    "NOR": "NOP",
}
ESPN_CONNECT_TIMEOUT = 15.0
ESPN_READ_TIMEOUT = 25.0
ESPN_MAX_ATTEMPTS = 3
ESPN_MAX_RESPONSE_BYTES = 25_000_000
# El summary de ESPN es ~450 KB por partido finalizado. Se procesan en
# paralelo con un número moderado de hilos para no saturar la API.
ESPN_MAX_WORKERS = 6
# Códigos de partido de NBA: solo conductores actuales (regular/playoffs/Cup).
COUNTING_GAME_PREFIXES = ("002", "004", "006")


@dataclass(frozen=True)
class GameStatsFetchResult:
    stats: list[dict[str, Any]]
    source: str


# BoxScoreTraditionalV3: stats.nba.com puede quedarse colgado en GitHub
# Actions. Timeout de lectura corto y 1 intento para pasar rápido al respaldo
# ESPN Boxscore, que es ~10x más rápido y no requiere cookies.
STATS_CONNECT_TIMEOUT = 10.0
STATS_READ_TIMEOUT = 20.0
STATS_MAX_ATTEMPTS = 1


def source_player_stats(game_id: str) -> list[dict[str, Any]]:
    def request() -> list[dict[str, Any]]:
        endpoint = BoxScoreTraditionalV3(
            game_id=game_id,
            timeout=(STATS_CONNECT_TIMEOUT, STATS_READ_TIMEOUT),
        )
        frame = endpoint.player_stats.get_data_frame()
        return frame.to_dict("records")

    rows = retry(
        request,
        f"BoxScoreTraditionalV3 {game_id}",
        max_attempts=STATS_MAX_ATTEMPTS,
    )
    if not rows:
        raise RuntimeError(f"BoxScoreTraditionalV3 no devolvió jugadores")
    return rows


def _normalize_name(value: Any) -> str:
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.lower()
    text = re.sub(r"[^a-z0-9 ]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _espn_abbreviation(value: Any) -> str:
    text = str(value or "").strip().upper()
    return ESPN_TEAM_ABBREVIATIONS.get(text, text)


def _espn_json(url: str, params: Mapping[str, str]) -> dict[str, Any]:
    def request() -> dict[str, Any]:
        with requests.Session() as session:
            session.trust_env = True
            response = session.get(
                url,
                params=dict(params),
                timeout=(ESPN_CONNECT_TIMEOUT, ESPN_READ_TIMEOUT),
            )
            response.raise_for_status()
            content = response.content
            if len(content) > ESPN_MAX_RESPONSE_BYTES:
                raise RuntimeError(
                    f"Respuesta ESPN demasiado grande: {len(content)} bytes"
                )
            payload = response.json()
            if not isinstance(payload, dict):
                raise RuntimeError("Respuesta ESPN inválida")
            return payload

    return retry(
        request,
        f"ESPN {url}",
        max_attempts=ESPN_MAX_ATTEMPTS,
        should_retry=_is_retriable_http_error,
    )


def _is_retriable_http_error(error: Exception) -> bool:
    if isinstance(error, requests.HTTPError):
        response = error.response
        if response is None:
            return True
        return response.status_code == 429 or response.status_code >= 500
    return True


def espn_boxscore_player_stats(
    espn_event_id: str,
    players_by_external_id: Mapping[int, str],
    players_by_name: Mapping[str, list[int]],
    teams_by_external_id: Mapping[int, str],
    team_abbreviation_to_external: Mapping[str, int],
    players_team_by_external_id: Mapping[int, str | None] | None = None,
) -> list[dict[str, Any]]:
    """Convierte el boxscore de ESPN al formato interno de `player_stats`.

    Devuelve filas con las mismas columnas que `BoxScoreTraditionalV3`
    (`personId`, `teamId`, `minutes`, `points`...) para reutilizar
    `validate_player_game_stat` y conservar la misma validación.
    """
    payload = _espn_json(ESPN_SUMMARY_URL, {"event": espn_event_id})
    boxscore = payload.get("boxscore") or {}
    teams_payload = boxscore.get("players") or []
    if not teams_payload:
        raise RuntimeError(f"ESPN summary sin boxscore para {espn_event_id}")

    team_abbr_to_internal = {
        name: teams_by_external_id.get(external)
        for name, external in team_abbreviation_to_external.items()
        if teams_by_external_id.get(external)
    }

    rows: list[dict[str, Any]] = []
    for team_block in teams_payload:
        if not isinstance(team_block, Mapping):
            continue
        team = team_block.get("team") or {}
        abbreviation = _espn_abbreviation(team.get("abbreviation"))
        team_internal_id = team_abbr_to_internal.get(abbreviation)
        if not team_internal_id:
            raise RuntimeError(
                f"Equipo ESPN no reconocido en {espn_event_id}: {abbreviation}"
            )
        team_external_id = team_abbreviation_to_external[abbreviation]
        statistics = team_block.get("statistics") or []
        if not statistics:
            continue
        stat_table = statistics[0]
        labels = stat_table.get("labels") or stat_table.get("names") or []
        label_index = {str(label).upper(): index for index, label in enumerate(labels)}

        for athlete_row in stat_table.get("athletes") or []:
            if not isinstance(athlete_row, Mapping):
                continue
            athlete = athlete_row.get("athlete") or {}
            display_name = str(athlete.get("displayName") or "").strip()
            if not display_name:
                continue
            values = athlete_row.get("stats") or []

            def field(label: str, default: Any = None) -> Any:
                index = label_index.get(label)
                if index is None or index >= len(values):
                    return default
                return values[index]

            did_not_play = bool(athlete_row.get("didNotPlay"))
            minutes_text = str(field("MIN", "") or "").strip()
            if minutes_text and ":" not in minutes_text and minutes_text.replace(".", "", 1).isdigit():
                minutes_text = f"{int(float(minutes_text))}:00"

            def split_pair(label: str) -> tuple[int | None, int | None]:
                text = str(field(label, "") or "").strip()
                if "-" not in text:
                    return None, None
                made, attempted = text.split("-", 1)
                try:
                    return int(made), int(attempted)
                except ValueError:
                    return None, None

            fg_made, fg_att = split_pair("FG")
            three_made, three_att = split_pair("3PT")
            ft_made, ft_att = split_pair("FT")
            # Normalización DNP acorde a la fuente oficial (BoxScoreTraditionalV3):
            # un jugador que no juega queda con 0 en pts/reb/ast/stl/blk/tov,
            # 0 en tiros y minutos vacío (None). No se dejan en null como si la
            # estadística se desconociera.
            if did_not_play:
                points = rebounds = assists = steals = blocks = turnovers = 0
                oreb = dreb = fouls = 0
                fg_made = fg_att = three_made = three_att = ft_made = ft_att = 0
            else:
                points = parse_optional_int(field("PTS"))
                rebounds = parse_optional_int(field("REB"))
                assists = parse_optional_int(field("AST"))
                steals = parse_optional_int(field("STL"))
                blocks = parse_optional_int(field("BLK"))
                turnovers = parse_optional_int(field("TO"))
                oreb = parse_optional_int(field("OREB"))
                dreb = parse_optional_int(field("DREB"))
                fouls = parse_optional_int(field("PF"))
            plus_minus_text = str(field("+/-", "") or "").strip()
            plus_minus = None
            if plus_minus_text:
                try:
                    plus_minus = int(plus_minus_text)
                except ValueError:
                    plus_minus = None

            full_name = _normalize_name(display_name)
            candidates = players_by_name.get(full_name, [])
            person_id: int | None = None
            if len(candidates) == 1:
                person_id = candidates[0]
            elif len(candidates) > 1:
                # Homónimos (p. ej. dos "Brandon Williams"): se desempata por la
                # plantilla actual del jugador (pista), SOLO si exactamente uno
                # de los candidatos pertenece al equipo que figura en esta
                # fila del boxscore. Si no hay un único candidato, no se elige.
                team_internal_id = team_abbr_to_internal.get(abbreviation)
                if team_internal_id and players_team_by_external_id:
                    matching = [
                        candidate
                        for candidate in candidates
                        if players_team_by_external_id.get(candidate)
                        and str(players_team_by_external_id.get(candidate))
                        == str(team_internal_id)
                    ]
                    if len(matching) == 1:
                        person_id = matching[0]
            rows.append(
                {
                    "gameId": None,  # se rellena en el llamador con el gameId de Supabase
                    "teamId": team_external_id,
                    "teamAbbreviation": abbreviation,
                    "personId": person_id,
                    "displayName": display_name,
                    "comment": "DNP" if did_not_play else "",
                    "minutes": None if did_not_play else minutes_text or None,
                    "points": points,
                    "reboundsTotal": rebounds,
                    "reboundsOffensive": oreb,
                    "reboundsDefensive": dreb,
                    "assists": assists,
                    "steals": steals,
                    "blocks": blocks,
                    "turnovers": turnovers,
                    "fieldGoalsMade": fg_made,
                    "fieldGoalsAttempted": fg_att,
                    "fieldGoalsPercentage": (
                        round(fg_made / fg_att, 4) if fg_made is not None and fg_att else None
                    ),
                    "freeThrowsMade": ft_made,
                    "freeThrowsAttempted": ft_att,
                    "freeThrowsPercentage": (
                        round(ft_made / ft_att, 4) if ft_made is not None and ft_att else None
                    ),
                    "threePointersMade": three_made,
                    "threePointersAttempted": three_att,
                    "foulsPersonal": fouls,
                    "plusMinusPoints": plus_minus,
                    "starter": bool(athlete_row.get("starter")),
                    "espn_athlete_id": str(athlete.get("id") or ""),
                }
            )
    if not rows:
        raise RuntimeError(f"ESPN boxscore sin jugadores para {espn_event_id}")
    return rows


def espn_events_for_day(day_et: str) -> list[dict[str, Any]]:
    """Eventos ESPN de un día (YYYYMMDD) con su id y fecha."""
    payload = _espn_json(ESPN_SCOREBOARD_URL, {"dates": day_et, "limit": "100"})
    return [event for event in payload.get("events") or [] if isinstance(event, dict)]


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

    # Gate de integridad partido-jugador-equipo: la fuente provee los dos
    # equipos del partido (homeTeamId/awayTeamId en BoxScoreTraditionalV3).
    # Si el teamId del jugador no es local ni visitante, la fila es inválida:
    # se rechaza, nunca se reasigna al equipo actual del jugador.
    home_team_external = source_stat.get("homeTeamId")
    away_team_external = source_stat.get("awayTeamId")
    if home_team_external not in (None, "") and away_team_external not in (None, ""):
        try:
            allowed_team_externals = (
                int(home_team_external),
                int(away_team_external),
            )
        except (TypeError, ValueError):
            allowed_team_externals = ()
        if allowed_team_externals and team_external_id not in allowed_team_externals:
            return (
                None,
                f"Partido {game_external_id}: teamId {team_external_id} no es "
                f"local ({home_team_external}) ni visitante ({away_team_external}) "
                f"del jugador {player_external_id}",
            )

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
    if "starter" in source_stat:
        # Fuente ESPN: trae `starter` booleano explícito.
        starter = bool(source_stat.get("starter"))
    else:
        # nba_api: `position` defaults to "" for non-starters and holds "G", "F", "C" etc. for starters.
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
        raw_person_id = source_stat.get("personId")
        if raw_person_id in (None, ""):
            # Atleta de ESPN que no se pudo emparejar por nombre con un
            # jugador conocido: se omite (nunca se inventa un ID).
            skipped.append(
                "SKIP_MISSING_PLAYER: "
                f"Partido {game['external_id']}: atleta ESPN "
                f"{source_stat.get('displayName')!r} sin emparejar"
            )
            continue
        try:
            player_external_id = int(raw_person_id)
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


def prune_stale_game_rows(
    client: Client,
    game_id: str,
    kept_player_ids: set[str],
) -> tuple[int, list[str]]:
    """Elimina filas de un partido que ya no existen en la fuente oficial.

    Solo se llama tras reprocesar un partido con éxito y con la fuente
    primaria (BoxScoreTraditionalV3), de modo que `kept_player_ids` es el
    conjunto exacto de jugadores del boxscore oficial. Así desaparecen
    jugadores extra que arrastró una ingesta previa (p. ej. emparejamiento
    ESPN erróneo), sin tocar filas de otros partidos.
    """
    deleted = 0
    errors: list[str] = []

    def request() -> Any:
        return (
            client.table("player_game_stats")
            .select("id,player_id")
            .eq("game_id", game_id)
            .execute()
        )

    try:
        response = retry(request, f"filas existentes partido {game_id}")
    except Exception as error:  # noqa: BLE001
        return 0, [f"No se pudieron leer filas del partido {game_id}: {error}"]

    stale_ids = [
        row["id"]
        for row in (response.data or [])
        if str(row.get("player_id")) not in kept_player_ids
    ]
    for start in range(0, len(stale_ids), UPSERT_BATCH_SIZE):
        batch = stale_ids[start : start + UPSERT_BATCH_SIZE]

        def delete_request() -> Any:
            return (
                client.table("player_game_stats")
                .delete()
                .in_("id", batch)
                .execute()
            )

        try:
            retry(delete_request, f"eliminar filas obsoletas partido {game_id}")
            deleted += len(batch)
        except Exception as error:  # noqa: BLE001
            errors.append(
                f"No se pudieron eliminar filas obsoletas del partido {game_id}: {error}"
            )

    return deleted, errors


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


def _fetch_existing_stat_game_ids(
    client: Client,
    season: str | None,
) -> set[str]:
    """game_ids que ya tienen al menos una fila en `player_game_stats`.

    Se pagina sobre `player_game_stats` (una fila por jugador/partido) en
    lugar de usar `.in_()` con cientos de UUIDs, que superaría el limite de
    URL de PostgREST y el limite de 1000 filas del SDK.
    """
    have: set[str] = set()
    start = 0
    while True:
        end = start + PAGE_SIZE - 1

        def request() -> Any:
            query = client.table("player_game_stats").select("game_id")
            if season is not None:
                query = query.eq("season", season)
            return query.order("game_id").range(start, end).execute()

        response = retry(request, f"consulta game_ids con stats {start}-{end}")
        page = response.data or []
        if not page:
            break
        for row in page:
            have.add(str(row.get("game_id") or ""))
        if len(page) < PAGE_SIZE:
            break
        start += PAGE_SIZE
    return have


def fetch_games_missing_stats(
    client: Client,
    season: str | None,
    limit: int = 0,
    offset: int = 0,
) -> list[dict[str, Any]]:
    """Partidos finalizados de la temporada que aún no tienen estadísticas.

    Ingesta incremental: solo se procesan los partidos que aun no tienen filas
    en `player_game_stats`. Así una pasada no vuelve a descargar cientos de
    boxscores ya almacenados.
    """
    games = fetch_finished_games(client, season, limit=0, offset=0)
    games = [
        game
        for game in games
        if str(game.get("external_id") or "").startswith(COUNTING_GAME_PREFIXES)
    ]
    if not games:
        return []

    have_stats = _fetch_existing_stat_game_ids(client, season)
    missing = [game for game in games if str(game["id"]) not in have_stats]
    missing.sort(key=lambda game: str(game.get("external_id") or ""))
    if offset:
        missing = missing[offset:]
    if limit > 0:
        missing = missing[:limit]
    return missing


class _EspnMatchContext:
    """Índices para emparejar partidos ESPN por equipos/fecha y jugadores."""

    def __init__(self, client: Client) -> None:
        self.client = client
        self._scoreboard_cache: dict[str, list[dict[str, Any]]] = {}
        self._cache_lock = threading.Lock()
        self.teams_by_external_id = fetch_teams(client)  # teamId NBA -> UUID interno
        # Abreviatura (ATL, GSW...) -> teamId oficial NBA (external_id), y
        # UUID interno de `teams.id` -> abreviatura (para emparejar partidos).
        self.team_abbreviation_to_external: dict[str, int] = {}
        self.team_abbreviation_by_internal_id: dict[str, str] = {}
        start = 0
        while True:
            end = start + PAGE_SIZE - 1

            def request_teams() -> Any:
                return (
                    client.table("teams")
                    .select("id,external_id,abbreviation")
                    .order("external_id")
                    .range(start, end)
                    .execute()
                )

            response = retry(request_teams, f"consulta teams {start}-{end}")
            page = response.data or []
            if not page:
                break
            for row in page:
                abbreviation = str(row.get("abbreviation") or "").strip().upper()
                if not abbreviation:
                    continue
                external_id = int(row.get("external_id") or 0)
                if external_id:
                    self.team_abbreviation_to_external[abbreviation] = external_id
                self.team_abbreviation_by_internal_id[str(row["id"])] = abbreviation
            if len(page) < PAGE_SIZE:
                break
            start += PAGE_SIZE
        self.players_by_external_id = fetch_players(client)
        # Todos los jugadores (activos + históricos) para buscar por nombre,
        # aunque solo se guardarán filas de los que existan en players.
        self.players_by_name: dict[str, list[int]] = defaultdict(list)
        # external_id -> team_id interno actual (solo pista para desempatar homónimos).
        self.players_team_by_external_id: dict[int, str | None] = {}
        self.players_by_id: dict[str, int] = {}
        start = 0
        while True:
            end = start + PAGE_SIZE - 1

            def request() -> Any:
                return (
                    client.table("players")
                    .select("id,external_id,full_name,team_id")
                    .order("external_id")
                    .range(start, end)
                    .execute()
                )

            response = retry(request, f"consulta players {start}-{end}")
            page = response.data or []
            if not page:
                break
            for row in page:
                external_id = int(row["external_id"])
                self.players_by_id[str(row["id"])] = external_id
                self.players_team_by_external_id[external_id] = (
                    str(row["team_id"]) if row.get("team_id") else None
                )
                self.players_by_name[_normalize_name(row["full_name"])].append(
                    external_id
                )
            if len(page) < PAGE_SIZE:
                break
            start += PAGE_SIZE

    def _events_for_day(self, day: str) -> list[dict[str, Any]]:
        with self._cache_lock:
            cached = self._scoreboard_cache.get(day)
        if cached is not None:
            return cached
        events = espn_events_for_day(day)
        with self._cache_lock:
            self._scoreboard_cache[day] = events
        return events

    def find_espn_event_id(self, game: Mapping[str, Any]) -> str | None:
        """Busca el evento ESPN cuyo id corresponde al partido de Supabase.

        Empareja por abreviatura de equipos (visitante//local) y fecha/hora
        del partido. Si hay más de una candidata aplaza o concreta por tiempo.
        """
        away_abbr = self.team_abbreviation_by_internal_id.get(str(game.get("away_team_id") or ""))
        home_abbr = self.team_abbreviation_by_internal_id.get(str(game.get("home_team_id") or ""))
        if not away_abbr or not home_abbr:
            return None
        start_time = str(game.get("start_time_utc") or "")
        try:
            moment = datetime.fromisoformat(start_time.replace("Z", "+00:00"))
        except ValueError:
            return None
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        try:
            from zoneinfo import ZoneInfo

            day = moment.astimezone(ZoneInfo("America/New_York")).strftime("%Y%m%d")
        except Exception:  # noqa: BLE001
            day = moment.strftime("%Y%m%d")
        candidates: list[tuple[dict[str, Any], float]] = []
        for probe in (day, _shift_day(day, -1), _shift_day(day, 1)):
            try:
                events = self._events_for_day(probe)
            except Exception as error:  # noqa: BLE001
                LOGGER.warning("ESPN scoreboard %s falló: %s", probe, error)
                continue
            for event in events:
                competition = (event.get("competitions") or [None])[0]
                if not isinstance(competition, Mapping):
                    continue
                sides: dict[str, str] = {}
                for competitor in competition.get("competitors") or []:
                    if not isinstance(competitor, Mapping):
                        continue
                    side = str(competitor.get("homeAway") or "").lower()
                    team = competitor.get("team") or {}
                    sides[side] = _espn_abbreviation(team.get("abbreviation"))
                if sides.get("away") != away_abbr or sides.get("home") != home_abbr:
                    continue
                try:
                    event_time = datetime.fromisoformat(
                        str(event.get("date") or "").replace("Z", "+00:00")
                    ).astimezone(timezone.utc)
                except ValueError:
                    continue
                diff = abs((event_time - moment).total_seconds())
                candidates.append((event, diff))
        if not candidates:
            return None
        candidates.sort(key=lambda item: item[1])
        best_event, best_diff = candidates[0]
        if best_diff > 6 * 3600:
            return None
        return str(best_event.get("id") or "") or None


def _shift_day(day: str, delta: int) -> str:
    from datetime import timedelta

    moment = datetime.strptime(day, "%Y%m%d") + timedelta(days=delta)
    return moment.strftime("%Y%m%d")


def _fetch_game_details(client: Client, game: Mapping[str, Any]) -> dict[str, Any]:
    """Añade los campos necesarios para emparejar con ESPN (equipos y hora)."""
    detailed = dict(game)
    if detailed.get("away_team_id") and detailed.get("home_team_id") and detailed.get("start_time_utc"):
        return detailed

    def request() -> Any:
        return (
            client.table("games")
            .select("id,external_id,season,status,game_date,start_time_utc,away_team_id,home_team_id")
            .eq("id", game["id"])
            .limit(1)
            .execute()
        )

    response = retry(request, f"detalle partido {game.get('external_id')}")
    rows = response.data or []
    if rows:
        detailed.update(rows[0])
    return detailed


def fetch_game_stats_with_fallback(
    game: Mapping[str, Any],
    players_by_external_id: Mapping[int, str],
    teams_by_external_id: Mapping[int, str],
    espn_context: _EspnMatchContext | None = None,
    primary_available: bool = True,
) -> tuple[list[dict[str, Any]], str]:
    """Estadísticas de un partido: nba_api y, si falla, ESPN Boxscore.

    `primary_available=False` (circuit breaker) evita volver a intentar
    stats.nba.com cuando ya ha fallado repetidamente en esta ejecución: así no
    se pierden 20+ segundos por partido cuando el host está bloqueado.
    """
    game_external_id = str(game["external_id"])
    if primary_available:
        try:
            return source_player_stats(game_external_id), "stats.nba.com"
        except Exception as primary_error:  # noqa: BLE001
            LOGGER.warning(
                "BoxScoreTraditionalV3 %s falló (%s); se intenta ESPN",
                game_external_id,
                primary_error,
            )
    if espn_context is None:
        raise RuntimeError(
            f"Partido {game_external_id}: stats.nba.com falló y no hay contexto ESPN"
        )
    detailed_game = _fetch_game_details(espn_context.client, game)
    event_id = espn_context.find_espn_event_id(detailed_game)
    if not event_id:
        raise RuntimeError(
            f"Partido {game_external_id}: no se encontró evento ESPN"
        )
    stats = espn_boxscore_player_stats(
        event_id,
        players_by_external_id,
        espn_context.players_by_name,
        teams_by_external_id,
        espn_context.team_abbreviation_to_external,
        espn_context.players_team_by_external_id,
    )
    for row in stats:
        row["gameId"] = game_external_id
    return stats, "espn"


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
        if game_id:
            games = fetch_finished_games(
                client,
                season,
                game_id,
                limit,
                offset,
            )
        else:
            games = fetch_games_missing_stats(client, season, limit, offset)
        if not games:
            LOGGER.info("No hay partidos finalizados nuevos sin estadísticas")
            update_ingestion_log(
                client,
                run_id,
                "success",
                utc_now(),
                0,
                0,
                0,
                None,
                {"season": season or "all", "games_selected": 0},
            )
            return 0

        players_by_external_id = fetch_players(client)
        teams_by_external_id = fetch_teams(client)
        espn_context = _EspnMatchContext(client)
        all_rows: list[dict[str, Any]] = []
        errors: list[str] = []
        skipped_missing_players: list[str] = []
        validation_failed = 0
        source_rows = 0
        games_failed = 0
        source_counts: dict[str, int] = defaultdict(int)
        # Se intenta la fuente primaria una primera vez; si stats.nba.com
        # falla, el resto de partidos va directo a ESPN (circuit breaker).
        # Circuito simple: se mantiene un contador comartido entre hilos.
        failures_lock = threading.Lock()
        primary_failures = {"count": 0}

        def process_game(
            game: Mapping[str, Any],
        ) -> tuple[list[dict[str, Any]], list[str], list[str], str | None, str | None]:
            """Devuelve (rows, validation_errors, skipped, source, game_error)."""
            with failures_lock:
                allow_primary = primary_failures["count"] < 2
            try:
                source_stats, stats_source = fetch_game_stats_with_fallback(
                    game,
                    players_by_external_id,
                    teams_by_external_id,
                    espn_context,
                    primary_available=allow_primary,
                )
            except Exception as error:  # noqa: BLE001
                return [], [], [], None, f"Partido {game['external_id']}: {error}"
            with failures_lock:
                if stats_source == "stats.nba.com":
                    primary_failures["count"] = 0
                elif allow_primary:
                    primary_failures["count"] += 1
            rows, validation_errors, skipped = build_player_game_stats_rows(
                game,
                source_stats,
                players_by_external_id,
                teams_by_external_id,
                started_at,
            )
            return rows, validation_errors, skipped, stats_source, None

        if len(games) > 1:
            with ThreadPoolExecutor(max_workers=ESPN_MAX_WORKERS) as pool:
                results = list(pool.map(process_game, games))
        else:
            results = [process_game(game) for game in games]

        for rows, validation_errors, skipped, stats_source, game_error in results:
            if stats_source:
                source_counts[stats_source] += 1
            source_rows += len(rows) if stats_source else 0
            all_rows.extend(rows)
            errors.extend(validation_errors)
            validation_failed += len(validation_errors)
            skipped_missing_players.extend(skipped)
            if game_error:
                games_failed += 1
                errors.append(game_error)
            if request_delay > 0:
                time.sleep(request_delay)

        upserted, upsert_errors, failed_records = upsert_player_game_stats(
            client,
            all_rows,
        )
        errors.extend(upsert_errors)

        # Si se reprocesa un partido concreto con la fuente primaria oficial,
        # se eliminan las filas que esa fuente no contiene (jugadores extra
        # arrastrados por un emparejamiento previo). Solo si ese partido se
        # procesó sin error y con stats.nba.com, nunca tras un fallo parcial.
        pruned = 0
        if game_id and len(games) == 1 and not games_failed and all_rows:
            rows_info = results[0]
            if rows_info[3] == "stats.nba.com":
                kept_player_ids = {row["player_id"] for row in all_rows}
                pruned, prune_errors = prune_stale_game_rows(
                    client, games[0]["id"], kept_player_ids
                )
                errors.extend(prune_errors)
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
            "sources": dict(source_counts),
            "source_rows": source_rows,
            "skipped_missing_players": len(skipped_missing_players),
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
    if game_id:
        games = fetch_finished_games(client, season, game_id, limit, offset)
    else:
        games = fetch_games_missing_stats(client, season, limit, offset)
    if not games:
        LOGGER.info("Dry-run: no hay partidos finalizados nuevos sin estadísticas")
        return 0

    players_by_external_id = fetch_players(client)
    teams_by_external_id = fetch_teams(client)
    espn_context = _EspnMatchContext(client)
    valid_rows = 0
    errors: list[str] = []
    skipped_missing_players: list[str] = []
    source_rows = 0
    source_counts: dict[str, int] = defaultdict(int)

    for game in games:
        try:
            source_stats, stats_source = fetch_game_stats_with_fallback(
                game,
                players_by_external_id,
                teams_by_external_id,
                espn_context,
            )
            source_counts[stats_source] += 1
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
        "Dry-run: partidos=%s, fuentes=%s, filas_fuente=%s, filas_validas=%s, "
        "errores=%s, omitidos_jugador_no_existente=%s",
        len(games),
        dict(source_counts),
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
    if game_id:
        games = fetch_finished_games(client, season, game_id, limit=1)
    else:
        games = fetch_games_missing_stats(client, season, limit=1)
    if not games:
        LOGGER.info("Check-only: Supabase OK, sin partidos pendientes de estadísticas")
        return 0
    players_by_external_id = fetch_players(client)
    teams_by_external_id = fetch_teams(client)
    espn_context = _EspnMatchContext(client)
    source_stats, stats_source = fetch_game_stats_with_fallback(
        games[0],
        players_by_external_id,
        teams_by_external_id,
        espn_context,
    )
    LOGGER.info(
        "Check-only: Supabase OK, partido=%s, fuente=%s, filas_fuente=%s",
        games[0]["external_id"],
        stats_source,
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
