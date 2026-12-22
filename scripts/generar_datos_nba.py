#!/usr/bin/env python3

from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from nba_api.stats.endpoints import LeagueDashPlayerStats, ScoreboardV3
from requests.exceptions import RequestException


ROOT_DIR = Path(__file__).resolve().parents[1]
PUBLIC_DIR = ROOT_DIR / "public"
DATA_PATH = PUBLIC_DIR / "datos.json"
SUMMARY_PATH = PUBLIC_DIR / "resumen.txt"

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
LOGGER = logging.getLogger("bet-nba")


def current_season(date: datetime) -> str:
    if date.month >= 10:
        return f"{date.year}-{str(date.year + 1)[-2:]}"
    return f"{date.year - 1}-{str(date.year)[-2:]}"


def number_or_none(value: Any) -> float | None:
    if value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return round(number, 2)


def integer_or_none(value: Any) -> int | None:
    number = number_or_none(value)
    return int(number) if number is not None else None


def retry_request(action: Any, label: str) -> Any:
    for attempt in range(3):
        try:
            return action()
        except RequestException as error:
            if attempt == 2:
                raise
            LOGGER.warning(
                "%s falló (intento %s/3): %s",
                label,
                attempt + 1,
                error,
            )
            time.sleep(2**attempt)
    raise RuntimeError(f"No se pudo completar {label}")


def fetch_scoreboard(date: datetime) -> tuple[Any, Any]:
    def request() -> tuple[Any, Any]:
        endpoint = ScoreboardV3(
            game_date=date.date().isoformat(),
            timeout=60,
        )
        return (
            endpoint.game_header.get_data_frame(),
            endpoint.line_score.get_data_frame(),
        )

    return retry_request(request, f"ScoreboardV3 {date.date().isoformat()}")


def team_lookup(
    line_score: Any,
) -> tuple[dict[int, dict[str, Any]], dict[str, dict[str, Any]]]:
    teams_by_id: dict[int, dict[str, Any]] = {}
    teams_by_abbreviation: dict[str, dict[str, Any]] = {}
    for row in line_score.to_dict("records"):
        team_id = int(row["teamId"])
        city = str(row.get("teamCity") or "").strip()
        nickname = str(row.get("teamName") or "").strip()
        abbreviation = str(row.get("teamTricode") or "").strip()
        team = {
            "team_id": team_id,
            "name": f"{city} {nickname}".strip(),
            "abbreviation": abbreviation,
        }
        teams_by_id[team_id] = team
        teams_by_abbreviation[abbreviation] = team
    return teams_by_id, teams_by_abbreviation


def team_ids_from_scoreboard(line_score: Any) -> set[int]:
    ids: set[int] = set()
    for row in line_score.to_dict("records"):
        ids.add(int(row["teamId"]))
    return ids


def build_games(
    game_header: Any,
    line_score: Any,
    date: datetime,
    yesterday_team_ids: set[int],
) -> tuple[list[dict[str, Any]], dict[int, dict[str, Any]]]:
    teams_by_id, teams_by_abbreviation = team_lookup(line_score)
    games: list[dict[str, Any]] = []

    for row in game_header.to_dict("records"):
        game_code = str(row["gameCode"]).split("/")[-1]
        away_abbreviation = game_code[:3]
        home_abbreviation = game_code[3:6]
        home = teams_by_abbreviation.get(home_abbreviation)
        away = teams_by_abbreviation.get(away_abbreviation)
        if home is None or away is None:
            raise RuntimeError(
                f"No se encontraron datos de equipo para el partido {row['gameId']}"
            )

        games.append(
            {
                "game_id": str(row["gameId"]),
                "date": date.date().isoformat(),
                "status": str(row.get("gameStatusText") or "Sin estado"),
                "start_time": str(row.get("gameEt") or ""),
                "away": {**away, "home": False},
                "home": {**home, "home": True},
                "context": {
                    "spread": None,
                    "total": None,
                    "back_to_back": {
                        "away": away["team_id"] in yesterday_team_ids,
                        "home": home["team_id"] in yesterday_team_ids,
                    },
                    "odds_source": "no_disponible",
                },
            }
        )

    return games, teams_by_id


def fetch_player_stats(season: str, last_n_games: int) -> dict[int, dict[str, Any]]:
    def request() -> dict[int, dict[str, Any]]:
        endpoint = LeagueDashPlayerStats(
            season=season,
            season_type_all_star="Regular Season",
            per_mode_detailed="PerGame",
            last_n_games=str(last_n_games),
            timeout=60,
        )
        frames = endpoint.get_data_frames()
        if not frames:
            raise RuntimeError(
                "LeagueDashPlayerStats no devolvió datos "
                f"para last_n_games={last_n_games}"
            )
        return {
            int(row["PLAYER_ID"]): row
            for row in frames[0].to_dict("records")
        }

    return retry_request(
        request,
        f"LeagueDashPlayerStats last_n_games={last_n_games}",
    )


