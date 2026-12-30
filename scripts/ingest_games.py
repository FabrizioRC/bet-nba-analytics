#!/usr/bin/env python3

from __future__ import annotations

import argparse
import logging
import re
import time
import uuid
from collections import Counter
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

import requests
from ingestion_common import (
    LOGGER,
    PAGE_SIZE,
    create_supabase_client,
    current_season,
    fetch_teams,
    insert_ingestion_log,
    load_environment,
    retry,
    update_ingestion_log,
    utc_now,
)
from game_dates import official_game_date_et
from nba_api.stats.library.http import STATS_HEADERS, NBAStatsHTTP
from supabase import Client


SOURCE = "nba_api"
DATASET = "games"
JOB = "games"
UPSERT_BATCH_SIZE = 100
SEASON_PATTERN = re.compile(r"^\d{4}-\d{2}$")
NBA_TEAM_ID_MIN = 1610612737
NBA_TEAM_ID_MAX = 1610612766

# stats.nba.com suele tardar 1-5 s por petición pero puede quedarse colgado en
# runners de GitHub Actions: el timeout de lectura se deja en 30 s y el número
# de intentos en 5 con backoff exponencial (2, 4, 8, 16 s) antes de considerar
# la fuente primaria caída y pasar al plan B oficial del CDN de NBA.
STATS_SCHEDULE_ENDPOINT = "scheduleleaguev2"
STATS_CONNECT_TIMEOUT = 15.0
STATS_READ_TIMEOUT = 30.0
STATS_MAX_ATTEMPTS = 2
CDN_CONNECT_TIMEOUT = 15.0
CDN_READ_TIMEOUT = 30.0
CDN_MAX_ATTEMPTS = 4
CDN_MAX_RESPONSE_BYTES = 25_000_000

# El CDN de NBA (cdn.nba.com) sirve la misma estructura leagueSchedule que
# scheduleleaguev2. Solo se usa como fuente de respaldo y siempre se valida
# temporada, IDs de partido, fechas, equipos, estados y resultados.
CDN_SCHEDULE_URLS = (
    "https://cdn.nba.com/static/json/staticData/scheduleLeagueV2_1.json",
    "https://cdn.nba.com/static/json/staticData/scheduleLeagueV2.json",
)

# Cabeceras de navegador para el CDN: STATS_HEADERS incluye Host=stats.nba.com,
# que en cdn.nba.com provoca un bucle de redirecciones www.nba.com -> error.
CDN_HEADERS = {
    key: value
    for key, value in STATS_HEADERS.items()
    if key.lower() not in {"host", "origin"}
}

# Fuente de respaldo alternativa: API pública de ESPN. stats.nba.com suele
# quedarse colgado (Read timed out) y cdn.nba.com devuelve 403 en runners de
# GitHub Actions, mientras que site.api.espn.com responde con normalidad y
# publica el calendario completo, marcadores y estado en directo.
ESPN_SCOREBOARD_URL = (
    "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard"
)
ESPN_NBA_TIME_ZONE = ZoneInfo("America/New_York")
ESPN_CONNECT_TIMEOUT = 15.0
ESPN_READ_TIMEOUT = 25.0
ESPN_MAX_ATTEMPTS = 4
ESPN_MAX_RESPONSE_BYTES = 25_000_000
# El scoreboard acepta un solo día (YYYYMMDD); un rango devuelve HTTP 400.
# Se consultan los días del calendario de la temporada con algo de paralelismo
# (cada día es una petición independiente de ~100-350 KB).
ESPN_MAX_WORKERS = 8
# Días de margen alrededor de la temporada para recoger partidos desplazados
# por husos horarios (los partidos nocturnos del Este caen al día siguiente en
# UTC) o con hora modificada.
ESPN_SEASON_MARGIN_DAYS = 2
# Partidos que empiezan con retraso respecto a la hora programada (por ejemplo
# por un aplazamiento de la hora de inicio): se emparejan por equipos y una
# ventana de horas, nunca por tiempo exacto.
EXISTING_GAME_MATCH_HOURS = 4
# Modo incremental (por defecto): solo se consultan los días que pueden haber
# cambiado (partidos no terminados o de los últimos días). Los días ya
# finalizados y sin cambios no se vuelven a descargar.
RECENT_WINDOW_DAYS = 2
# Modo "live" (actualización intradiaria durante la ventana de partidos NBA):
# usa sólo el scoreboard de ESPN y consulta los días de la ventana reciente en
# hora del Este. Para que el partido más tardío del Este (tipoff ~22:30 ET, que
# cae en el día UTC siguiente) quede cubierto sin descargar días que no
# cambiaron, se añade el día anterior y el siguiente al día ET actual.
LIVE_WINDOW_DAYS_BEFORE = 1
LIVE_WINDOW_DAYS_AFTER = 1
# Si la fuente primaria (stats.nba.com) tarda más de este tiempo en la primera
# petición se pasa al respaldo ESPN sin agotar los reintentos lentos. Cada
# reintento cuesta hasta STATS_READ_TIMEOUT (30 s), así que 5 intentos son
# hasta 150 s perdidos en runners donde stats.nba.com nunca responde.
STATS_MAX_ATTEMPTS = 2
# Códigos de partido de NBA: 001=pretemporada, 002=regular, 003=All-Star,
# 004=playoffs, 006=Cup. En el proyecto solo se procesa temporada regular y
# playoffs de la temporada vigente (sin pretemporada).
COUNTING_GAME_PREFIXES = ("002", "004", "006")

# ESPN usa sus propias abreviaturas de equipo. El resto coincide con la
# abreviatura que ya guarda Supabase y con el teamId oficial de NBA.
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

