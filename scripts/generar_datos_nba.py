#!/usr/bin/env python3
"""Genera la fuente pública para Claude: public/datos.json y public/resumen.txt.

Fuentes reales, todas gratuitas y sin claves en el repo:
- Supabase (SUPABASE_SERVICE_ROLE_KEY en el entorno): partidos, jugadores,
  estadísticas por partido, estadísticas de temporada, lesiones y calendario.
- NBA Stats (`nba_api`): catálogo de jugadores activos (posición, equipo).
- ESPN (API pública): cuotas de la jornada (spread, total, moneyline).

Uso local:
    .\\.venv\\Scripts\\python.exe scripts\\generar_datos_nba.py
    .\\.venv\\Scripts\\python.exe scripts\\generar_datos_nba.py --date 2026-12-25
    .\\.venv\\Scripts\\python.exe scripts\\generar_datos_nba.py --dry-run
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time as _time
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))

from claude_feed import (  # noqa: E402
    RECENT_GAMES_LIMIT,
    SCHEMA_VERSION,
    build_injuries_section,
    build_player_section,
    build_summary,
    build_team_section,
    game_log_entry,
    latest_injury_by_player,
)
from feed_quality import (  # noqa: E402
    build_profile_index,
    clean_profile,
    clean_scalar,
    find_invalid_values,
    resolve_log_team,
    strip_redundant_profiles,
)


ROOT_DIR = Path(__file__).resolve().parents[1]
PUBLIC_DIR = ROOT_DIR / "public"
DATA_PATH = PUBLIC_DIR / "datos.json"
SUMMARY_PATH = PUBLIC_DIR / "resumen.txt"
PROFILES_PATH = PUBLIC_DIR / "jugadores_perfil.json"
NBA_TIME_ZONE = ZoneInfo("America/New_York")
GENERATED_BY = "generar_datos_nba.py"

ESPN_SCOREBOARD = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard"
ESPN_SUMMARY = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary"

ESPN_TEAM_ABBREVIATIONS = {
    "GS": "GSW",
    "NY": "NYK",
    "SA": "SAS",
    "NO": "NOP",
    "NOR": "NOR",
    "UTAH": "UTA",
    "PHO": "PHX",
    "WSH": "WAS",
    "BKL": "BKN",
}

EXPECTED_WARNINGS = (
    "Disponibilidad y lesiones provienen del último reporte público de ESPN; "
    "no incluye titularidad de partidos que aún no han empezado.",
)

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
LOGGER = logging.getLogger("bet-nba")


class GenerationError(RuntimeError):
    pass


# ---------------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------------


def current_season(moment: datetime) -> str:
    if moment.month >= 10:
        return f"{moment.year}-{str(moment.year + 1)[-2:]}"
    return f"{moment.year - 1}-{str(moment.year)[-2:]}"


def resolve_date(value: str | None) -> date:
    if not value:
        return datetime.now(NBA_TIME_ZONE).date()
    try:
        return date.fromisoformat(value)
    except ValueError as error:
        raise GenerationError(f"Fecha inválida: {value}") from error


def game_day_window(day: date) -> tuple[str, str]:
    """Ventana UTC de una jornada NBA: las noches ET caen al día siguiente en UTC."""
    return start_utc_tuple(datetime.combine(day, time.min, tzinfo=NBA_TIME_ZONE))


def start_utc_tuple(start_et: datetime) -> tuple[str, str]:
    start_utc = start_et.astimezone(timezone.utc)
    end_utc = (start_et + timedelta(days=1)).astimezone(timezone.utc)
    return start_utc.isoformat(), end_utc.isoformat()


def normalize_z(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    return text


# ---------------------------------------------------------------------------
# Supabase (lectura REST con clave de servicio)
# ---------------------------------------------------------------------------


class SupabaseREST:
    """Lector paginado de PostgREST con credenciales de servicio."""

    def __init__(self, base_url: str, key: str):
        self.base_url = base_url.rstrip("/")
        self.key = key

    @classmethod
    def from_env(cls) -> "SupabaseREST":
        from ingestion_common import load_environment as load_shared_environment, supabase_url

        load_shared_environment()
        url = supabase_url()
        key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()
        if not key:
            raise GenerationError("La generación necesita SUPABASE_SERVICE_ROLE_KEY")
        return cls(url, key)

    def _get(self, path: str, params: dict[str, str]) -> tuple[Any, dict[str, str]]:
        url = f"{self.base_url}/rest/v1/{path}?{urlencode(params, doseq=True)}"
        request = Request(
            url,
            headers={
                "apikey": self.key,
                "Authorization": f"Bearer {self.key}",
                "Accept": "application/json",
                "Prefer": "count=exact",
            },
        )
        last_error: Exception | None = None
        for attempt in range(3):
            try:
                with urlopen(request, timeout=60) as response:
                    raw = response.read().decode("utf-8")
                    headers = {key.lower(): value for key, value in response.headers.items()}
                    return (json.loads(raw) if raw else None), headers
            except Exception as error:  # noqa: BLE001
                last_error = error
                if attempt < 2:
                    _time.sleep(2**attempt)
        raise GenerationError(f"Supabase {path} falló: {last_error}")

    def select(self, table: str, columns: str, params: dict[str, str] | None = None) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        page = 1000
        start = 0
        while True:
            query = {"select": columns, "limit": str(page), "offset": str(start)}
            if params:
                query.update(params)
            batch, headers = self._get(table, query)
            batch = batch or []
            rows.extend(batch)
            # La primera página trae el total exacto en content-range: si hay
            # varias páginas se descargan en paralelo (PostgREST admite
            # peticiones concurrentes).
            if start == 0 and len(batch) == page:
                total = 0
                try:
                    total = int((headers.get("content-range") or "").split("/")[-1])
                except ValueError:
                    total = 0
                if total > page:
                    remaining = list(range(page, total, page))
                    if remaining:
                        from concurrent.futures import ThreadPoolExecutor

                        def fetch_page(offset: int) -> list[dict[str, Any]]:
                            page_query = {"select": columns, "limit": str(page), "offset": str(offset)}
                            if params:
                                page_query.update(params)
                            data, _ = self._get(table, page_query)
                            return data or []

                        with ThreadPoolExecutor(max_workers=6) as pool:
                            for extra in pool.map(fetch_page, remaining):
                                rows.extend(extra)
                    return rows
            if len(batch) < page:
                break
            start += page
        return rows

    def count(self, table: str, params: dict[str, str] | None = None) -> int:
        query = {"select": "id", "limit": "1"}
        if params:
            query.update(params)
        _, headers = self._get(table, query)
        content_range = headers.get("content-range") or ""
        try:
            return int(content_range.split("/")[-1])
        except ValueError:
            return 0

    def upsert(
        self,
        table: str,
        rows: list[dict[str, Any]],
        on_conflict: str,
    ) -> None:
        url = f"{self.base_url}/rest/v1/{table}?on_conflict={on_conflict}"
        body = json.dumps(rows).encode("utf-8")
        request = Request(
            url,
            data=body,
            method="POST",
            headers={
                "apikey": self.key,
                "Authorization": f"Bearer {self.key}",
                "Content-Type": "application/json",
                "Prefer": "resolution=merge-duplicates,return=minimal",
            },
        )
        with urlopen(request, timeout=60) as response:
            response.read()


def fetch_teams(client: SupabaseREST) -> dict[str, dict[str, Any]]:
    rows = client.select("teams", "id,external_id,name,abbreviation,city,conference,division")
    return {str(row["id"]): row for row in rows}


def fetch_players(client: SupabaseREST) -> dict[str, dict[str, Any]]:
    rows = client.select(
        "players",
        "id,external_id,full_name,first_name,last_name,team_id,position,is_active",
        {"is_active": "eq.true"},
    )
    return {str(row["id"]): row for row in rows}


def fetch_season_stats(client: SupabaseREST, season: str) -> dict[str, list[dict[str, Any]]]:
    rows = client.select(
        "player_season_stats",
        "player_id,team_id,season,season_type,games_played,minutes_per_game,points_per_game,"
        "rebounds_per_game,assists_per_game,steals_per_game,blocks_per_game,turnovers_per_game",
        {"season": f"eq.{season}", "season_type": "eq.Regular Season"},
    )
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        grouped[str(row["player_id"])].append(row)
    return grouped


GAME_COLUMNS = (
    "id,external_id,season,game_date,start_time_utc,status,"
    "away_team_id,home_team_id,away_score,home_score"
)


def fetch_games_in_window(client: SupabaseREST, start_utc: str, end_utc: str) -> list[dict[str, Any]]:
    rows = client.select(
        "games",
        GAME_COLUMNS,
        {
            "start_time_utc": f"gte.{start_utc}",
            "and": f"(start_time_utc.lt.{end_utc})",
            "order": "start_time_utc.asc",
        },
    )
    return [row for row in rows if is_regular_season_game(row.get("external_id"))]


def fetch_games_by_date(client: SupabaseREST, day: date) -> list[dict[str, Any]]:
    rows = client.select(
        "games",
        GAME_COLUMNS,
        {"game_date": f"eq.{day.isoformat()}", "order": "start_time_utc.asc"},
    )
    return [row for row in rows if is_regular_season_game(row.get("external_id"))]


def is_regular_season_game(external_id: Any) -> bool:
    """NBA: 001=pretemporada, 002=temporada regular, 003=All-Star, 004=playoffs.

    Solo cuentan temporada regular, playoffs y Cup (006): la pretemporada y
    el All-Star no entran en la fuente pública actual.
    """
    return str(external_id or "").startswith(("002", "004", "006"))


def fetch_finished_games(client: SupabaseREST, season: str) -> list[dict[str, Any]]:
    rows = client.select(
        "games",
        GAME_COLUMNS,
        {"status": "eq.finished", "season": f"eq.{season}", "order": "start_time_utc.asc"},
    )
    return [row for row in rows if is_regular_season_game(row.get("external_id"))]


def fetch_player_game_stats(client: SupabaseREST, season: str) -> list[dict[str, Any]]:
    rows = client.select(
        "player_game_stats",
        "game_id,player_id,team_id,season,started,did_not_play,minutes,points,rebounds,assists,steals,"
        "blocks,turnovers,offensive_rebounds,defensive_rebounds",
        {"season": f"eq.{season}"},
    )
    return rows


# `note_published_at` es la fecha real de la nota según ESPN (`raw_payload.date`),
# distinta de `snapshot_at` (cuándo se descargó el reporte). Si ESPN no la envía
# llega como null y la nota se marca como no verificable, nunca como vigente.
INJURY_COLUMNS = (
    "player_id,team_id,snapshot_at,status,designation,reason,source,source_url,"
    "note_published_at:raw_payload->>date"
)


def fetch_injuries(client: SupabaseREST) -> list[dict[str, Any]]:
    # Solo se necesitan los snapshots recientes (últimas ~72 h). Se piden
    # ordenados de más reciente a más antiguo y se corta al salir de la
    # ventana; no se leen todos los históricos de la tabla.
    rows: list[dict[str, Any]] = []
    page_size = 1000
    cutoff: str | None = None
    offset = 0
    while offset < 5000:
        batch = client.select(
            "injury_snapshots",
            INJURY_COLUMNS,
            {"order": "snapshot_at.desc", "limit": str(page_size), "offset": str(offset)},
        )
        if not batch:
            break
        rows.extend(batch)
        newest = max(str(row.get("snapshot_at") or "") for row in batch)
        try:
            latest = datetime.fromisoformat(normalize_z(newest) or "")
            cutoff = (latest - timedelta(hours=72)).isoformat()
        except ValueError:
            cutoff = None
        oldest = min(str(row.get("snapshot_at") or "") for row in batch)
        if cutoff is not None and oldest < cutoff:
            break
        if len(batch) < page_size:
            break
        offset += page_size
    if not rows:
        return []
    if cutoff is not None:
        rows = [row for row in rows if str(row.get("snapshot_at") or "") >= cutoff]
    return rows


# ---------------------------------------------------------------------------
# ESPN: cuotas de la jornada
# ---------------------------------------------------------------------------


def http_json(url: str, params: dict[str, str]) -> dict[str, Any]:
    full_url = f"{url}?{urlencode(params)}"
    request = Request(
        full_url,
        headers={"User-Agent": "BET-NBA-Analytics/1.0", "Accept": "application/json"},
    )
    for attempt in range(3):
        try:
            with urlopen(request, timeout=30) as response:
                payload = json.loads(response.read().decode("utf-8"))
                return payload if isinstance(payload, dict) else {}
        except Exception as error:  # noqa: BLE001
            if attempt == 2:
                LOGGER.warning("ESPN %s falló: %s", url, error)
                return {}
            _time.sleep(2**attempt)
    return {}


def espn_abbreviation(value: str | None) -> str:
    text = (value or "").strip().upper()
    return ESPN_TEAM_ABBREVIATIONS.get(text, text)


def odds_number(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def american_odds_to_int(value: Any) -> int | None:
    """ESPN suele dar el moneyline como cadena ('-216', '+180')."""
    if value is None or value == "":
        return None
    try:
        return int(str(value).strip().replace("+", ""))
    except (TypeError, ValueError):
        return None


def moneyline_from_odds(side: dict[str, Any] | None, moneylines: dict[str, Any] | None) -> int | None:
    if isinstance(moneylines, dict):
        close = moneylines.get("close") or moneylines.get("open") or {}
        if isinstance(close, dict):
            value = american_odds_to_int(close.get("odds"))
            if value is not None:
                return value
    if isinstance(side, dict):
        return american_odds_to_int(side.get("moneyLine"))
    return None


def fetch_espn_games_for_day(day: date) -> list[dict[str, Any]]:
    payload = http_json(ESPN_SCOREBOARD, {"dates": day.strftime("%Y%m%d"), "limit": "60"})
    games: list[dict[str, Any]] = []
    for event in payload.get("events") or []:
        competition = (event.get("competitions") or [{}])[0]
        competitors = competition.get("competitors") or []
        away = next((item for item in competitors if item.get("homeAway") == "away"), None)
        home = next((item for item in competitors if item.get("homeAway") == "home"), None)
        if not away or not home:
            continue
        odds = (competition.get("odds") or [{}])[0]
        provider = odds.get("provider")
        provider_name = provider.get("name") if isinstance(provider, dict) else None
        away_odds = odds.get("awayTeamOdds") if isinstance(odds.get("awayTeamOdds"), dict) else {}
        home_odds = odds.get("homeTeamOdds") if isinstance(odds.get("homeTeamOdds"), dict) else {}
        moneylines = odds.get("moneyline") if isinstance(odds.get("moneyline"), dict) else {}
        spread = odds_number(odds.get("spread"))
        details = str(odds.get("details") or "")
        spread_team_pick = details.split()[0].upper() if details else None
        if spread_team_pick is None and odds.get("spread") is not None:
            if away_odds.get("favorite"):
                spread_team_pick = espn_abbreviation((away.get("team") or {}).get("abbreviation"))
            elif home_odds.get("favorite"):
                spread_team_pick = espn_abbreviation((home.get("team") or {}).get("abbreviation"))
        games.append(
            {
                "espn_id": str(event.get("id") or ""),
                "date_et": normalize_z(event.get("date")),
                "status": str(((event.get("status") or {}).get("type") or {}).get("state") or ""),
                "away_abbr": espn_abbreviation((away.get("team") or {}).get("abbreviation")),
                "home_abbr": espn_abbreviation((home.get("team") or {}).get("abbreviation")),
                "spread": spread,
                "spread_team": espn_abbreviation(spread_team_pick) if spread_team_pick else None,
                "total": odds_number(odds.get("overUnder")),
                "details": details or None,
                "away_moneyline": moneyline_from_odds(away_odds, (moneylines or {}).get("away") if isinstance(moneylines, dict) else None),
                "home_moneyline": moneyline_from_odds(home_odds, (moneylines or {}).get("home") if isinstance(moneylines, dict) else None),
                "provider": provider_name or "espn",
            }
        )
    return games


def fetch_espn_summary_odds(event_id: str) -> dict[str, Any] | None:
    payload = http_json(ESPN_SUMMARY, {"event": event_id})
    pickcenter = payload.get("pickcenter") or []
    pick = pickcenter[0] if pickcenter and isinstance(pickcenter[0], dict) else None
    if not pick:
        return None
    provider = pick.get("provider")
    provider_name = pick.get("name") if isinstance(provider, dict) else None
    moneylines = pick.get("moneyline") if isinstance(pick.get("moneyline"), dict) else {}
    return {
        "spread": odds_number(pick.get("spread")),
        "total": odds_number(pick.get("overUnder")),
        "details": pick.get("details"),
        "away_moneyline": moneyline_from_odds(
            pick.get("awayTeamOdds"),
            (moneylines or {}).get("away") if isinstance(moneylines, dict) else None,
        ),
        "home_moneyline": moneyline_from_odds(
            pick.get("homeTeamOdds"),
            (moneylines or {}).get("home") if isinstance(moneylines, dict) else None,
        ),
        "provider": provider_name or "espn",
    }


def normalize_odds(raw: dict[str, Any], away_abbr: str, home_abbr: str) -> dict[str, Any] | None:
    """ESPN expone `spread` como la línea del LOCAL; se normaliza a favorito negativo."""
    spread = odds_number(raw.get("spread"))
    total = odds_number(raw.get("total"))
    if spread is None and total is None:
        return None
    spread_team = None
    home_spread = None
    away_spread = None
    favourite_line = None
    if spread is not None:
        details = str(raw.get("details") or "").upper()
        favourite = espn_abbreviation(str(raw.get("spread_team") or "")) or None
        if not favourite:
            favourite = next(
                (abbr for abbr in (away_abbr, home_abbr) if abbr and details.startswith(abbr)),
                None,
            )
        if not favourite:
            favourite = home_abbr if spread < 0 else away_abbr
        spread_team = favourite
        home_spread = round(spread, 1)
        away_spread = round(-spread, 1)
        favourite_line = round(-abs(spread), 1)
    return {
        "spread": favourite_line,
        "spread_team": spread_team,
        "home_spread": home_spread,
        "away_spread": away_spread,
        "total": round(total, 1) if total is not None else None,
        "away_moneyline": raw.get("away_moneyline"),
        "home_moneyline": raw.get("home_moneyline"),
        "provider": raw.get("provider") or "espn",
    }


def resolve_odds(
    game_rows: list[dict[str, Any]],
    teams: dict[str, dict[str, Any]],
    day: date,
    *,
    warnings: list[str],
    use_summary_fallback: bool = True,
) -> dict[str, dict[str, Any]]:
    """Empareja partidos de Supabase con cuotas ESPN por equipos (y hora si hay varias)."""
    candidates: list[dict[str, Any]] = []
    for offset in (0, -1, 1):
        candidates.extend(fetch_espn_games_for_day(day + timedelta(days=offset)))

    matched: dict[str, dict[str, Any]] = {}
    used_event_ids: set[str] = set()
    for game in game_rows:
        away_abbr = str((teams.get(str(game.get("away_team_id"))) or {}).get("abbreviation") or "")
        home_abbr = str((teams.get(str(game.get("home_team_id"))) or {}).get("abbreviation") or "")

        def pick() -> tuple[dict[str, Any], float] | None:
            best: tuple[dict[str, Any], float] | None = None
            for item in candidates:
                if item["espn_id"] in used_event_ids:
                    continue
                if item["away_abbr"] != away_abbr or item["home_abbr"] != home_abbr:
                    continue
                diff = 0.0
                game_time = normalize_z(game.get("start_time_utc"))
                if game_time and item.get("date_et"):
                    try:
                        diff = abs(
                            (datetime.fromisoformat(game_time) - datetime.fromisoformat(item["date_et"])).total_seconds()
                        ) / 60
                    except ValueError:
                        diff = 1e9
                if best is None or diff < best[1]:
                    best = (item, diff)
            return best

        found = pick()
        if found and found[1] > 600:
            found = None
        if found is None:
            if use_summary_fallback:
                for item in candidates:
                    if item["away_abbr"] == away_abbr and item["home_abbr"] == home_abbr and item["espn_id"] not in used_event_ids:
                        raw = fetch_espn_summary_odds(item["espn_id"])
                        if raw:
                            normalized = normalize_odds(raw, away_abbr, home_abbr)
                            if normalized:
                                matched[str(game.get("external_id"))] = normalized
                                used_event_ids.add(item["espn_id"])
                        break
            continue
        item, _ = found
        used_event_ids.add(item["espn_id"])
        normalized = normalize_odds(item, away_abbr, home_abbr)
        if normalized:
            matched[str(game.get("external_id"))] = normalized

    if game_rows and not matched:
        warnings.append(
            "Cuotas (spread/total) no disponibles para esta jornada: ESPN no publicó líneas para estos partidos."
        )
    return matched


# ---------------------------------------------------------------------------
# nba_api: catálogo de jugadores activos (posición y equipo actual)
# ---------------------------------------------------------------------------


def fetch_nba_active_players(season: str) -> dict[int, dict[str, Any]]:
    """Perfil activo desde PlayerIndex: nombre, posición, equipo, físico y dorsal.

    Es un dato enriquecido opcional: si stats.nba.com cuelga (GitHub Actions)
    se abandona rápido (timeout corto y 1 intento) y el generador sigue con los
    datos de Supabase y del perfil guardado.
    """
    try:
        from nba_api.stats.endpoints import PlayerIndex
    except Exception as error:  # noqa: BLE001
        LOGGER.warning("nba_api no disponible: %s", error)
        return {}
    try:
        endpoint = PlayerIndex(season=season, timeout=12)
        frame = endpoint.player_index.get_data_frame()
    except Exception as error:  # noqa: BLE001
        LOGGER.warning("PlayerIndex falló: %s", error)
        return {}
    players: dict[int, dict[str, Any]] = {}
    for row in frame.to_dict("records"):
        if not row.get("ROSTER_STATUS"):
            continue
        player_id = int(row.get("PERSON_ID") or 0)
        if not player_id:
            continue
        first = str(row.get("PLAYER_FIRST_NAME") or "").strip()
        last = str(row.get("PLAYER_LAST_NAME") or "").strip()
        full_name = f"{first} {last}".strip()
        players[player_id] = {
            "external_id": player_id,
            "full_name": full_name,
            "position": clean_scalar(row.get("POSITION")),
            "team_external_id": int(row.get("TEAM_ID") or 0) or None,
            "jersey_number": clean_scalar(row.get("JERSEY_NUMBER")),
            "height": clean_scalar(row.get("HEIGHT")),
            "weight": clean_scalar(row.get("WEIGHT")),
            "college": clean_scalar(row.get("COLLEGE")),
            "country": clean_scalar(row.get("COUNTRY")),
            "draft_year": int(row["DRAFT_YEAR"]) if row.get("DRAFT_YEAR") not in (None, "", 0) and float(row["DRAFT_YEAR"]).is_integer() else None,
            "draft_round": int(row["DRAFT_ROUND"]) if row.get("DRAFT_ROUND") not in (None, "", 0) and float(row["DRAFT_ROUND"]).is_integer() else None,
            "draft_number": int(row["DRAFT_NUMBER"]) if row.get("DRAFT_NUMBER") not in (None, "", 0) and float(row["DRAFT_NUMBER"]).is_integer() else None,
        }
    return players


# ---------------------------------------------------------------------------
# Construcción de la jornada
# ---------------------------------------------------------------------------


def game_side(team: dict[str, Any] | None, home: bool) -> dict[str, Any]:
    team = team or {}
    return {
        "team_id": int(team.get("external_id") or 0),
        "name": team.get("name") or "",
        "abbreviation": team.get("abbreviation") or "",
        "city": team.get("city") or "",
        "home": home,
    }


def resolve_jornada(client: SupabaseREST, day: date) -> tuple[date, list[dict[str, Any]], str, list[str]]:
    """Jornada a analizar: hoy si aún tiene partidos por jugar; si no, la próxima."""
    warnings: list[str] = []
    start_utc, end_utc = game_day_window(day)
    rows = fetch_games_in_window(client, start_utc, end_utc)
    if not rows:
        rows = fetch_games_by_date(client, day)
    if rows and any(row.get("status") in {"scheduled", "in_progress"} for row in rows):
        return day, rows, "hoy", warnings

    for offset in range(1, 15):
        probe = day + timedelta(days=offset)
        probe_start, probe_end = game_day_window(probe)
        candidate_rows = fetch_games_in_window(client, probe_start, probe_end)
        if not candidate_rows:
            candidate_rows = fetch_games_by_date(client, probe)
        if candidate_rows:
            if rows:
                warnings.append(
                    f"Los partidos del {day.isoformat()} ya finalizaron; se usa la jornada del {probe.isoformat()}."
                )
            else:
                warnings.append(f"No hay partidos el {day.isoformat()}; se usa la próxima jornada disponible.")
            return probe, candidate_rows, "siguiente", warnings

    if rows:
        return day, rows, "hoy", warnings
    warnings.append("No se encontraron jornadas próximas en el calendario.")
    return day, [], "vacia", warnings


def build_game_logs(
    finished_games: list[dict[str, Any]],
    stat_rows: list[dict[str, Any]],
    teams: dict[str, dict[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    """Log por jugador: partido, rival, localía y resultado; más reciente primero."""
    logs: dict[str, list[dict[str, Any]]] = defaultdict(list)
    inner_game_fields = {str(game["id"]): game for game in finished_games}
    for row in stat_rows:
        game = inner_game_fields.get(str(row.get("game_id")))
        if game is None:
            continue
        home_id = str(game.get("home_team_id"))
        away_id = str(game.get("away_team_id"))
        team_id = str(row.get("team_id"))
        if team_id == home_id:
            is_home: bool | None = True
            opponent_id = away_id
        elif team_id == away_id:
            is_home = False
            opponent_id = home_id
        else:
            is_home = None
            opponent_id = None
        team_score = game.get("home_score") if is_home else game.get("away_score")
        opponent_score = game.get("away_score") if is_home else game.get("home_score")
        result = None
        # Si el equipo del jugador no coincide con ninguno de los dos del partido
        # no se puede saber quién ganó: no se adivina.
        if is_home is not None and team_score is not None and opponent_score is not None:
            result = "W" if team_score > opponent_score else "L" if team_score < opponent_score else None
        logs[str(row.get("player_id"))].append(
            game_log_entry(
                game_id=str(game.get("external_id") or ""),
                game_date=game.get("game_date"),
                team=resolve_log_team(row.get("team_id"), teams),
                opponent=(teams.get(opponent_id) or {}).get("abbreviation") if opponent_id else None,
                is_home=is_home,
                result=result,
                row=row,
            )
        )
    for player_id, games in logs.items():
        games.sort(
            key=lambda item: (str(item.get("date") or ""), str(item.get("game_id") or "")),
            reverse=True,
        )
        logs[player_id] = games[:RECENT_GAMES_LIMIT]
    return logs


def build_team_logs(
    finished_games: list[dict[str, Any]],
    teams: dict[str, dict[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    logs: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for game in finished_games:
        if game.get("status") != "finished":
            continue
        home_id = str(game.get("home_team_id"))
        away_id = str(game.get("away_team_id"))
        home_score = game.get("home_score")
        away_score = game.get("away_score")
        if home_score is None or away_score is None:
            continue
        common = {
            "game_id": str(game.get("external_id") or ""),
            "date": str(game.get("game_date") or "")[:10],
        }

        def outcome(score: int, against: int) -> str:
            return "W" if score > against else "L" if score < against else "T"

        logs[home_id].append(
            {
                **common,
                "opponent": (teams.get(away_id) or {}).get("abbreviation"),
                "home": True,
                "result": outcome(home_score, away_score),
                "points_for": home_score,
                "points_against": away_score,
            }
        )
        logs[away_id].append(
            {
                **common,
                "opponent": (teams.get(home_id) or {}).get("abbreviation"),
                "home": False,
                "result": outcome(away_score, home_score),
                "points_for": away_score,
                "points_against": home_score,
            }
        )
    for team_id, games in logs.items():
        games.sort(key=lambda item: (item["date"], item["game_id"]), reverse=True)
        logs[team_id] = games[:RECENT_GAMES_LIMIT]
    return logs


def fetch_standings_status(client: SupabaseREST, season: str) -> tuple[str | None, int]:
    try:
        rows = client.select("standings", "team_id,snapshot_date", {"season": f"eq.{season}"})
    except Exception:  # noqa: BLE001
        return None, 0
    latest_date = max((str(row.get("snapshot_date") or "") for row in rows if row.get("snapshot_date")), default=None)
    return latest_date, len(rows)


def build_standings_lookup(client: SupabaseREST, season: str) -> dict[str, dict[str, Any]]:
    try:
        rows = client.select(
            "standings",
            "team_id,snapshot_date,conference,conference_rank,division_rank,wins,losses,win_pct,"
            "current_streak,home_record,away_record,last_ten_record",
            {"season": f"eq.{season}", "order": "snapshot_date.desc"},
        )
    except Exception:  # noqa: BLE001
        return {}
    latest: dict[str, dict[str, Any]] = {}
    for row in rows:
        team_id = str(row.get("team_id"))
        if team_id and team_id not in latest:
            latest[team_id] = row
    return latest


def enrich_players(
    players: dict[str, dict[str, Any]],
    nba_players: dict[int, dict[str, Any]],
    teams: dict[str, dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Completa posición/equipo desde nba_api cuando Supabase no los tiene."""
    teams_by_external = {int(team.get("external_id") or 0): team_id for team_id, team in teams.items()}
    enriched: dict[str, dict[str, Any]] = {}
    for player_id, player in players.items():
        external_id = int(player.get("external_id") or 0)
        nba_player = nba_players.get(external_id) or {}
        team_id = str(player["team_id"]) if player.get("team_id") else None
        if team_id is None and nba_player.get("team_external_id"):
            team_id = teams_by_external.get(int(nba_player["team_external_id"]))
        enriched[player_id] = {
            **player,
            "team_id": team_id,
            "position": player.get("position") or nba_player.get("position"),
            "full_name": player.get("full_name") or nba_player.get("full_name"),
            "profile": clean_profile(
                {
                    "position": player.get("position") or nba_player.get("position"),
                    "jersey_number": nba_player.get("jersey_number"),
                    "height": nba_player.get("height"),
                    "weight": nba_player.get("weight"),
                    "college": nba_player.get("college"),
                    "country": nba_player.get("country"),
                    "draft_year": nba_player.get("draft_year"),
                    "draft_round": nba_player.get("draft_round"),
                    "draft_number": nba_player.get("draft_number"),
                }
            ),
        }
    return enriched


