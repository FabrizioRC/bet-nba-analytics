#!/usr/bin/env python3

from __future__ import annotations

import argparse
import logging
import re
import time
import unicodedata
import uuid
from collections import defaultdict
from collections.abc import Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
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
# stats.nba.com puede quedarse colgado en GitHub Actions: timeout de lectura
# corto y 1 intento para pasar rápido al respaldo ESPN.
STATS_READ_TIMEOUT = 20.0
STATS_MAX_ATTEMPTS = 1

# Fuente de respaldo alternativa: rosters públicos de ESPN. stats.nba.com
# responde Read timed out en runners de GitHub Actions, mientras que
# site.api.espn.com es accesible sin claves y publica los rosters de los 30
# equipos de la temporada en curso (nombre, equipo, posición, altura y peso).
ESPN_TEAMS_URL = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/teams"
ESPN_ROSTER_URL = (
    "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/teams/{team_id}/roster"
)
ESPN_CONNECT_TIMEOUT = 15.0
ESPN_READ_TIMEOUT = 25.0
ESPN_MAX_ATTEMPTS = 4
ESPN_MAX_RESPONSE_BYTES = 25_000_000
ESPN_MAX_WORKERS = 8
# Un roster completo de los 30 equipos debe traer ~500 jugadores: si ESPN
# devuelve una cifra muy inferior, se considera una respuesta incompleta y no
# se toca `players` (mejor fallar que marcar inactivos de forma errónea).
ESPN_MIN_ROSTER_PLAYERS = 300

# ESPN usa sus propias abreviaturas de equipo en algunos casos.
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

_NAME_SUFFIX_PATTERN = re.compile(r"\s+(jr|sr|ii|iii|iv|v)$")


@dataclass(frozen=True)
class PlayersFetchResult:
    players: list[dict[str, Any]]
    active_ids: set[int]
    source: str
    match_errors: list[str] = field(default_factory=list)


def source_players() -> tuple[list[dict[str, Any]], set[int]]:
    """Fuente primaria (stats.nba.com): SOLO jugadores activos actuales.

    `CommonAllPlayers` con `is_only_current_season=1` devuelve los jugadores
    de la temporada vigente con `ROSTERSTATUS=1` si pertenecen a un roster
    actual. Se devuelven únicamente esos: no se procesa ni se devuelve el
    catálogo histórico completo de `nba_api.stats.static`. La librería estática
    se usa solo para completar nombres/IDs de los activos.
    """
    static_by_id = {
        int(player["id"]): player for player in nba_players.get_players()
    }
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

    current_frame = retry(
        fetch_current_players,
        "CommonAllPlayers",
        max_attempts=STATS_MAX_ATTEMPTS,
    )
    current_rows = current_frame.to_dict("records")

    active_players: dict[int, dict[str, Any]] = {}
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

        static = static_by_id.get(external_id, {})
        active_players[external_id] = {
            "id": external_id,
            "full_name": full_name or static.get("full_name") or "",
            "first_name": first_name or static.get("first_name"),
            "last_name": last_name or static.get("last_name"),
            "team_id": int(row["TEAM_ID"]) or None,
        }

    if not active_ids:
        raise RuntimeError("nba_api no devolvió jugadores activos")
    return list(active_players.values()), active_ids


def fetch_existing_players(client: Client) -> list[dict[str, Any]]:
    """Lee las filas actuales de `players` en Supabase (paginado).

    Se usa para no perder jugadores históricos que no estén en el catálogo
    estático y para desempatar homónimos por su estado activo actual.
    """
    from ingestion_common import PAGE_SIZE

    players: list[dict[str, Any]] = []
    start = 0
    while True:
        end = start + PAGE_SIZE - 1

        def request() -> Any:
            return (
                client.table("players")
                .select("external_id,full_name,first_name,last_name,is_active")
                .order("external_id")
                .range(start, end)
                .execute()
            )

        response = retry(request, f"consulta players {start}-{end}")
        page = response.data or []
        if not page:
            break
        players.extend(page)
        if len(page) < PAGE_SIZE:
            break
        start += PAGE_SIZE
    return players