# teamId oficial de NBA para cada abreviatura de equipo. Se usa cuando un
# partido no existe todavía en Supabase y hace falta un external_id estable.
NBA_TEAM_IDS = {
    "ATL": 1610612737,
    "BOS": 1610612738,
    "CLE": 1610612739,
    "NOP": 1610612740,
    "CHI": 1610612741,
    "DAL": 1610612742,
    "DEN": 1610612743,
    "GSW": 1610612744,
    "HOU": 1610612745,
    "LAC": 1610612746,
    "LAL": 1610612747,
    "MIA": 1610612748,
    "MIL": 1610612749,
    "MIN": 1610612750,
    "BKN": 1610612751,
    "NYK": 1610612752,
    "ORL": 1610612753,
    "IND": 1610612754,
    "PHI": 1610612755,
    "PHX": 1610612756,
    "POR": 1610612757,
    "SAC": 1610612758,
    "SAS": 1610612759,
    "OKC": 1610612760,
    "TOR": 1610612761,
    "UTA": 1610612762,
    "MEM": 1610612763,
    "WAS": 1610612764,
    "DET": 1610612765,
    "CHA": 1610612766,
}


@dataclass(frozen=True)
class ScheduleFetchResult:
    games: list[dict[str, Any]]
    source: str


class ScheduleSourceError(RuntimeError):
    """Error de obtención del calendario de una fuente concreta."""


def _clean_headers(headers: Mapping[str, str]) -> dict[str, str]:
    # requests rellena Host automáticamente. Enviar "Host: stats.nba.com" a
    # cdn.nba.com hace que Akamai redirija a www.nba.com y de ahí a
    # stats.nba.com/error/, en un bucle infinito de redirecciones.
    blocked = {"host", "origin", "content-length"}
    return {
        key: value
        for key, value in headers.items()
        if key.lower() not in blocked
    }


def _extract_schedule_games(
    payload: dict[str, Any],
    season: str,
    source_label: str,
) -> list[dict[str, Any]]:
    schedule = payload.get("leagueSchedule")
    if not isinstance(schedule, dict):
        raise ScheduleSourceError(
            f"{source_label} no devolvió leagueSchedule"
        )

    returned_season = str(schedule.get("seasonYear") or "")
    if returned_season != season:
        raise ScheduleSourceError(
            f"Temporada inesperada: esperada {season}, recibida "
            f"{returned_season}"
        )

    game_dates = schedule.get("gameDates")
    if not isinstance(game_dates, list):
        raise ScheduleSourceError(f"{source_label} no devolvió gameDates")

    games = [
        game
        for game_date in game_dates
        if isinstance(game_date, dict)
        for game in (game_date.get("games") or [])
        if isinstance(game, dict)
    ]
    if not games:
        raise ScheduleSourceError(
            f"{source_label} no devolvió partidos para {season}"
        )
    return games


def fetch_stats_schedule(season: str) -> ScheduleFetchResult:
    """Fuente primaria: stats.nba.com/stats/scheduleleaguev2 vía nba_api.

    Usa una sesión requests propia y limpia (sin cookies persistentes) para
    evitar que se contamine con la sesión global de nba_api o con respuestas
    anteriores. La sesión se reutiliza en todos los reintentos para aprovechar
    keep-alive y se cierra al terminar.
    """
    session = requests.Session()
    session.trust_env = True

    def request() -> dict[str, Any]:
        http = NBAStatsHTTP()
        http.set_session(session)
        response = http.send_api_request(
            STATS_SCHEDULE_ENDPOINT,
            {"LeagueID": "00", "Season": season},
            timeout=(STATS_CONNECT_TIMEOUT, STATS_READ_TIMEOUT),
            raise_exception_on_error=True,
        )
        return response.get_dict()

    started = time.monotonic()
    try:
        payload = retry(
            request,
            f"{STATS_SCHEDULE_ENDPOINT} {season}",
            max_attempts=STATS_MAX_ATTEMPTS,
            should_retry=_is_retriable_request_error,
        )
        games = _extract_schedule_games(payload, season, STATS_SCHEDULE_ENDPOINT)
        LOGGER.info(
            "Calendario obtenido de stats.nba.com: temporada=%s, partidos=%s, "
            "tiempo=%.2fs",
            season,
            len(games),
            time.monotonic() - started,
        )
        return ScheduleFetchResult(games=games, source="stats.nba.com")
    except ScheduleSourceError:
        raise
    except Exception as error:
        raise ScheduleSourceError(
            f"stats.nba.com no respondió para {season}: {error}"
        ) from error
    finally:
        session.close()


def _is_retriable_request_error(error: Exception) -> bool:
    """Reintenta timeouts, cortes de conexión, 429 y 5xx; no 4xx de cliente."""
    if isinstance(error, ScheduleSourceError):
        return False
    if isinstance(error, requests.HTTPError):
        response = error.response
        if response is None:
            return True
        return response.status_code == 429 or response.status_code >= 500
    return True