def performance(row: dict[str, Any] | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {
        "games": integer_or_none(row.get("GP")),
        "minutes": number_or_none(row.get("MIN")),
        "points": number_or_none(row.get("PTS")),
        "rebounds": number_or_none(row.get("REB")),
        "assists": number_or_none(row.get("AST")),
    }


def build_players(
    games: list[dict[str, Any]],
    season_stats: dict[int, dict[str, Any]],
    last5_stats: dict[int, dict[str, Any]],
    last10_stats: dict[int, dict[str, Any]],
) -> list[dict[str, Any]]:
    game_by_team: dict[int, tuple[dict[str, Any], dict[str, Any]]] = {}
    for game in games:
        game_by_team[game["away"]["team_id"]] = (game, game["home"])
        game_by_team[game["home"]["team_id"]] = (game, game["away"])

    players: list[dict[str, Any]] = []
    for player_id, season_row in season_stats.items():
        team_id = int(season_row["TEAM_ID"])
        matchup = game_by_team.get(team_id)
        if matchup is None:
            continue

        game, opponent = matchup
        team = game["away"] if game["away"]["team_id"] == team_id else game["home"]
        players.append(
            {
                "player_id": player_id,
                "name": str(season_row["PLAYER_NAME"]),
                "team": {
                    "team_id": team_id,
                    "name": team["name"],
                    "abbreviation": team["abbreviation"],
                },
                "opponent": {
                    "team_id": opponent["team_id"],
                    "name": opponent["name"],
                    "abbreviation": opponent["abbreviation"],
                },
                "home": bool(team["home"]),
                "game_id": game["game_id"],
                "availability": {
                    "status": "unknown",
                    "starter": None,
                    "source": "nba_api",
                    "note": "Lesiones y titularidad no están disponibles en nba_api",
                },
                "performance": {
                    "season": performance(season_row),
                    "last_5": performance(last5_stats.get(player_id)),
                    "last_10": performance(last10_stats.get(player_id)),
                },
            }
        )

    players.sort(key=lambda player: (player["team"]["name"], player["name"]))
    return players


def build_summary(data: dict[str, Any]) -> str:
    lines = [
        "BET NBA Analytics - Resumen para Claude",
        f"Fecha: {data['date'] or 'sin fecha'}",
        f"Estado: {data['status']}",
        f"Partidos: {len(data['games'])}",
        f"Jugadores: {len(data['players'])}",
        "",
    ]

    if not data["games"]:
        lines.append("No hay partidos disponibles para la fecha.")
        return "\n".join(lines) + "\n"

    for game in data["games"]:
        lines.append(
            f"{game['away']['abbreviation']} @ "
            f"{game['home']['abbreviation']} - {game['status']}"
        )

    lines.append("")
    for player in data["players"]:
        season = player["performance"]["season"] or {}
        last5 = player["performance"]["last_5"] or {}
        last10 = player["performance"]["last_10"] or {}
        localia = "local" if player["home"] else "visitante"
        lines.append(
            f"{player['name']} | {player['team']['abbreviation']} vs "
            f"{player['opponent']['abbreviation']} ({localia}) | "
            f"5J PTS/REB/AST {last5.get('points')}/{last5.get('rebounds')}/"
            f"{last5.get('assists')} | 10J "
            f"{last10.get('points')}/{last10.get('rebounds')}/"
            f"{last10.get('assists')} | Temporada "
            f"{season.get('points')}/{season.get('rebounds')}/"
            f"{season.get('assists')}"
        )

    return "\n".join(lines) + "\n"


def write_outputs(data: dict[str, Any]) -> None:
    PUBLIC_DIR.mkdir(parents=True, exist_ok=True)
    data_tmp = DATA_PATH.with_suffix(".json.tmp")
    summary_tmp = SUMMARY_PATH.with_suffix(".txt.tmp")
    data_tmp.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    summary_tmp.write_text(build_summary(data), encoding="utf-8")
    data_tmp.replace(DATA_PATH)
    summary_tmp.replace(SUMMARY_PATH)


def main() -> None:
    now = datetime.now(timezone.utc)
    season = current_season(now)
    yesterday = now - timedelta(days=1)

    LOGGER.info("Descargando partidos de %s", now.date().isoformat())
    today_header, today_lines = fetch_scoreboard(now)
    _, yesterday_lines = fetch_scoreboard(yesterday)
    yesterday_team_ids = team_ids_from_scoreboard(yesterday_lines)

    games, _ = build_games(
        today_header,
        today_lines,
        now,
        yesterday_team_ids,
    )

    if not games:
        data = {
            "schema_version": "1.0",
            "generated_at_utc": now.isoformat(),
            "date": now.date().isoformat(),
            "status": "sin_partidos",
            "source": "nba_api",
            "games": [],
            "players": [],
            "warnings": ["No hay partidos programados para la fecha."],
        }
        write_outputs(data)
        LOGGER.info("No hay partidos para la fecha")
        return

    LOGGER.info("Descargando estadísticas de temporada y últimos partidos")
    season_stats = fetch_player_stats(season, 0)
    last5_stats = fetch_player_stats(season, 5)
    last10_stats = fetch_player_stats(season, 10)
    players = build_players(games, season_stats, last5_stats, last10_stats)

    data = {
        "schema_version": "1.0",
        "generated_at_utc": now.isoformat(),
        "date": now.date().isoformat(),
        "status": "ok" if players else "sin_jugadores",
        "source": "nba_api",
        "games": games,
        "players": players,
        "warnings": [
            "Lesiones y titularidad no están disponibles en nba_api.",
            "Spread y total no están disponibles en nba_api.",
        ],
    }
    write_outputs(data)
    LOGGER.info("Generados %s partidos y %s jugadores", len(games), len(players))


if __name__ == "__main__":
    main()