def build_players_payload(
    *,
    game_rows: list[dict[str, Any]],
    teams: dict[str, dict[str, Any]],
    players: dict[str, dict[str, Any]],
    season_stats: dict[str, list[dict[str, Any]]],
    game_logs: dict[str, list[dict[str, Any]]],
    injury_by_player: dict[str, dict[str, Any]],
    official_by_player: dict[str, list[dict[str, Any]]] | None = None,
    now_utc: str,
    game_day: str | None = None,
) -> list[dict[str, Any]]:
    """Jugadores de la jornada primero; el resto de activos con sus últimos 15."""
    official_by_player = official_by_player or {}
    day_opponents = jornada_opponents(game_rows, teams)
    teams_index = list(teams.values())
    upcoming_by_team: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
    for game in game_rows:
        away_id = str(game.get("away_team_id"))
        home_id = str(game.get("home_team_id"))
        if game.get("status") in {"scheduled", "in_progress"}:
            upcoming_by_team.setdefault(home_id, (game, teams.get(away_id, {})))
            upcoming_by_team.setdefault(away_id, (game, teams.get(home_id, {})))

    payload: list[dict[str, Any]] = []
    for player_id, player in players.items():
        team_id = str(player.get("team_id")) if player.get("team_id") else None
        team = teams.get(team_id) if team_id else None
        if team is None:
            continue
        season_rows = season_stats.get(player_id) or []
        season_row = season_rows[0] if season_rows else None
        matchup = upcoming_by_team.get(team_id)
        game_id = None
        is_home: bool | None = None
        opponent = None
        matchup_label: str | None = None
        if matchup:
            game, opponent = matchup
            game_id = str(game.get("external_id") or "")
            is_home = str(game.get("home_team_id")) == team_id
            away_abbr = (teams.get(str(game.get("away_team_id"))) or {}).get("abbreviation") or ""
            home_abbr = (teams.get(str(game.get("home_team_id"))) or {}).get("abbreviation") or ""
            matchup_label = f"{away_abbr}@{home_abbr}" if away_abbr and home_abbr else None

        entry = build_player_section(
            player=player,
            team=team,
            opponent=opponent,
            is_home=is_home,
            game_id=game_id,
            season_row=season_row,
            season_type="Regular Season",
            recent_games=game_logs.get(player_id, []),
            injury=injury_by_player.get(player_id),
            now_utc=now_utc,
            game_day=game_day,
            teams_index=teams_index,
            assessment_opponent=day_opponents.get(team.get("abbreviation") or ""),
            official_injuries=official_injuries_for_player(
                official_by_player,
                player_id,
                game_day=game_day,
                matchup=matchup_label,
                team_name=team.get("name"),
            ),
            game_start_utc=_game_start_for_player(matchup, team_id),
        )
        entry["position"] = player.get("position")
        entry["profile"] = player.get("profile")
        entry["plays_today"] = matchup is not None
        payload.append(entry)

    payload.sort(
        key=lambda item: (
            not item.get("plays_today"),
            (item.get("team") or {}).get("name") or "zzz",
            item.get("name") or "",
        )
    )
    return payload


