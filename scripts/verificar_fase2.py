#!/usr/bin/env python3
"""Verificación final de la Fase 2 contra Supabase y fuentes oficiales (solo lectura)."""
from __future__ import annotations

import sys
import warnings
from collections import defaultdict
from pathlib import Path

warnings.filterwarnings("ignore")

sys.path.insert(0, str(Path(__file__).resolve().parent))

from game_dates import game_date_peru, official_game_date_et  # noqa: E402
from ingestion_common import (  # noqa: E402
    PAGE_SIZE,
    create_supabase_client,
    load_environment,
)
from nba_api.stats.endpoints import (  # noqa: E402
    BoxScoreTraditionalV3,
    LeagueDashPlayerStats,
)
from nba_api.stats.library.http import NBAStatsHTTP  # noqa: E402


def fetch_all(client, table: str, columns: str = "*"):
    rows = []
    start = 0
    while True:
        response = (
            client.table(table).select(columns).order("id").range(start, start + PAGE_SIZE - 1).execute()
        )
        page = response.data or []
        rows.extend(page)
        if len(page) < PAGE_SIZE:
            break
        start += PAGE_SIZE
    return rows


def main() -> int:
    load_environment()
    client = create_supabase_client(require_service_role=False)

    teams = {t["id"]: t for t in fetch_all(client, "teams", "id,external_id,abbreviation")}
    players = {p["id"]: p for p in fetch_all(client, "players", "id,external_id,full_name,team_id,is_active")}
    games = fetch_all(client, "games", "id,external_id,game_date,start_time_utc,status,season,away_team_id,home_team_id,away_score,home_score")
    pgs = fetch_all(client, "player_game_stats", "game_id,player_id,team_id,season,points,rebounds,assists,steals,blocks,minutes,did_not_play")
    pss = [r for r in fetch_all(client, "player_season_stats", "player_id,team_id,season,season_type,games_played,points_per_game,rebounds_per_game,assists_per_game,steals_per_game,blocks_per_game,minutes_per_game") if r["season"] == "2026-27" and r["season_type"] == "Regular Season"]

    failures: list[str] = []

    # 1) game_date == fecha ET oficial (desde start_time_utc) y == gameDateEst del calendario oficial
    lg = NBAStatsHTTP().send_api_request("scheduleleaguev2", {"LeagueID": "00", "Season": "2026-27"}, timeout=30, raise_exception_on_error=True).get_dict()["leagueSchedule"]
    off = {str(g["gameId"]): g for gd in lg["gameDates"] for g in gd["games"]}
    bad_date = [g["external_id"] for g in games if str(g["game_date"])[:10] != str(off[g["external_id"]].get("gameDateEst"))[:10]]
    bad_rule = [g["external_id"] for g in games if str(g["game_date"])[:10] != official_game_date_et(g["start_time_utc"])]
    print(f"[1] games={len(games)} game_date!=gameDateEst={len(bad_date)} game_date!=ET(start_time)={len(bad_rule)}")
    print(f"    ejemplo 0022600443 game_date={next(str(g['game_date'])[:10] for g in games if g['external_id']=='0022600443')} Peru={game_date_peru(next(g['start_time_utc'] for g in games if g['external_id']=='0022600443'))}")
    if bad_date or bad_rule:
        failures.append("game_date")

    # 2) boxscores oficiales para la ventana 2026-12-25..28 (donde hubo fallback ESPN)
    stats_by_game = defaultdict(list)
    for s in pgs:
        stats_by_game[s["game_id"]].append(s)
    target = sorted([g for g in games if g["status"] == "finished" and str(g["game_date"])[:10] >= "2026-12-25"], key=lambda g: g["external_id"])
    bad_games = []
    for g in target:
        try:
            frame = BoxScoreTraditionalV3(game_id=g["external_id"], timeout=(10, 25)).player_stats.get_data_frame()
        except Exception as error:  # noqa: BLE001
            bad_games.append((g["external_id"], f"error {error}"))
            continue
        off_rows = {int(r["personId"]): r for _, r in frame.iterrows()}
        db_rows = stats_by_game[g["id"]]
        db = {players[s["player_id"]]["external_id"]: s for s in db_rows}
        problems = []
        if set(off_rows) != set(db):
            problems.append("jugadores distintos")
        for pid, r in off_rows.items():
            s = db.get(pid)
            if not s:
                continue
            def num(x):
                t = str(x).strip()
                return None if t in ("", "nan", "None") else int(float(x))
            if (int(r["teamId"]), num(r["points"]), num(r["reboundsTotal"]), num(r["assists"]), num(r["steals"]), num(r["blocks"])) != (
                teams[s["team_id"]]["external_id"], s["points"], s["rebounds"], s["assists"], s["steals"], s["blocks"]
            ):
                problems.append(f"stats {pid}")
        sums = defaultdict(int)
        for s in db_rows:
            if not s["did_not_play"] and s["points"] is not None:
                sums[s["team_id"]] += s["points"]
        if sums[g["away_team_id"]] != g["away_score"] or sums[g["home_team_id"]] != g["home_score"]:
            problems.append("marcador")
        if any(s["did_not_play"] and s["points"] is None for s in db_rows):
            problems.append("dnp_null")
        if problems:
            bad_games.append((g["external_id"], problems[:3]))
    print(f"[2] ventana 25-28 dic: partidos={len(target)} con_problemas={len(bad_games)} {bad_games[:5]}")
    if bad_games:
        failures.append("boxscores")

    # 3) player_season_stats vs LeagueDashPlayerStats PerGame oficial
    official = {int(r["PLAYER_ID"]): r for r in LeagueDashPlayerStats(season="2026-27", season_type_all_star="Regular Season", per_mode_detailed="PerGame", timeout=(10, 30)).get_normalized_dict()["LeagueDashPlayerStats"]}
    diffs = defaultdict(int)
    for r in pss:
        p = players[r["player_id"]]
        o = official.get(p["external_id"])
        if not o:
            diffs["no_oficial"] += 1
            continue
        def f(x):
            try:
                return float(x)
            except Exception:  # noqa: BLE001
                return None
        for field, key in (("points_per_game", "PTS"), ("rebounds_per_game", "REB"), ("assists_per_game", "AST"), ("steals_per_game", "STL"), ("blocks_per_game", "BLK"), ("minutes_per_game", "MIN")):
            a, b = f(r.get(field)), f(o.get(key))
            if a is not None and b is not None and abs(a - b) > 0.05:
                diffs[field] += 1
        if r["games_played"] != o["GP"]:
            diffs["games_played"] += 1
        if teams[r["team_id"]]["abbreviation"] != o.get("TEAM_ABBREVIATION"):
            diffs["team"] += 1
    print(f"[3] player_season_stats filas={len(pss)} oficial={len(official)} diferencias={dict(diffs)}")
    if diffs:
        failures.append("player_season_stats")

    # 4) integridad global en player_game_stats
    game_by_id = {g["id"]: g for g in games}
    bad_team = sum(1 for s in pgs if s["game_id"] in game_by_id and s["team_id"] not in (game_by_id[s["game_id"]]["away_team_id"], game_by_id[s["game_id"]]["home_team_id"]))
    dups = len(pgs) - len({(s["game_id"], s["player_id"]) for s in pgs})
    print(f"[4] player_game_stats filas={len(pgs)} team_fuera_partido={bad_team} duplicados={dups}")
    if bad_team or dups:
        failures.append("integridad")

    print("\nRESULTADO:", "TODO OK" if not failures else f"FALLOS: {failures}")
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
