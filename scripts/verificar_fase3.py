#!/usr/bin/env python3
"""Verificación Fase 3 (solo lectura): boxscores por equipo + catálogo activo."""
from __future__ import annotations

import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from ingestion_common import (  # noqa: E402
    PAGE_SIZE,
    create_supabase_client,
    load_environment,
)


def fetch_all(client, table: str, columns: str = "*"):
    rows = []
    start = 0
    while True:
        page = (
            client.table(table).select(columns).order("id").range(start, start + PAGE_SIZE - 1).execute().data
            or []
        )
        rows.extend(page)
        if len(page) < PAGE_SIZE:
            break
        start += PAGE_SIZE
    return rows


def main() -> int:
    load_environment()
    client = create_supabase_client(require_service_role=False)

    teams = {t["id"]: t for t in fetch_all(client, "teams", "id,external_id,name,abbreviation")}
    players_all = fetch_all(client, "players", "id,full_name,team_id,is_active")
    players = {p["id"]: p for p in players_all}
    games = fetch_all(client, "games", "id,external_id,game_date,status,away_team_id,home_team_id,away_score,home_score")
    pgs = fetch_all(client, "player_game_stats", "game_id,player_id,team_id,points,rebounds,assists,steals,blocks,minutes,did_not_play,season")

    by_game = defaultdict(list)
    for s in pgs:
        by_game[s["game_id"]].append(s)

    # 1) Catálogo: activos vs históricos conservados en Supabase
    active = [p for p in players_all if p["is_active"]]
    inactive = [p for p in players_all if not p["is_active"]]
    inactive_with_stats = {s["player_id"] for s in pgs if s["player_id"] in {p["id"] for p in inactive}}
    print(f"[catálogo] total players={len(players_all)} activos={len(active)} históricos={len(inactive)}")
    print(f"[catálogo] históricos con filas en player_game_stats conservadas: {len(inactive_with_stats)}")
    active_with_team = sum(1 for p in active if p["team_id"])
    print(f"[catálogo] activos con equipo asignado: {active_with_team}/{len(active)}")

    # 2) Separación local/visitante en TODOS los partidos finalizados con stats
    finished = [g for g in games if g["status"] == "finished"]
    problems: list[tuple[str, str]] = []
    checked = 0
    for g in finished:
        rows = by_game.get(g["id"], [])
        if not rows:
            continue
        checked += 1
        home_rows = []
        away_rows = []
        seen = set()
        for s in rows:
            if s["team_id"] not in (g["home_team_id"], g["away_team_id"]):
                problems.append((g["external_id"], f"team fuera del partido {s['team_id']}"))
                continue
            if s["player_id"] in seen:
                problems.append((g["external_id"], f"jugador duplicado {s['player_id']}"))
                continue
            seen.add(s["player_id"])
            (home_rows if s["team_id"] == g["home_team_id"] else away_rows).append(s)
        home_ids = {s["player_id"] for s in home_rows}
        away_ids = {s["player_id"] for s in away_rows}
        if home_ids & away_ids:
            problems.append((g["external_id"], "jugador en ambos equipos"))
        # ningún jugador puede quedar fuera (si team válido)
    print(f"[boxscores] partidos finished con stats={checked} problemas={len(problems)} {problems[:5]}")

    # 3) Validación partidos ejemplo (local/visitante)
    examples = {
        "DET@CHI": lambda g: {g["away_team_id"], g["home_team_id"]} == {
            next(t["id"] for t in teams.values() if t["abbreviation"] == "DET"),
            next(t["id"] for t in teams.values() if t["abbreviation"] == "CHI"),
        },
        "OKC@HOU": lambda g: {g["away_team_id"], g["home_team_id"]} == {
            next(t["id"] for t in teams.values() if t["abbreviation"] == "OKC"),
            next(t["id"] for t in teams.values() if t["abbreviation"] == "HOU"),
        },
        "PHX@DAL": lambda g: {g["away_team_id"], g["home_team_id"]} == {
            next(t["id"] for t in teams.values() if t["abbreviation"] == "PHX"),
            next(t["id"] for t in teams.values() if t["abbreviation"] == "DAL"),
        },
    }
    for label, predicate in examples.items():
        match = sorted([g for g in finished if predicate(g)], key=lambda g: g["game_date"], reverse=True)
        if not match:
            print(f"[ejemplo {label}] sin partido")
            continue
        g = match[0]
        rows = by_game.get(g["id"], [])
        home = [labels for labels in rows if labels["team_id"] == g["home_team_id"]]
        away = [labels for labels in rows if labels["team_id"] == g["away_team_id"]]
        print(
            f"[ejemplo {label}] {g['external_id']} {teams[g['away_team_id']]['abbreviation']} {g['away_score']}-{g['home_score']} {teams[g['home_team_id']]['abbreviation']}"
            f" | local({teams[g['home_team_id']]['abbreviation']})={len(home)} visita({teams[g['away_team_id']]['abbreviation']})={len(away)}"
            f" | mezcla={len({s['player_id'] for s in home} & {s['player_id'] for s in away})}"
            f" | dup={len(home) - len({s['player_id'] for s in home}) + len(away) - len({s['player_id'] for s in away})}"
        )
        # Jugadores históricos conservados en el boxscore
        hist = [s for s in rows if not players[s["player_id"]]["is_active"]]
        if hist:
            print(f"    jugadores históricos en boxscore: {len(hist)}")

    return 0 if not problems else 1


if __name__ == "__main__":
    raise SystemExit(main())