def fetch_cdn_schedule(season: str) -> ScheduleFetchResult:
    """Fuente de respaldo: JSON oficial del CDN de NBA (cdn.nba.com).

    Se usa cuando stats.nba.com no responde tras agotar los reintentos. El
    resultado se valida exactamente igual que la fuente primaria: temporada,
    gameId, equipos NBA, fechas, estados y puntuaciones.
    """
    last_error: Exception | None = None
    for url in CDN_SCHEDULE_URLS:
        def request(current_url: str = url) -> dict[str, Any]:
            with requests.Session() as session:
                session.trust_env = True
                response = session.get(
                    current_url,
                    headers=_clean_headers(CDN_HEADERS),
                    timeout=(CDN_CONNECT_TIMEOUT, CDN_READ_TIMEOUT),
                    allow_redirects=False,
                )
                response.raise_for_status()
                content = response.content
                if len(content) > CDN_MAX_RESPONSE_BYTES:
                    raise ScheduleSourceError(
                        f"Respuesta demasiado grande en {current_url}: "
                        f"{len(content)} bytes"
                    )
                try:
                    payload = response.json()
                except ValueError as error:
                    raise ScheduleSourceError(
                        f"Respuesta no JSON en {current_url}: {error}"
                    ) from error
                return payload

        try:
            payload = retry(
                request,
                f"CDN NBA {url}",
                max_attempts=CDN_MAX_ATTEMPTS,
                should_retry=_is_retriable_request_error,
            )
            games = _extract_schedule_games(payload, season, url)
            LOGGER.info(
                "Calendario obtenido del CDN oficial de NBA: temporada=%s, "
                "partidos=%s, url=%s",
                season,
                len(games),
                url,
            )
            return ScheduleFetchResult(games=games, source="cdn.nba.com")
        except Exception as error:
            last_error = error
            LOGGER.warning("CDN NBA no válido en %s: %s", url, error)
            continue

    raise ScheduleSourceError(
        f"No fue posible obtener el calendario de {season} ni desde "
        f"stats.nba.com ni desde cdn.nba.com: {last_error}"
    )


def espn_team_abbreviation(value: Any) -> str:
    """Traduce la abreviatura de ESPN a la de NBA/Supabase."""
    text = str(value or "").strip().upper()
    return ESPN_TEAM_ABBREVIATIONS.get(text, text)


def espn_event_status(event: Mapping[str, Any]) -> str:
    """Estado normalizado de un evento de ESPN.

    ESPN expone `status.type.state` (pre/in/post) y un nombre `STATUS_*`.
    Un evento con estado desconocido se rechaza en lugar de adivinar.
    """
    competition = (event.get("competitions") or [None])[0]
    status = competition.get("status") if isinstance(competition, Mapping) else None
    status_type = (status or {}).get("type") if isinstance(status, Mapping) else None
    name = str((status_type or {}).get("name") or "").strip().upper()
    state = str((status_type or {}).get("state") or "").strip().lower()
    completed = bool((status_type or {}).get("completed"))

    if "POSTPONED" in name:
        return "postponed"
    if "CANCEL" in name:
        return "cancelled"
    if state == "post" or completed or name == "STATUS_FINAL":
        return "finished"
    if state == "in" or name == "STATUS_IN_PROGRESS":
        return "in_progress"
    if state == "pre" or name == "STATUS_SCHEDULED":
        return "scheduled"
    raise ValueError(f"Estado ESPN no soportado: {name or state or 'desconocido'}")


def _espn_event_to_source_game(event: Mapping[str, Any]) -> dict[str, Any]:
    """Convierte un evento de ESPN al formato interno de partido NBA.

    El resultado tiene la misma forma que un partido de scheduleleaguev2 para
    que pase por la misma validación (`validate_game`). Así se conservan IDs,
    equipos NBA, fechas, estados y resultados con un único camino de
    validación. Los equipos se expresan con el teamId oficial de NBA, que es
    el `external_id` que ya usa Supabase.
    """
    event_id = str(event.get("id") or "").strip()
    competition = (event.get("competitions") or [None])[0]
    if not isinstance(competition, Mapping):
        raise ValueError(f"Evento ESPN {event_id or '?'} sin competitions")

    competitors = competition.get("competitors") or []
    sides: dict[str, Mapping[str, Any]] = {}
    for competitor in competitors:
        if not isinstance(competitor, Mapping):
            continue
        side = str(competitor.get("homeAway") or "").strip().lower()
        if side in {"home", "away"}:
            sides[side] = competitor
    if "home" not in sides or "away" not in sides:
        raise ValueError(
            f"Evento ESPN {event_id or '?'} sin equipos home/away"
        )

    event_datetime = parse_game_datetime(event.get("date"))
    status = espn_event_status(event)

    def _raw_score(side: str) -> Any:
        score = sides[side].get("score")
        if isinstance(score, Mapping):
            score = score.get("value")
        return score

    # Muy al inicio de un partido ESPN puede anunciar `in_progress` sin
    # marcador todavía. En ese caso se trata como programado (sin resultado)
    # para no emitir un error transitorio; en cuanto haya marcador vuelve a
    # tratarse como `in_progress`.
    if status == "in_progress" and (
        _raw_score("away") in (None, "") or _raw_score("home") in (None, "")
    ):
        status = "scheduled"

    status_code = {"scheduled": 1, "in_progress": 2, "finished": 3}.get(status)

    def team_payload(side: str) -> dict[str, Any]:
        competitor = sides[side]
        team = competitor.get("team") or {}
        abbreviation = espn_team_abbreviation(team.get("abbreviation"))
        resolved_team_id = NBA_TEAM_IDS.get(abbreviation)
        if resolved_team_id is None:
            # Abreviatura desconocida -> teamId 0: validate_game lo emite como
            # NON_NBA_TEAM y build_game_rows lo omite (p. ej. London Lions).
            resolved_team_id = 0
        return {
            "teamId": resolved_team_id,
            "abbreviation": abbreviation,
            "score": _raw_score(side),
        }

    away_team = team_payload("away")
    home_team = team_payload("home")
    source_game: dict[str, Any] = {
        "gameId": event_id,
        "gameDateTimeUTC": event_datetime.isoformat().replace("+00:00", "Z"),
        "gameStatus": status_code,
        "gameStatusText": status,
        "postponedStatus": status if status in {"postponed", "cancelled"} else "N",
        "awayTeam": away_team,
        "homeTeam": home_team,
        "source": "espn",
    }
    return source_game


def _extract_espn_events(payload: dict[str, Any], source_label: str) -> list[dict[str, Any]]:
    events = payload.get("events")
    if not isinstance(events, list):
        raise ScheduleSourceError(f"{source_label} no devolvió events")
    return [event for event in events if isinstance(event, dict)]