def players_source(
    existing_players: list[dict[str, Any]] | None = None,
) -> PlayersFetchResult:
    """Obtiene los jugadores activos desde la fuente más fiable.

    Orden: rosters de ESPN (los 30 equipos actuales, nunca stats.nba.com, que
    en GitHub Actions se cuelga y además excluye jugadores two-way/rookies) y,
    si ESPN falla, `nba_api` CommonAllPlayers. Solo se devuelven jugadores
    activos actuales: nunca el catálogo histórico.
    """
    try:
        all_players, active_ids, source, match_errors = _fetch_espn_players(
            existing_players
        )
        return PlayersFetchResult(
            players=all_players,
            active_ids=active_ids,
            source=source,
            match_errors=match_errors,
        )
    except Exception as espn_error:  # noqa: BLE001
        LOGGER.warning(
            "Fuente ESPN de jugadores agotada (%s); se intenta stats.nba.com",
            espn_error,
        )
    all_players, active_ids = source_players()
    return PlayersFetchResult(
        players=all_players,
        active_ids=active_ids,
        source="stats.nba.com",
    )


def _normalize_player_name(value: Any) -> str:
    """Normaliza un nombre para comparar entre ESPN y nba_api/Supabase.

    Quita acentos/marcas diacríticas, baja a minúsculas, elimina puntuación y
    colapsa espacios. No elimina sufijos (Jr., II...), que distinguen
    jugadores homónimos (p. ej. Gary Payton vs Gary Payton II).
    """
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.lower()
    text = re.sub(r"[^a-z0-9 ]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _normalize_player_name_without_suffix(value: Any) -> str:
    return _NAME_SUFFIX_PATTERN.sub("", _normalize_player_name(value))


def _espn_team_abbreviation(value: Any) -> str:
    text = str(value or "").strip().upper()
    return ESPN_TEAM_ABBREVIATIONS.get(text, text)


def _fetch_json(url: str, *, params: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Descarga un JSON de ESPN con timeout, tamaño máximo y reintentos."""

    def request() -> dict[str, Any]:
        with requests.Session() as session:
            session.trust_env = True
            response = session.get(
                url,
                params=dict(params or {}),
                timeout=(ESPN_CONNECT_TIMEOUT, ESPN_READ_TIMEOUT),
            )
            response.raise_for_status()
            content = response.content
            if len(content) > ESPN_MAX_RESPONSE_BYTES:
                raise RuntimeError(
                    f"Respuesta ESPN demasiado grande en {url}: "
                    f"{len(content)} bytes"
                )
            try:
                payload = response.json()
            except ValueError as error:
                raise RuntimeError(
                    f"Respuesta ESPN no JSON en {url}: {error}"
                ) from error
            if not isinstance(payload, dict):
                raise RuntimeError(f"Respuesta ESPN inválida en {url}")
            return payload

    return retry(
        request,
        f"ESPN {url}",
        max_attempts=ESPN_MAX_ATTEMPTS,
        should_retry=_is_retriable_http_error,
    )


def _is_retriable_http_error(error: Exception) -> bool:
    """Reintenta timeouts, cortes, 429 y 5xx; no 4xx de cliente."""
    if isinstance(error, requests.HTTPError):
        response = error.response
        if response is None:
            return True
        return response.status_code == 429 or response.status_code >= 500
    return True


def fetch_espn_teams() -> dict[str, int]:
    """Devuelve {abreviatura NBA: id de equipo de ESPN} de los 30 equipos."""
    payload = _fetch_json(ESPN_TEAMS_URL)
    sports = payload.get("sports") or []
    if not isinstance(sports, list) or not sports:
        raise RuntimeError("ESPN no devolvió sports en teams")
    league = (sports[0].get("leagues") or [None])[0]
    teams = (league or {}).get("teams") if isinstance(league, Mapping) else None
    if not isinstance(teams, list) or not teams:
        raise RuntimeError("ESPN no devolvió teams")
    result: dict[str, int] = {}
    for item in teams:
        team = item.get("team") if isinstance(item, Mapping) else None
        if not isinstance(team, Mapping):
            continue
        abbreviation = _espn_team_abbreviation(team.get("abbreviation"))
        try:
            espn_team_id = int(team.get("id"))
        except (TypeError, ValueError):
            continue
        if abbreviation and espn_team_id > 0:
            result[abbreviation] = espn_team_id
    if len(result) < 30:
        raise RuntimeError(
            f"ESPN devolvió {len(result)} equipos NBA mapeables (esperados 30)"
        )
    return result


def fetch_espn_rosters(teams: Mapping[str, int]) -> list[dict[str, Any]]:
    """Descarga los 30 rosters de ESPN y devuelve sus atletas.

    Cada atleta se devuelve con la abreviatura del equipo (no el id ESPN) para
    poder resolver el `team_id` interno vía `teams.external_id`.
    """

    def fetch_roster(item: tuple[str, int]) -> list[dict[str, Any]]:
        abbreviation, espn_team_id = item
        url = ESPN_ROSTER_URL.format(team_id=espn_team_id)
        payload = _fetch_json(url)
        athletes = payload.get("athletes")
        if not isinstance(athletes, list):
            raise RuntimeError(f"ESPN roster sin athletes para {abbreviation}")
        result: list[dict[str, Any]] = []
        for athlete in athletes:
            if not isinstance(athlete, Mapping):
                continue
            status = athlete.get("status") or {}
            status_type = str(status.get("type") or "").strip().lower()
            result.append(
                {
                    "espn_id": str(athlete.get("id") or ""),
                    "full_name": str(athlete.get("fullName") or "").strip(),
                    "first_name": str(athlete.get("firstName") or "").strip(),
                    "last_name": str(athlete.get("lastName") or "").strip(),
                    "position": str(
                        (athlete.get("position") or {}).get("abbreviation") or ""
                    ).strip(),
                    "height_inches": athlete.get("height"),
                    "weight_lbs": athlete.get("weight"),
                    "team_abbreviation": abbreviation,
                    "active": status_type == "active",
                }
            )
        return result

    athletes: list[dict[str, Any]] = []
    failed: list[tuple[str, str]] = []

    def safe_fetch(
        item: tuple[str, int],
    ) -> tuple[tuple[str, int], list[dict[str, Any]] | None, Exception | None]:
        try:
            return item, fetch_roster(item), None
        except Exception as error:  # noqa: BLE001
            return item, None, error

    with ThreadPoolExecutor(max_workers=ESPN_MAX_WORKERS) as pool:
        for item, roster, error in pool.map(safe_fetch, teams.items()):
            if error is not None or roster is None:
                failed.append((item[0], str(error)))
                LOGGER.warning(
                    "Roster ESPN falló para %s: %s",
                    item[0],
                    error,
                )
                continue
            athletes.extend(roster)

    if failed:
        # Un roster ausente dejaría jugadores reales sin equipo: se reintenta
        # de forma secuencial antes de rendirse.
        for abbreviation, _ in failed:
            espn_team_id = teams.get(abbreviation)
            if espn_team_id is None:
                continue
            try:
                athletes.extend(fetch_roster((abbreviation, espn_team_id)))
            except Exception as error:  # noqa: BLE001
                raise RuntimeError(
                    f"ESPN no pudo descargar el roster de {abbreviation}: {error}"
                ) from error

    if len(athletes) < ESPN_MIN_ROSTER_PLAYERS:
        raise RuntimeError(
            f"ESPN devolvió solo {len(athletes)} jugadores en rosters "
            f"(mínimo esperado {ESPN_MIN_ROSTER_PLAYERS})"
        )
    return athletes


def _build_name_index(
    catalog: Iterable[Mapping[str, Any]],
) -> tuple[dict[str, list[int]], dict[str, list[int]]]:
    """Índices nombre normalizado -> external_ids para emparejar sin adivinar."""
    by_exact: dict[str, list[int]] = defaultdict(list)
    by_no_suffix: dict[str, list[int]] = defaultdict(list)
    for item in catalog:
        try:
            external_id = int(item.get("external_id") or item.get("id") or 0)
        except (TypeError, ValueError):
            continue
        if external_id <= 0:
            continue
        full_name = item.get("full_name")
        if not full_name:
            continue
        by_exact[_normalize_player_name(full_name)].append(external_id)
        by_no_suffix[_normalize_player_name_without_suffix(full_name)].append(
            external_id
        )
    return dict(by_exact), dict(by_no_suffix)


def match_espn_athlete(
    athlete: Mapping[str, Any],
    by_exact: Mapping[str, list[int]],
    by_no_suffix: Mapping[str, list[int]],
    known_active_ids: set[int] | None = None,
) -> tuple[int | None, str | None]:
    """Devuelve el external_id NBA de un atleta ESPN o (None, motivo).

    Reglas conservadoras para no asignar IDs incorrectos:
    1. coincidencia exacta única de nombre normalizado (con sufijo Jr./II);
    2. si no, coincidencia única sin sufijo;
    3. si varias filas comparten nombre/sin-sufijo, solo se acepta si entre
       los candidatos hay exactamente un jugador actualmente activo (los
       homónimos históricos quedan inactivos y no generan ambigüedad).
    Si ninguna regla produce un único candidato, se omite el atleta y se
    registra el motivo; nunca se inventa un ID.
    """
    full_name = str(athlete.get("full_name") or "").strip()
    if not full_name:
        return None, "atleta ESPN sin nombre"

    active_ids = known_active_ids or set()

    def disambiguate(candidates: list[int], rule: str) -> tuple[int | None, str | None]:
        if not candidates:
            return None, None
        if len(candidates) == 1:
            return candidates[0], rule
        active_candidates = [cid for cid in candidates if cid in active_ids]
        if len(active_candidates) == 1:
            return active_candidates[0], f"{rule}+unico_activo"
        return None, (
            f"nombre ambiguo en {rule}: {sorted(set(candidates))}"
        )

    result, rule = disambiguate(
        list(by_exact.get(_normalize_player_name(full_name), [])),
        "exacto",
    )
    if result is not None:
        return result, rule

    result, rule = disambiguate(
        list(by_no_suffix.get(_normalize_player_name_without_suffix(full_name), [])),
        "sin_sufijo",
    )
    if result is not None:
        return result, rule

    if rule is not None:
        return None, rule
    return None, f"nombre no encontrado: {full_name!r}"


def build_espn_source_players(
    athletes: list[Mapping[str, Any]],
    static_players: list[Mapping[str, Any]],
    existing_players: list[Mapping[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], set[int], list[str]]:
    """Devuelve solo los jugadores activos actuales (rosters ESPN).

    El objetivo del proyecto es una fuente de datos ACTUAL para Claude: no se
    procesan ni se devuelven jugadores históricos/retirados. Solo se devuelven
    los atletas activos de los 30 rosters actuales.

    - `static_players` (catálogo nba_api) y `existing_players` (filas de
      Supabase) se usan únicamente como índice de búsqueda por nombre para
      conservar el `external_id` NBA oficial y los nombres completos.
    - Ningún jugador histórico se incluye en la salida.

    Devuelve (jugadores_activos, active_ids, errores_de_emparejamiento).
    """
    source_by_id: dict[int, dict[str, Any]] = {}
    for player in static_players:
        external_id = int(player["id"])
        source_by_id[external_id] = {
            "id": external_id,
            "full_name": str(player.get("full_name") or "").strip(),
            "first_name": player.get("first_name"),
            "last_name": player.get("last_name"),
        }

    known_active_ids: set[int] = set()
    existing_names: dict[int, dict[str, Any]] = {}
    if existing_players:
        for player in existing_players:
            external_id = int(player["external_id"])
            if player.get("is_active"):
                known_active_ids.add(external_id)
            existing_names[external_id] = player
            base = source_by_id.get(external_id, {})
            source_by_id[external_id] = {
                **base,
                "id": external_id,
                "full_name": str(player.get("full_name") or "").strip()
                or base.get("full_name"),
                "first_name": player.get("first_name") or base.get("first_name"),
                "last_name": player.get("last_name") or base.get("last_name"),
            }

    search_catalog = [
        {
            "external_id": external_id,
            "full_name": entry["full_name"],
        }
        for external_id, entry in source_by_id.items()
    ]
    by_exact, by_no_suffix = _build_name_index(search_catalog)

    active_output: dict[int, dict[str, Any]] = {}
    errors: list[str] = []
    for athlete in athletes:
        if not athlete.get("active", True):
            continue
        team_abbreviation = str(athlete.get("team_abbreviation") or "").strip()
        full_name = str(athlete.get("full_name") or "").strip()
        if not full_name:
            errors.append("Atleta ESPN sin nombre")
            continue
        external_id, rule = match_espn_athlete(
            athlete,
            by_exact,
            by_no_suffix,
            known_active_ids,
        )
        if external_id is None:
            errors.append(
                f"Atleta ESPN {full_name!r} ({team_abbreviation}): {rule}"
            )
            continue
        if external_id in active_output:
            errors.append(
                f"external_id duplicado en rosters ESPN: {external_id} "
                f"({full_name!r})"
            )
            continue
        existing = source_by_id.get(external_id, {})
        # Se conserva el nombre oficial ya conocido (catálogo nba_api o
        # Supabase) y el de ESPN solo rellena si faltaba: ESPN suele omitir
        # diacríticos (Pacome en vez de Pacôme). El equipo sí es el actual del
        # roster ESPN.
        active_output[external_id] = {
            "id": external_id,
            "full_name": existing.get("full_name") or full_name,
            "first_name": existing.get("first_name")
            or athlete.get("first_name")
            or full_name,
            "last_name": existing.get("last_name") or athlete.get("last_name"),
            "team_abbreviation": team_abbreviation,
            "position": str(athlete.get("position") or "").strip() or None,
            "_matched_by": rule,
        }
        LOGGER.debug(
            "Atleta ESPN %s emparejado con external_id %s (%s)",
            full_name,
            external_id,
            rule,
        )

    active_ids = set(active_output)
    if not active_ids:
        raise RuntimeError("ESPN no devolvió jugadores activos")

    # Salvaguarda contra degradación masiva: si ESPN reconoce menos de la
    # mitad de los activos previos, es más probable una respuesta incompleta
    # de ESPN que un traspaso masivo de jugadores. Mejor fallar que marcar
    # cientos de jugadores como inactivos por error.
    if known_active_ids:
        still_active = len(known_active_ids & active_ids)
        if still_active < max(1, len(known_active_ids) // 2):
            raise RuntimeError(
                "ESPN parece incompleto: solo reconoce "
                f"{still_active} de {len(known_active_ids)} activos previos"
            )

    return list(active_output.values()), active_ids, errors


def _fetch_espn_players(
    existing_players: list[Mapping[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], set[int], str, list[str]]:
    started = time.monotonic()
    teams = fetch_espn_teams()
    athletes = fetch_espn_rosters(teams)
    all_players, active_ids, errors = build_espn_source_players(
        athletes,
        nba_players.get_players(),
        existing_players,
    )
    LOGGER.info(
        "Jugadores obtenidos de ESPN: activos=%s, catalogo=%s, "
        "errores_emparejamiento=%s, tiempo=%.2fs",
        len(active_ids),
        len(all_players),
        len(errors),
        time.monotonic() - started,
    )
    return all_players, active_ids, "espn", errors


def validate_player(
    source_player: dict[str, Any],
    active_ids: set[int],
    teams_by_external_id: dict[int, str],
    ingested_at: str,
    teams_by_abbreviation: Mapping[str, str] | None = None,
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
    elif teams_by_abbreviation is not None:
        abbreviation = str(
            source_player.get("team_abbreviation") or ""
        ).strip().upper()
        if abbreviation:
            team_id = teams_by_abbreviation.get(abbreviation)
            if team_id is None and is_active:
                return (
                    None,
                    f"Jugador activo {external_id} con equipo ESPN "
                    f"no reconocido ({abbreviation})",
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
    # Posición real desde ESPN (G/F/C); solo se incluye si la fuente la trae,
    # para no pisar un valor existente con vacío.
    position = str(source_player.get("position") or "").strip() or None
    if position:
        payload["position"] = position
    return payload, None


def build_player_rows(
    all_players: list[dict[str, Any]],
    active_ids: set[int],
    teams_by_external_id: dict[int, str],
    ingested_at: str,
    teams_by_abbreviation: Mapping[str, str] | None = None,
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
            teams_by_abbreviation=teams_by_abbreviation,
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


def deactivate_stale_active_players(
    client: Client,
    existing_players: list[dict[str, Any]],
    active_ids: set[int],
    ingested_at: str,
) -> tuple[int, list[str]]:
    """Marca `is_active=false` a los activos que ya no están en los rosters.

    La ingesta procesa solo a los ~530 jugadores activos actuales. Si un
    jugador estaba activo en Supabase y ya no aparece en ningún roster ESPN
    (traspasado fuera, cortado, retirado), se desactiva y se le quita el
    equipo. No se borra ninguna fila: los históricos permanecen inactivos.
    """
    stale_ids = [
        int(player["external_id"])
        for player in existing_players
        if player.get("is_active")
        and int(player["external_id"]) not in active_ids
    ]
    if not stale_ids:
        return 0, []
    updated = 0
    errors: list[str] = []
    for start in range(0, len(stale_ids), UPSERT_BATCH_SIZE):
        batch_ids = stale_ids[start : start + UPSERT_BATCH_SIZE]

        def request() -> Any:
            return (
                client.table("players")
                .update(
                    {
                        "is_active": False,
                        "team_id": None,
                        "source_updated_at": ingested_at,
                        "updated_at": ingested_at,
                    }
                )
                .in_("external_id", batch_ids)
                .execute()
            )

        try:
            retry(request, f"desactivar jugadores {start}-{start + len(batch_ids)}")
            updated += len(batch_ids)
        except Exception as error:
            errors.append(
                f"Desactivar lote {start}-{start + len(batch_ids)}: {error}"
            )
    return updated, errors


def _fetch_team_abbreviations(client: Client) -> dict[str, str]:
    """Mapa abreviatura (ATL, GSW...) -> UUID interno de `teams`."""
    from ingestion_common import PAGE_SIZE

    teams: dict[str, str] = {}
    start = 0
    while True:
        end = start + PAGE_SIZE - 1

        def request() -> Any:
            return (
                client.table("teams")
                .select("id,abbreviation")
                .order("abbreviation")
                .range(start, end)
                .execute()
            )

        response = retry(request, f"consulta teams {start}-{end}")
        page = response.data or []
        if not page:
            break
        for row in page:
            abbreviation = str(row.get("abbreviation") or "").strip().upper()
            if abbreviation:
                teams[abbreviation] = str(row["id"])
        if len(page) < PAGE_SIZE:
            break
        start += PAGE_SIZE
    return teams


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
        teams_by_external_id = fetch_teams(client)
        teams_by_abbreviation = _fetch_team_abbreviations(client)
        existing_players = fetch_existing_players(client)
        fetched = players_source(existing_players)
        all_players = fetched.players
        active_ids = fetched.active_ids
        rows, validation_errors, _, _ = build_player_rows(
            all_players,
            active_ids,
            teams_by_external_id,
            started_at,
            teams_by_abbreviation=teams_by_abbreviation,
        )
        upserted, upsert_errors, failed_records = upsert_players(
            client,
            rows,
        )
        deactivated, deactivate_errors = deactivate_stale_active_players(
            client,
            existing_players,
            active_ids,
            started_at,
        )
        errors = (
            list(fetched.match_errors)
            + validation_errors
            + upsert_errors
            + deactivate_errors
        )
        failed = (
            len(fetched.match_errors)
            + len(validation_errors)
            + failed_records
            + len(deactivate_errors)
        )
        status = "success" if not errors else "partial"
        if upserted == 0 and errors:
            status = "failed"

        error_message = "; ".join(errors[:10]) if errors else None
        metadata = {
            "season": current_season(),
            "source": fetched.source,
            "active_source_count": len(active_ids),
            "inactive_source_count": len(all_players) - len(active_ids),
            "deactivated_stale": deactivated,
            "teams_mapped": len(teams_by_external_id),
            "match_errors": len(fetched.match_errors),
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
            "Ingesta terminada: fuente=%s, procesados=%s, upserted=%s, "
            "errores=%s, estado=%s",
            fetched.source,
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
    teams_by_external_id = fetch_teams(client)
    teams_by_abbreviation = _fetch_team_abbreviations(client)
    existing_players = fetch_existing_players(client)
    fetched = players_source(existing_players)
    all_players = fetched.players
    active_ids = fetched.active_ids
    rows, errors, active_count, inactive_count = build_player_rows(
        all_players,
        active_ids,
        teams_by_external_id,
        utc_now(),
        teams_by_abbreviation=teams_by_abbreviation,
    )
    LOGGER.info(
        "Dry-run: fuente=%s, activos=%s, inactivos=%s, "
        "equipos=%s, filas_validas=%s, errores=%s, "
        "errores_emparejamiento=%s",
        fetched.source,
        active_count,
        inactive_count,
        len(teams_by_external_id),
        len(rows),
        len(errors),
        len(fetched.match_errors),
    )
    stale = [
        int(player["external_id"])
        for player in existing_players
        if player.get("is_active")
        and int(player["external_id"]) not in active_ids
    ]
    if stale:
        LOGGER.info("Jugadores activos a desactivar: %s", len(stale))
    for error in (fetched.match_errors + errors)[:10]:
        LOGGER.warning(error)
    return 0 if not (errors or fetched.match_errors) else 1


def run_check_only(client: Client) -> int:
    teams_by_external_id = fetch_teams(client)
    existing_players = fetch_existing_players(client)
    fetched = players_source(existing_players)
    LOGGER.info(
        "Check-only: Supabase OK, equipos=%s, origen=%s, "
        "jugadores_fuente=%s, activos=%s, existentes=%s",
        len(teams_by_external_id),
        fetched.source,
        len(fetched.players),
        len(fetched.active_ids),
        len(existing_players),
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
