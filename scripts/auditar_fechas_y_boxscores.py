#!/usr/bin/env python3
"""Auditoría global solo lectura: fechas ET/Perú + separación local/visitante.

Verifica contra Supabase (sin escribir nada):
1. Todas las fechas `games.game_date` == fecha ET oficial derivada de `start_time_utc`.
2. Todos los partidos con stats: cada fila de `player_game_stats` tiene team_id
   == home_team_id o away_team_id del partido; sin jugadores duplicados por partido;
   nombres resueltos (activos o históricos).
3. Todos los partidos tienen jugadores de ambos equipos cuando hay stats.
"""
from __future__ import annotations

import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from game_dates import game_date_peru, official_game_date_et  # noqa: E402
from ingestion_common import create_supabase_client, load_environment  # noqa: E402


def fetch_all(client, table, columns="*"):
    rows = []
    start = 0
    while True:
        resp = client.table(table).select(columns).order("id").range(start, start + 999).execute()
        page = resp.data or []
        rows.extend(page)
        if len(page) < 1000:
            break
        start += 1000
    return rows


def main() -> int:
    load_environment()
    client = create_supabase_client(require_service_role=True)

    games = fetch_all(client, "games", "id,external_id,season,game_date,start_time_utc,status,away_team_id,home_team_id")
    players = fetch_all(client, "players", "id,external_id,full_name,team_id,is_active")
    teams = fetch_all(client, "teams", "id,external_id,name,abbreviation")
    stats = fetch_all(client, "player_game_stats", "game_id,player_id,team_id,season,points,rebounds,assists,steals,blocks,minutes,did_not_play")

    problems: list[str] = []

    # 1. Fechas
    games_by_id = {str(g["id"]): g for g in games}
    bad_et = []
    bad_pe = []
    no_start = 0
    for g in games:
        st = g.get("start_time_utc")
        if not st:
            no_start += 1
            continue
        et = official_game_date_et(str(st))
        pe = game_date_peru(str(st))
        gd = str(g.get("game_date") or "")[:10]
        if gd != et:
            bad_et.append((g["external_id"], gd, et, str(st)[:16]))
        if gd != pe:
            bad_pe.append((g["external_id"], gd, pe, str(st)[:16]))
    print(f"[fechas] total={len(games)} sin_start={no_start} bad_et={len(bad_et)} bad_pe={len(bad_pe)}")
    if bad_et:
        problems.append(f"fechas game_date != ET: {len(bad_et)} (ej {bad_et[:3]})")
        for x in bad_et[:10]:
            print("   ET_BAD", x)
    if bad_pe:
        # No es siempre un error: un partido de 20:00 ET sigue el mismo dia
        # en Peru; las diferencias ET<->PE solo son informativas.
        print("   (ET<>PE info)", len(bad_pe), "ej", bad_pe[:3])

    # 2. Separación de boxscores
    players_by_id = {str(p["id"]): p for p in players}
    stats_by_game: dict[str, list[dict]] = defaultdict(list)
    for s in stats:
        stats_by_game[str(s["game_id"])].append(s)

    games_with_stats = 0
    bad_team_id = 0
    dup_pairs = 0
    unknown_game = 0
    missing_team_side = 0
    unknown_player_name = 0
    home_only = 0
    away_only = 0
    zero = 0
    for game_id, rows in stats_by_game.items():
        game = games_by_id.get(game_id)
        if game is None:
            unknown_game += len(rows)
            continue
        games_with_stats += 1
        seen = set()
        home_id = str(game["home_team_id"])
        away_id = str(game["away_team_id"])
        sides = {"home": 0, "away": 0}
        for row in rows:
            tid = str(row["team_id"])
            if tid != home_id and tid != away_id:
                bad_team_id += 1
            else:
                sides["home" if tid == home_id else "away"] += 1
            key = (game_id, str(row["player_id"]))
            if key in seen:
                dup_pairs += 1
            seen.add(key)
            name = players_by_id.get(str(row["player_id"]), {}).get("full_name")
            if not name:
                unknown_player_name += 1
        if sides["home"] == 0 and sides["away"] > 0:
            away_only += 1
        elif sides["away"] == 0 and sides["home"] > 0:
            home_only += 1
        elif sides["home"] == 0 and sides["away"] == 0:
            zero += 1

    print(
        f"[boxscores] partidos_con_stats={games_with_stats} filas={len(stats)} "
        f"team_id_fuera={bad_team_id} duplicados={dup_pairs} game_desconocido={unknown_game} "
        f"jugador_sin_nombre={unknown_player_name} home_only={home_only} away_only={away_only} zero={zero}"
    )
    if bad_team_id:
        problems.append(f"filas stats con team_id fuera del partido: {bad_team_id}")
    if dup_pairs:
        problems.append(f"jugadores duplicados en un partido: {dup_pairs}")
    if unknown_game:
        problems.append(f"stats con game_id desconocido: {unknown_game}")
    if unknown_player_name:
        problems.append(f"stats con jugador sin nombre: {unknown_player_name}")

    # 3. Integridad jugadores/equipos
    team_ids = {str(t["id"]) for t in teams}
    bad_player_team = sum(1 for p in players if p.get("team_id") and str(p["team_id"]) not in team_ids)
    print(f"[integridad] players={len(players)} activos={sum(1 for p in players if p.get('is_active'))} "
          f"teams={len(teams)} players_con_team_inexistente={bad_player_team}")
    if bad_player_team:
        problems.append(f"jugadores con team_id inexistente: {bad_player_team}")

    if problems:
        print("PROBLEMAS:")
        for p in problems:
            print(" -", p)
        return 1
    print("OK: auditoria sin problemas")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())