def _extract_espn_season_days(payload: dict[str, Any]) -> list[str]:
    """Días (YYYYMMDD en hora del Este) que ESPN publica para la temporada."""
    leagues = payload.get("leagues") or []
    if not isinstance(leagues, list) or not leagues:
        raise ScheduleSourceError("ESPN no devolvió leagues en scoreboard")
    league = leagues[0] if isinstance(leagues[0], dict) else {}
    calendar = league.get("calendar")
    if not isinstance(calendar, list) or not calendar:
        raise ScheduleSourceError("ESPN no devolvió calendar en scoreboard")
    days: set[str] = set()
    for item in calendar:
        try:
            moment = parse_game_datetime(item)
        except (TypeError, ValueError):
            continue
        days.add(moment.astimezone(ESPN_NBA_TIME_ZONE).strftime("%Y%m%d"))
    if not days:
        raise ScheduleSourceError("Calendario ESPN vacío")
    return sorted(days)


def is_counting_game(external_id: Any) -> bool:
    """True si el partido es de temporada regular, playoffs o Cup.

    Excluye pretemporada (001), All-Star (003) y partidos sin código de fase.
    Solo aplica a los `gameId` oficiales de NBA (10 digitos que empiezan por
    `001`-`006`, p. ej. `0022600001`). Los eventos de ESPN (`401909097`, o
    `ESPN-...`) no tienen codigo NBA de fase: se aceptan, y la pretemporada de
    ESPN se descarta por `NON_NBA_TEAM` cuando enfrenta a un equipo no NBA.
    """
    text = str(external_id or "")
    if text.startswith("ESPN-"):
        return True
    if re.fullmatch(r"00[1-6]\d{7}", text):
        return text.startswith(COUNTING_GAME_PREFIXES)
    return True


def _fetch_espn_payload(day: str) -> dict[str, Any]:
    """Descarga el scoreboard de un día (YYYYMMDD) con reintentos.

    Usa su propia sesión y la cierra al terminar: las peticiones de días
    distintos se lanzan en paralelo y una sesión de requests no es segura
    para uso concurrente.
    """

    def request() -> dict[str, Any]:
        with requests.Session() as session:
            session.trust_env = True
            response = session.get(
                ESPN_SCOREBOARD_URL,
                params={"dates": day, "limit": "100"},
                timeout=(ESPN_CONNECT_TIMEOUT, ESPN_READ_TIMEOUT),
            )
            response.raise_for_status()
            content = response.content
            if len(content) > ESPN_MAX_RESPONSE_BYTES:
                raise ScheduleSourceError(
                    f"Respuesta ESPN demasiado grande para {day}: "
                    f"{len(content)} bytes"
                )
            try:
                payload = response.json()
            except ValueError as error:
                raise ScheduleSourceError(
                    f"Respuesta ESPN no JSON para {day}: {error}"
                ) from error
            if not isinstance(payload, dict):
                raise ScheduleSourceError(
                    f"Respuesta ESPN inválida para {day}"
                )
            return payload

    return retry(
        request,
        f"ESPN scoreboard {day}",
        max_attempts=ESPN_MAX_ATTEMPTS,
        should_retry=_is_retriable_request_error,
    )


def _season_day_range(season: str) -> tuple[date, date]:
    """Rango aproximado de días de una temporada NBA a partir de `YYYY-YY`."""
    if not SEASON_PATTERN.fullmatch(season):
        raise ValueError(f"Temporada inválida: {season}")
    start_year = int(season[:4])
    # La pretemporada empieza a finales de septiembre/octubre y los playoffs
    # terminan a mediados de junio. Se consultan días con margen; los días sin
    # partidos devuelven events=[] y se descartan.
    return date(start_year, 10, 1), date(start_year + 1, 6, 25)


def _espn_probe_payload(season: str) -> dict[str, Any]:
    """Busca un día cuya respuesta de ESPN traiga el calendario de `season`.

    ESPN asigna la temporada de referencia según la fecha consultada: antes
    del arranque de la campaña devuelve el calendario de la temporada
    anterior. Se prueba primero un día dentro de la temporada (mediados de
    noviembre) y, si aun así no coincide, se prueban varios días candidatos.
    """
    start_day, end_day = _season_day_range(season)
    start_year = int(season[:4])
    # Mediados de noviembre de la temporada: siempre pertenece a ella y suele
    # traer calendario y partidos.
    candidates = [
        date(start_year, 11, 15),
        date(start_year, 12, 15),
        date(start_year, 10, 20),
        date(start_year, 10, 1),
    ]
    candidates = [
        moment for moment in candidates if start_day <= moment <= end_day
    ]
    last_season = ""
    last_error: Exception | None = None
    for moment in candidates:
        try:
            payload = _fetch_espn_payload(moment.strftime("%Y%m%d"))
        except Exception as error:  # noqa: BLE001
            last_error = error
            LOGGER.warning("ESPN sonda %s falló: %s", moment, error)
            continue
        leagues = payload.get("leagues") or []
        league = leagues[0] if leagues and isinstance(leagues[0], dict) else {}
        displayed = str((league.get("season") or {}).get("displayName") or "")
        if displayed == season or not displayed:
            return payload
        last_season = displayed
    raise ScheduleSourceError(
        f"ESPN no devolvió el calendario de {season}"
        + (f" (última temporada recibida: {last_season})" if last_season else "")
        + (f": {last_error}" if last_error else "")
    )