def _game_start_for_player(
    matchup: tuple[dict[str, Any], dict[str, Any]] | None,
    team_id: str | None,
) -> str | None:
    """`start_time_utc` del partido del jugador (para validar la fuente oficial)."""
    if not matchup:
        return None
    game, _opponent = matchup
    return game.get("start_time_utc") or None


def jornada_opponents(
    game_rows: list[dict[str, Any]],
    teams: dict[str, dict[str, Any]],
) -> dict[str, str]:
    """Abreviatura de equipo -> abreviatura de su rival en la jornada (cualquier estado)."""
    opponents: dict[str, str] = {}
    for game in game_rows:
        away = teams.get(str(game.get("away_team_id"))) or {}
        home = teams.get(str(game.get("home_team_id"))) or {}
        if away.get("abbreviation") and home.get("abbreviation"):
            opponents[away["abbreviation"]] = home["abbreviation"]
            opponents[home["abbreviation"]] = away["abbreviation"]
    return opponents


def jornada_injuries(
    injury_rows: list[dict[str, Any]],
    players: dict[str, dict[str, Any]],
    teams: dict[str, dict[str, Any]],
    *,
    now_utc: str | None = None,
    game_day: str | None = None,
    upcoming_opponents: dict[str, str] | None = None,
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    enriched: list[dict[str, Any]] = []
    for row in injury_rows:
        player = players.get(str(row.get("player_id"))) or {}
        team = teams.get(str(row.get("team_id") or player.get("team_id") or "")) or {}
        enriched.append(
            {
                **row,
                "player_id": str(row.get("player_id")),
                "name": player.get("full_name") or "Jugador no disponible",
                "external_id": player.get("external_id"),
                "team_abbreviation": team.get("abbreviation"),
            }
        )
    by_player = latest_injury_by_player(enriched)
    section = build_injuries_section(
        enriched,
        now_utc=now_utc,
        game_day=game_day,
        teams=list(teams.values()),
        upcoming_opponents=upcoming_opponents,
    )
    return by_player, section


def official_injuries_by_player(
    injury_rows: list[dict[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    """Filas `source="nba_official"` agrupadas por jugador (más reciente primero)."""
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in injury_rows:
        if str(row.get("source") or "").lower() != "nba_official":
            continue
        player_id = str(row.get("player_id") or "")
        if not player_id:
            continue
        grouped.setdefault(player_id, []).append(row)
    for rows in grouped.values():
        rows.sort(key=lambda item: str(item.get("snapshot_at") or ""), reverse=True)
    return grouped


def official_injuries_for_player(
    official_by_player: dict[str, list[dict[str, Any]]],
    player_id: str,
    *,
    game_day: str | None = None,
    matchup: str | None = None,
    team_name: str | None = None,
) -> list[dict[str, Any]]:
    """Filas oficiales del jugador que casan con jornada/partido/equipo.

    Usa `raw_payload.row` (partido, fecha, equipo) guardado por la ingesta.
    """
    rows = official_by_player.get(str(player_id)) or []
    matched: list[dict[str, Any]] = []
    for row in rows:
        payload = row.get("raw_payload") if isinstance(row.get("raw_payload"), dict) else {}
        inner = payload.get("row") if isinstance(payload.get("row"), dict) else {}
        game_date = inner.get("game_date")
        if game_day and game_date and str(game_date)[:10] != str(game_day)[:10]:
            continue
        row_matchup = str(inner.get("matchup") or "").upper()
        if matchup and row_matchup and row_matchup != matchup.upper():
            continue
        row_team = str(inner.get("team") or "").strip().lower()
        if team_name and row_team and row_team != str(team_name).strip().lower():
            # El equipo del reporte puede venir como nombre completo o abbr.
            if row_team != str(team_name).strip().lower():
                continue
        matched.append(row)
    return matched


def load_saved_profiles() -> dict[int, dict[str, Any]]:
    """Carga `public/jugadores_perfil.json` (perfil de la última generación).

    Se usa como respaldo cuando stats.nba.com/PlayerIndex no responde, para
    no perder posición, dorsal, físico, universidad, país, etc.
    """
    try:
        raw = PROFILES_PATH.read_text(encoding="utf-8")
        saved = json.loads(raw)
    except (OSError, ValueError):
        return {}
    if not isinstance(saved, dict):
        return {}
    players: dict[int, dict[str, Any]] = {}
    for key, entry in saved.items():
        try:
            player_id = int(key)
        except (TypeError, ValueError):
            continue
        if not isinstance(entry, dict):
            continue
        profile = clean_profile(entry.get("profile")) or {}
        players[player_id] = {
            "external_id": player_id,
            "full_name": entry.get("name"),
            "position": clean_scalar(entry.get("position")) or profile.get("position"),
            **profile,
        }
    return players


def generate(
    client: SupabaseREST,
    day: date,
    *,
    season_override: str | None = None,
    use_summary_fallback: bool = True,
    offline: bool = False,
) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    season = season_override or current_season(now)
    warnings: list[str] = list(EXPECTED_WARNINGS)

    teams = fetch_teams(client)
    if not teams:
        raise GenerationError("No hay equipos en Supabase")

    raw_players = fetch_players(client)
    jornada_day, game_rows, jornada_status, jornada_warnings = resolve_jornada(client, day)
    warnings.extend(jornada_warnings)

    season_stats = fetch_season_stats(client, season)
    finished_games = fetch_finished_games(client, season)
    stat_rows = fetch_player_game_stats(client, season)
    game_logs = build_game_logs(finished_games, stat_rows, teams)
    team_logs = build_team_logs(finished_games, teams)
    standings_latest, standings_count = fetch_standings_status(client, season)
    standings_outcome = os.getenv("STANDINGS_OUTCOME", "success")
    if standings_outcome in {"success", "skipped"}:
        if standings_count == 0:
            warnings.append("Standings incompleto: no hay filas para esta temporada.")
            standings_status = "incompleto"
        else:
            standings_status = "ok"
    else:
        standings_status = "fallido"
        warnings.append(
            "Standings no se actualizó en esta ejecución "
            f"(resultado={standings_outcome}); se conserva el snapshot más reciente "
            f"({standings_latest or 'no disponible'})."
        )
    standings = build_standings_lookup(client, season)

    injury_rows = fetch_injuries(client)
    # ESPN y NBA Official conviven en `injury_snapshots` (columna `source`).
    # `by_player` para `availability` base usa solo ESPN (compatibilidad); las
    # filas oficiales se cruzan aparte por jugador/partido.
    espn_injury_rows = [
        row for row in injury_rows if str(row.get("source") or "").lower() != "nba_official"
    ]
    official_by_player = official_injuries_by_player(injury_rows)
    injury_by_player, injuries_section = jornada_injuries(
        espn_injury_rows,
        raw_players,
        teams,
        now_utc=now.isoformat(),
        game_day=jornada_day.isoformat(),
        upcoming_opponents=jornada_opponents(game_rows, teams),
    )

    # Back-to-back: ¿jugó el equipo también el día anterior (jornada ET)?
    previous_start, previous_end = game_day_window(jornada_day - timedelta(days=1))
    previous_teams: set[str] = set()
    if game_rows:
        for item in fetch_games_in_window(client, previous_start, previous_end):
            if item.get("status") == "finished":
                previous_teams.add(str(item.get("away_team_id")))
                previous_teams.add(str(item.get("home_team_id")))

    odds: dict[str, dict[str, Any]] = {}
    if game_rows and not offline:
        odds = resolve_odds(
            game_rows,
            teams,
            jornada_day,
            warnings=warnings,
            use_summary_fallback=use_summary_fallback,
        )

    games_payload: list[dict[str, Any]] = []
    for game in game_rows:
        game_id = str(game.get("external_id") or "")
        odds_for_game = odds.get(game_id) or {}
        games_payload.append(
            {
                "game_id": game_id,
                "date": str(game.get("game_date") or "")[:10] or None,
                "start_time_utc": game.get("start_time_utc"),
                "status": game.get("status"),
                "away": game_side(teams.get(str(game.get("away_team_id"))), False),
                "home": game_side(teams.get(str(game.get("home_team_id"))), True),
                "score": {"away": game.get("away_score"), "home": game.get("home_score")},
                "context": {
                    "spread": odds_for_game.get("spread"),
                    "spread_team": odds_for_game.get("spread_team"),
                    "home_spread": odds_for_game.get("home_spread"),
                    "away_spread": odds_for_game.get("away_spread"),
                    "total": odds_for_game.get("total"),
                    "moneyline": {
                        "away": odds_for_game.get("away_moneyline"),
                        "home": odds_for_game.get("home_moneyline"),
                    },
                    "odds_source": odds_for_game.get("provider") or "no_disponible",
                    "back_to_back": {
                        "away": str(game.get("away_team_id")) in previous_teams,
                        "home": str(game.get("home_team_id")) in previous_teams,
                    },
                },
            }
        )

    nba_players = {} if offline else fetch_nba_active_players(season)
    if not nba_players:
        # stats.nba.com no disponible (típico en GitHub Actions): se reutiliza
        # el perfil guardado de la última generación, si existe, para no perder
        # posición/jugador/país/etc.
        nba_players = load_saved_profiles()
        if not nba_players and not offline:
            warnings.append(
                "Catálogo de posición/equipo de nba_api no disponible; "
                "se usan los datos de Supabase."
            )
    players = enrich_players(raw_players, nba_players, teams)

    players_payload = build_players_payload(
        game_rows=game_rows,
        teams=teams,
        players=players,
        season_stats=season_stats,
        game_logs=game_logs,
        injury_by_player=injury_by_player,
        official_by_player=official_by_player,
        now_utc=now.isoformat(),
        game_day=jornada_day.isoformat(),
    )
    teams_payload = [
        build_team_section(team=team, recent_games=team_logs.get(team_id, []), standing=standings.get(team_id))
        for team_id, team in teams.items()
    ]
    teams_payload.sort(key=lambda item: item.get("name") or "")

    if not games_payload:
        status = "sin_partidos"
    elif not players_payload:
        status = "sin_jugadores"
        warnings.append("No hay jugadores activos con datos para la jornada.")
    else:
        status = "ok"

    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at_utc": now.isoformat(),
        "generated_by": GENERATED_BY,
        "date": jornada_day.isoformat(),
        "requested_date": day.isoformat(),
        "timezone": "America/New_York",
        "season": season,
        "status": status,
        "jornada_status": jornada_status,
        "source": {
            "supabase": "games, players, player_game_stats, player_season_stats, injury_snapshots, standings",
            "nba_api": "PlayerIndex" if nba_players else None,
            "odds": "ESPN scoreboard/summary" if odds else None,
        },
        "games": games_payload,
        "injuries": injuries_section,
        "standings": {
            "status": standings_status,
            "snapshot_date": standings_latest,
            "teams": standings_count,
        },
        "players": players_payload,
        "teams": teams_payload,
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# Escritura y validación
# ---------------------------------------------------------------------------


def write_outputs(data: dict[str, Any], *, profiles: dict[str, dict[str, Any]] | None = None, dry_run: bool = False) -> None:
    summary = build_summary(data)
    if dry_run:
        LOGGER.info(
            "Dry-run: fecha=%s partidos=%s jugadores=%s lesiones=%s equipos=%s",
            data["date"],
            len(data["games"]),
            len(data["players"]),
            len(data["injuries"]),
            len(data["teams"]),
        )
        return
    PUBLIC_DIR.mkdir(parents=True, exist_ok=True)
    data_tmp = DATA_PATH.with_suffix(".json.tmp")
    summary_tmp = SUMMARY_PATH.with_suffix(".txt.tmp")
    # allow_nan=False: un NaN/Infinity produciría un JSON inválido sin avisar.
    data_tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    summary_tmp.write_text(summary, encoding="utf-8")
    data_tmp.replace(DATA_PATH)
    summary_tmp.replace(SUMMARY_PATH)
    if profiles is not None:
        profiles_tmp = PROFILES_PATH.with_suffix(".json.tmp")
        profiles_tmp.write_text(
            json.dumps(profiles, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n",
            encoding="utf-8",
        )
        profiles_tmp.replace(PROFILES_PATH)


def validate_data(data: dict[str, Any], profiles: dict[str, dict[str, Any]] | None = None) -> list[str]:
    errors: list[str] = []
    if not data.get("generated_at_utc"):
        errors.append("Falta generated_at_utc")
    for game in data.get("games") or []:
        if not game.get("game_id") or not (game.get("away") or {}).get("abbreviation"):
            errors.append(f"Partido incompleto: {game.get('game_id')}")
    for player in data.get("players") or []:
        if not player.get("name") or not player.get("player_id"):
            errors.append(f"Jugador incompleto: {player.get('name')}")
            continue
        for log in player.get("last_15_games") or []:
            if "team" not in log:
                errors.append(f"Historial sin campo team: {player.get('name')} {log.get('game_id')}")
                break
    # Valores inválidos ("nan", "None", "", NaN) en cualquier parte de la fuente pública.
    for where, payload, include_empty in (("datos", data, False), ("perfiles", profiles, True)):
        if payload is None:
            continue
        for path in find_invalid_values(payload, limit=10, include_empty=include_empty):
            errors.append(f"Valor inválido en {where}: {path}")
    return errors


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Genera public/datos.json y public/resumen.txt para Claude")
    parser.add_argument("--date", help="Fecha de la jornada (YYYY-MM-DD). Por defecto hoy en hora del Este.")
    parser.add_argument("--season", help="Temporada (ej. 2026-27). Por defecto la actual.")
    parser.add_argument("--dry-run", action="store_true", help="No escribe archivos")
    parser.add_argument("--check-only", action="store_true", help="Solo comprueba conexión y fuentes")
    parser.add_argument("--no-summary-odds", action="store_true", help="No usar summary de ESPN como fallback")
    parser.add_argument("--offline", action="store_true", help="No consultar nba_api ni ESPN")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        day = resolve_date(args.date)
        client = SupabaseREST.from_env()
        if args.check_only:
            LOGGER.info(
                "Supabase OK: equipos=%s jugadores_activos=%s partidos_finalizados=%s",
                client.count("teams"),
                client.count("players", {"is_active": "eq.true"}),
                client.count("games", {"status": "eq.finished"}),
            )
            return 0
        data = generate(
            client,
            day,
            season_override=args.season,
            use_summary_fallback=not args.no_summary_odds,
            offline=args.offline,
        )
        # El perfil vive solo en jugadores_perfil.json: se construye primero y
        # solo se quita de datos.json lo que quedó íntegro en ese archivo.
        profiles = build_profile_index(data["players"])
        data["players"], profile_warnings = strip_redundant_profiles(data["players"], profiles)
        data["warnings"].extend(profile_warnings)
        errors = validate_data(data, profiles)
        if errors:
            for error in errors[:10]:
                LOGGER.error(error)
            return 1
        write_outputs(data, profiles=profiles, dry_run=args.dry_run)
        LOGGER.info(
            "Generado: fecha=%s (%s) partidos=%s jugadores=%s lesiones=%s equipos=%s avisos=%s",
            data["date"],
            data["jornada_status"],
            len(data["games"]),
            len(data["players"]),
            len(data["injuries"]),
            len(data["teams"]),
            len(data["warnings"]),
        )
        return 0
    except GenerationError as error:
        LOGGER.error("%s", error)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