def fetch_espn_schedule(
    season: str,
    existing_games: list[dict[str, Any]] | None = None,
    *,
    days: list[str] | None = None,
) -> ScheduleFetchResult:
    """Fuente de respaldo alternativa: scoreboard público de ESPN.

    stats.nba.com se cuelga y cdn.nba.com devuelve 403 en GitHub Actions. ESPN
    responde con el calendario completo de la temporada (pretemporada, fase
    regular y playoffs), el marcador y el estado en directo.

    `existing_games` son los partidos ya guardados en Supabase (con `id`,
    `external_id`, `start_time_utc`, `away_team_external_id` y
    `home_team_external_id`, estos dos con el teamId oficial de NBA). Para no
    romper `player_game_stats` (que apunta a `games.id` y usa el `external_id`
    de NBA), cuando un evento ESPN corresponde a un partido existente se
    conserva su `external_id`. Los eventos que no existen en Supabase reciben
    un `external_id` estable derivado de su identificador de ESPN
    (`ESPN-<id>`).

    Si se pasa `days` (lista YYYYMMDD), solo se descargan esos días: es el modo
    incremental, que evita re-descargar la temporada completa cuando ya está
    almacenada. Si es None, se obtiene el calendario de la temporada y se
    descargan todos los días con partidos (carga completa).
    """
    started = time.monotonic()
    # 1) Si no se indican días concretos, un día de la temporada devuelve el
    #    calendario completo (días con partidos).
    if days is None:
        start_day, end_day = _season_day_range(season)
        probe_payload = _espn_probe_payload(season)
        try:
            season_days = _extract_espn_season_days(probe_payload)
        except ScheduleSourceError:
            total_days = (end_day - start_day).days + 1
            season_days = [
                (start_day + timedelta(days=offset)).strftime("%Y%m%d")
                for offset in range(total_days)
            ]
    else:
        season_days = sorted(set(days))
        if not season_days:
            raise ScheduleSourceError(
                f"ESPN incremental: no hay días a consultar para {season}"
            )

    # 2) Descarga de todos los días con partidos. Cada día es una petición
    #    independiente. Si un día falla definitivamente se continúa, pero se
    #    registra para no presentar datos adquiridos como completos.
    raw_events: dict[str, dict[str, Any]] = {}
    failed_days: list[str] = []

    def fetch_day(day: str) -> tuple[str, dict[str, Any] | None, Exception | None]:
        try:
            return day, _fetch_espn_payload(day), None
        except Exception as error:  # noqa: BLE001
            return day, None, error

    with ThreadPoolExecutor(max_workers=ESPN_MAX_WORKERS) as pool:
        for day, payload, error in pool.map(fetch_day, season_days):
            if error is not None or payload is None:
                failed_days.append(day)
                LOGGER.warning("ESPN scoreboard falló para %s: %s", day, error)
                continue
            for event in _extract_espn_events(payload, f"ESPN {day}"):
                event_id = str(event.get("id") or "").strip()
                if not event_id:
                    continue
                raw_events[event_id] = event

    if failed_days:
        # Nunca se devuelve el calendario como si estuviera completo: una
        # ingesta parcial podría dejar el calendario a medias. Se reintenta
        # solo la fracción fallida de forma secuencial antes de rendirse.
        LOGGER.warning(
            "ESPN: %s día(s) fallidos tras reintentos; reintento secuencial",
            len(failed_days),
        )
        still_failed: list[str] = []
        for day in list(failed_days):
            try:
                payload = _fetch_espn_payload(day)
            except Exception as error:  # noqa: BLE001
                still_failed.append(day)
                LOGGER.warning("ESPN scoreboard falló para %s: %s", day, error)
                continue
            for event in _extract_espn_events(payload, f"ESPN {day}"):
                event_id = str(event.get("id") or "").strip()
                if event_id:
                    raw_events[event_id] = event
        if still_failed:
            raise ScheduleSourceError(
                f"ESPN no pudo descargar {len(still_failed)} día(s) "
                f"de la temporada {season}: {', '.join(still_failed[:5])}"
            )
        failed_days = []

    if not raw_events:
        raise ScheduleSourceError(f"ESPN no devolvió partidos para {season}")

    # 3) Convertir cada evento al formato interno (mismo camino de validación
    #    que nba_api).
    source_games: list[dict[str, Any]] = []
    skipped_events = 0
    for event in raw_events.values():
        try:
            source_games.append(_espn_event_to_source_game(event))
        except (TypeError, ValueError) as error:
            skipped_events += 1
            LOGGER.warning(
                "Evento ESPN %s descartado: %s",
                event.get("id"),
                error,
            )

    if not source_games:
        raise ScheduleSourceError(
            f"ESPN no devolvió partidos válidos para {season}"
        )

    # 4) Conservar los external_id de Supabase en partidos ya existentes.
    if existing_games:
        adapted = _apply_existing_game_ids(source_games, existing_games)
    else:
        adapted = [_with_fallback_external_id(game) for game in source_games]

    LOGGER.info(
        "Calendario obtenido de ESPN: temporada=%s, partidos=%s, "
        "días=%s, días_fallidos=%s, eventos_descartados=%s, tiempo=%.2fs",
        season,
        len(adapted),
        len(season_days),
        len(failed_days),
        skipped_events,
        time.monotonic() - started,
    )
    return ScheduleFetchResult(games=adapted, source="espn")


def _with_fallback_external_id(source_game: dict[str, Any]) -> dict[str, Any]:
    """External id estable para un partido que no existe en Supabase.

    ESPN no publica el gameId oficial de NBA, así que se usa un id con prefijo
    propio (`ESPN-<eventId>`). Es único por evento y no colisiona con los ids
    numéricos de NBA. Si el partido ya existe en Supabase, `_apply_existing_game_ids`
    sustituye este valor por el external_id de NBA.
    """
    adapted = dict(source_game)
    event_id = str(source_game.get("gameId") or "").strip()
    if event_id and not event_id.startswith("ESPN-"):
        adapted["gameId"] = f"ESPN-{event_id}"
    return adapted


def _parse_utc_or_none(value: Any) -> datetime | None:
    """Devuelve una fecha UTC normalizada o None si no es parseable."""
    try:
        return parse_game_datetime(value)
    except (TypeError, ValueError):
        return None


def _apply_existing_game_ids(
    source_games: list[dict[str, Any]],
    existing_games: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Empareja partidos ESPN con filas existentes de Supabase sin duplicar.

    El emparejamiento es por equipos (visitante/local) y fecha UTC:
    - primero con hora exacta al segundo;
    - si no hay coincidencia exacta, por la misma pareja de equipos con una
      diferencia de hasta `EXISTING_GAME_MATCH_HOURS` horas (inicio retrasado o
      adelantado, o pequeñas diferencias entre fuentes);
    - si aún así no hay coincidencia, se deja el partido como nuevo con id
      `ESPN-<eventId>` (no se descarta nunca un partido real).

    Cuando encuentra una fila existente conserva su external_id de NBA. Si la
    pareja de equipos y la ventana horaria son ambiguas (dos partidos posibles),
    no adivina: deja el evento como nuevo en lugar de duplicar datos de otro.
    """
    by_pair_and_time: dict[tuple[int, int], list[dict[str, Any]]] = {}
    for game in existing_games:
        away_external = int(game.get("away_team_external_id") or 0)
        home_external = int(game.get("home_team_external_id") or 0)
        game_time = _parse_utc_or_none(game.get("start_time_utc"))
        if not away_external or not home_external or game_time is None:
            continue
        by_pair_and_time.setdefault((away_external, home_external), []).append(
            {
                "external_id": str(game.get("external_id") or ""),
                "start_time_utc": game_time,
            }
        )

    used_existing_ids: set[str] = set()
    adapted: list[dict[str, Any]] = []
    for source_game in source_games:
        away = source_game.get("awayTeam") or {}
        home = source_game.get("homeTeam") or {}
        try:
            away_external = int(away.get("teamId") or 0)
            home_external = int(home.get("teamId") or 0)
        except (TypeError, ValueError):
            adapted.append(_with_fallback_external_id(source_game))
            continue
        event_time = _parse_utc_or_none(source_game.get("gameDateTimeUTC"))
        candidates = by_pair_and_time.get((away_external, home_external), [])
        if event_time is not None and candidates:
            exact = [
                item
                for item in candidates
                if item["start_time_utc"] == event_time
                and item["external_id"] not in used_existing_ids
            ]
            match: dict[str, Any] | None = exact[0] if len(exact) == 1 else None
            if match is None:
                window = timedelta(hours=EXISTING_GAME_MATCH_HOURS)
                near = [
                    item
                    for item in candidates
                    if abs(item["start_time_utc"] - event_time) <= window
                    and item["external_id"] not in used_existing_ids
                ]
                if len(near) == 1:
                    match = near[0]
            if match is not None:
                used_existing_ids.add(match["external_id"])
                adapted_game = dict(source_game)
                adapted_game["gameId"] = match["external_id"]
                adapted_game["source"] = "espn"
                adapted.append(adapted_game)
                continue
        adapted.append(_with_fallback_external_id(source_game))
    return adapted


def source_games(
    season: str,
    existing_games: list[dict[str, Any]] | None = None,
    *,
    incremental: bool = False,
    live: bool = False,
) -> ScheduleFetchResult:
    """Obtiene los partidos de la temporada desde la fuente más fiable.

    Orden: stats.nba.com (fuente oficial y primaria), cdn.nba.com (CDN oficial)
    y, por último, ESPN (scoreboard público). Nunca devuelve datos parciales ni
    inventados: si todas las fuentes fallan, lanza error.

    `existing_games` (opcional) permite que la fuente ESPN conserve los
    external_id de NBA de los partidos que ya existen en Supabase, de modo que
    la ingesta actualice en vez de duplicar y no rompa `player_game_stats`.

    Con `incremental=True` la fuente ESPN solo descarga los días que puedan
    haber cambiado (partidos no terminados o de los últimos días), en lugar de
    la temporada completa. Los días ya finalizados no se vuelven a pedir.

    Con `live=True` (actualización intradiaria) se usa únicamente el scoreboard
    de ESPN, que es la fuente que responde en producción: stats.nba.com suele
    quedar colgado y cdn.nba.com devuelve 403 en GitHub Actions. Sólo se
    consulta la ventana reciente (UTC/Este) para refrescar los partidos en
    curso y los recién terminados, nunca el historial completo. `live` implica
    el filtrado incremental del resultado.
    """
    if live:
        days = live_espn_days(season, existing_games)
        result = fetch_espn_schedule(season, existing_games, days=days)
        return _filter_incremental(result, existing_games)
    try:
        result = fetch_stats_schedule(season)
        return _filter_incremental(result, existing_games) if incremental else result
    except ScheduleSourceError as stats_error:
        LOGGER.warning(
            "Fuente primaria agotada (%s); se intenta el CDN oficial de NBA",
            stats_error,
        )
    try:
        result = fetch_cdn_schedule(season)
        return _filter_incremental(result, existing_games) if incremental else result
    except ScheduleSourceError as cdn_error:
        LOGGER.warning(
            "CDN oficial de NBA agotado (%s); se intenta ESPN",
            cdn_error,
        )
    days = None
    if incremental:
        days = incremental_espn_days(season, existing_games)
    return fetch_espn_schedule(season, existing_games, days=days)


def _filter_incremental(
    result: ScheduleFetchResult,
    existing_games: list[dict[str, Any]] | None,
) -> ScheduleFetchResult:
    """Filtra el resultado de una fuente completa a los partidos relevantes.

    En modo incremental solo interesan:
    - partidos que no estén en Supabase (nuevos en el calendario);
    - partidos no terminados (scheduled/in_progress/postponed);
    - partidos de los últimos `RECENT_WINDOW_DAYS` días (o futuros).
    Los partidos ya terminados y anteriores a la ventana no se re-procesan.
    """
    if not existing_games:
        return result
    by_external = {
        str(game.get("external_id") or ""): game for game in existing_games
    }
    today_et = datetime.now(ESPN_NBA_TIME_ZONE).date()
    window_start = today_et - timedelta(days=RECENT_WINDOW_DAYS)
    window_end = today_et + timedelta(days=2)
    filtered: list[dict[str, Any]] = []
    for source_game in result.games:
        external_id = str(source_game.get("gameId") or "").strip()
        existing = by_external.get(external_id)
        if existing is None:
            # Partido nuevo (no estaba en Supabase): debe procesarse.
            filtered.append(source_game)
            continue
        status = str(existing.get("status") or "").strip().lower()
        if status in {"in_progress", "postponed", "cancelled"}:
            filtered.append(source_game)
            continue
        game_time = _parse_utc_or_none(source_game.get("gameDateTimeUTC"))
        if game_time is None:
            filtered.append(source_game)
            continue
        et_day = game_time.astimezone(ESPN_NBA_TIME_ZONE).date()
        if window_start <= et_day <= window_end:
            # Ventana reciente: resultados que acaban de cerrarse, partidos en
            # vivo y próximos días (cambios de horario, cuotas...).
            filtered.append(source_game)
    LOGGER.info(
        "Filtro incremental: %s de %s partidos requieren proceso",
        len(filtered),
        len(result.games),
    )
    return ScheduleFetchResult(games=filtered, source=result.source)


def incremental_espn_days(
    season: str,
    existing_games: list[dict[str, Any]] | None,
) -> list[str] | None:
    """Días (YYYYMMDD ET) que deben consultarse en una pasada incremental.

    En modo incremental no se re-descarga el calendario completo: los partidos
    futuros ya están en Supabase y no cambian salvo casos puntuales. Se
    consultan solo:
    - los días desde hace `RECENT_WINDOW_DAYS` hasta hoy + 1 (resultados
      recién cerrados, partidos en vivo y programación inmediata);
    - los días de partidos PASADOS que no estén terminados (en vivo,
      aplazados o que no se cerraron por alguna incidencia);
    - el día anterior al de hoy, por si un partido nocturno del Este cae en
      el día UTC siguiente.

    Devuelve None si no hay datos previos de la temporada en Supabase: en ese
    caso la carga debe ser completa.
    """
    if not existing_games:
        return None
    today_et = datetime.now(ESPN_NBA_TIME_ZONE).date()
    days: set[str] = set()
    for offset in range(-RECENT_WINDOW_DAYS, 2):
        day = today_et + timedelta(days=offset)
        days.add(day.strftime("%Y%m%d"))
    season_start = date(int(season[:4]), 10, 1)
    season_end = date(int(season[:4]) + 1, 6, 25)
    for game in existing_games:
        status = str(game.get("status") or "").strip().lower()
        if status == "finished":
            continue
        game_time = _parse_utc_or_none(game.get("start_time_utc"))
        if game_time is None:
            continue
        et_day = game_time.astimezone(ESPN_NBA_TIME_ZONE).date()
        if not (season_start <= et_day <= season_end):
            continue
        # Partidos futuros ya programados: no hace falta re-descargarlos cada
        # vez; solo interesan los de la ventana reciente.
        if et_day >= today_et - timedelta(days=RECENT_WINDOW_DAYS):
            continue
        if status == "scheduled":
            continue
        for shift in (0, -1, 1):
            days.add((et_day + timedelta(days=shift)).strftime("%Y%m%d"))
    return sorted(days)


def live_espn_days(
    season: str,
    existing_games: list[dict[str, Any]] | None,
    *,
    now: datetime | None = None,
) -> list[str] | None:
    """Días (YYYYMMDD ET) que consulta la actualización intradiaria (modo live).

    En modo live se consulta siempre la ventana reciente en hora del Este
    (ayer, hoy y mañana) para traer el marcador y estado en directo de los
    partidos en curso y los resultados de los que acaban de terminar. No se
    re-descarga el historial ni los partidos programados de días lejanos.
    Si un partido pasó a otro día por cambio de hora (por ejemplo aplazado y
    reprogramado) se añaden también los días de los partidos no terminados
    de la ventana reciente. Si no hay datos previos de la temporada, se
    consulta sólo la ventana reciente (nunca la temporada completa).
    """
    if not SEASON_PATTERN.fullmatch(season):
        raise ValueError(f"Temporada inválida: {season}")
    if now is None:
        now = datetime.now(timezone.utc)
    today_et = now.astimezone(ESPN_NBA_TIME_ZONE).date()
    days: set[str] = set()
    for offset in range(-LIVE_WINDOW_DAYS_BEFORE, LIVE_WINDOW_DAYS_AFTER + 1):
        days.add(
            (today_et + timedelta(days=offset)).strftime("%Y%m%d")
        )
    season_start = date(int(season[:4]), 10, 1)
    season_end = date(int(season[:4]) + 1, 6, 25)
    for game in existing_games or []:
        status = str(game.get("status") or "").strip().lower()
        if status == "finished":
            continue
        game_time = _parse_utc_or_none(game.get("start_time_utc"))
        if game_time is None:
            continue
        et_day = game_time.astimezone(ESPN_NBA_TIME_ZONE).date()
        if not (season_start <= et_day <= season_end):
            continue
        if et_day < today_et - timedelta(days=LIVE_WINDOW_DAYS_BEFORE):
            continue
        if et_day > today_et + timedelta(days=LIVE_WINDOW_DAYS_AFTER):
            continue
        for shift in (0, -1, 1):
            days.add((et_day + timedelta(days=shift)).strftime("%Y%m%d"))
    return sorted(days)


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

    # Solo temporada regular/playoffs/Cup de la temporada vigente: nunca
    # pretemporada (001) ni All-Star (003) ni partidos sin prefijo.
    if not is_counting_game(external_id):
        return None, (
            "NON_COUNTING_GAME: "
            f"Partido {external_id} no es de temporada (pretemporada/All-Star)"
        )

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
        # Fecha oficial del partido en horario del Este (ET). `start_time_utc`
        # es la fuente cronológica; la vista de Perú se deriva de él.
        "game_date": official_game_date_et(game_datetime.isoformat()),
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
            if error.startswith("NON_COUNTING_GAME:"):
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


def fetch_existing_games(
    client: Client,
    season: str,
    teams_by_external_id: Mapping[int, str],
) -> list[dict[str, Any]]:
    """Lee los partidos de la temporada ya guardados en Supabase.

    Se usa para que la fuente ESPN conserve el external_id de NBA de los
    partidos existentes y la ingesta actualice en lugar de duplicar.
    """
    team_external_by_id = {
        str(internal_id): int(external_id)
        for external_id, internal_id in teams_by_external_id.items()
    }
    games: list[dict[str, Any]] = []
    start = 0
    while True:
        end = start + PAGE_SIZE - 1

        def request() -> Any:
            return (
                client.table("games")
                .select(
                    "id,external_id,game_date,start_time_utc,status,"
                    "away_team_id,home_team_id"
                )
                .eq("season", season)
                .order("external_id")
                .range(start, end)
                .execute()
            )

        response = retry(request, f"consulta games {start}-{end}")
        page = response.data or []
        if not page:
            break
        for row in page:
            games.append(
                {
                    "id": str(row.get("id") or ""),
                    "external_id": str(row.get("external_id") or ""),
                    "start_time_utc": row.get("start_time_utc")
                    or row.get("game_date"),
                    "status": row.get("status"),
                    "away_team_external_id": team_external_by_id.get(
                        str(row.get("away_team_id") or "")
                    ),
                    "home_team_external_id": team_external_by_id.get(
                        str(row.get("home_team_id") or "")
                    ),
                }
            )
        if len(page) < PAGE_SIZE:
            break
        start += PAGE_SIZE
    return games


def run_ingestion(
    client: Client,
    season: str,
    *,
    incremental: bool = True,
    live: bool = False,
) -> int:
    started_at = utc_now()
    run_id = str(uuid.uuid4())
    if live:
        insert_ingestion_log(
            client,
            run_id,
            started_at,
            "espn",
            DATASET,
            "games_live",
        )
    else:
        insert_ingestion_log(
            client,
            run_id,
            started_at,
            SOURCE,
            DATASET,
            JOB,
        )

    try:
        teams_by_external_id = fetch_teams(client)
        existing_games = fetch_existing_games(
            client,
            season,
            teams_by_external_id,
        )
        fetched = source_games(
            season,
            existing_games,
            incremental=incremental,
            live=live,
        )
        source = fetched.games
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
            "source": fetched.source,
            "incremental": incremental or live,
            "mode": "live" if live else "daily",
            "existing_games": len(existing_games),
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
            "Ingesta terminada: fuente=%s, incremental=%s, live=%s, "
            "procesados=%s, upserted=%s, errores=%s, estado=%s",
            fetched.source,
            incremental or live,
            live,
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
            {"season": season, "phase": "failed", "mode": "live" if live else "daily", "error": str(error)},
        )
        LOGGER.error("Ingesta fallida: %s", error)
        return 1


def run_dry_run(
    client: Client,
    season: str,
    *,
    incremental: bool = True,
    live: bool = False,
) -> int:
    teams_by_external_id = fetch_teams(client)
    existing_games = fetch_existing_games(
        client,
        season,
        teams_by_external_id,
    )
    fetched = source_games(
        season,
        existing_games,
        incremental=incremental,
        live=live,
    )
    source = fetched.games
    rows, errors, status_counts, skipped = build_game_rows(
        source,
        season,
        teams_by_external_id,
        utc_now(),
    )
    LOGGER.info(
        "Dry-run: origen=%s, incremental=%s, live=%s, partidos_fuente=%s, "
        "equipos=%s, filas_validas=%s, errores=%s, omitidos=%s, estados=%s",
        fetched.source,
        incremental or live,
        live,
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


def run_check_only(
    client: Client,
    season: str,
    *,
    incremental: bool = True,
    live: bool = False,
) -> int:
    teams_by_external_id = fetch_teams(client)
    existing_games = fetch_existing_games(
        client,
        season,
        teams_by_external_id,
    )
    fetched = source_games(
        season,
        existing_games,
        incremental=incremental,
        live=live,
    )
    LOGGER.info(
        "Check-only: Supabase OK, equipos=%s, origen=%s, incremental=%s, "
        "partidos_fuente=%s, temporada=%s",
        len(teams_by_external_id),
        fetched.source,
        incremental,
        len(fetched.games),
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
    parser.add_argument(
        "--full",
        action="store_true",
        help="Carga completa del calendario (por defecto solo incremental)",
    )
    parser.add_argument(
        "--live",
        action="store_true",
        help=(
            "Actualización intradiaria: sólo ESPN, ventana reciente (UTC/Este) "
            "y filtrado incremental de partidos en curso/recién terminados"
        ),
    )
    return parser.parse_args()


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    args = parse_args()
    incremental = not args.full or args.live
    live = args.live
    load_environment()

    try:
        if args.check_only:
            return run_check_only(
                create_supabase_client(False),
                args.season,
                incremental=incremental,
                live=live,
            )
        if args.dry_run:
            return run_dry_run(
                create_supabase_client(False),
                args.season,
                incremental=incremental,
                live=live,
            )
        return run_ingestion(
            create_supabase_client(True),
            args.season,
            incremental=incremental,
            live=live,
        )
    except Exception as error:
        LOGGER.error("Ingesta abortada: %s", error)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
