// Verificación real contra Supabase del cruce partido↔jugador↔equipo.
// Usa el módulo real src/lib/game-stats.ts (no una reimplementación).
//
// Uso: node --experimental-strip-types scripts/verificar_relacion_partidos.mjs [external_ids...]
import { createClient } from "@supabase/supabase-js";
import { readFileSync } from "node:fs";
import { fileURLToPath, pathToFileURL } from "node:url";

const root = new URL("../", import.meta.url);
for (const line of readFileSync(new URL(".env.local", root), "utf8").split(/\r?\n/)) {
  const m = line.match(/^\s*([A-Z0-9_]+)\s*=\s*(.*)\s*$/);
  if (m && !process.env[m[1]]) process.env[m[1]] = m[2].replace(/^"|"$/g, "");
}

const supabase = createClient(
  process.env.NEXT_PUBLIC_SUPABASE_URL,
  process.env.SUPABASE_SERVICE_ROLE_KEY || process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY,
);

const { buildGamePlayerStats, verifyGameIntegrity } = await import(
  pathToFileURL(fileURLToPath(new URL("src/lib/game-stats.ts", root))).href
);

const PAGE = 1000;
async function fetchPaged(build) {
  const rows = [];
  let start = 0;
  while (true) {
    const { data, error } = await build().order("id").range(start, start + PAGE - 1);
    if (error) throw new Error(error.message);
    rows.push(...(data ?? []));
    if ((data ?? []).length < PAGE) break;
    start += PAGE;
  }
  return rows;
}

const [teams, games, players, stats] = await Promise.all([
  fetchPaged(() => supabase.from("teams").select("id,external_id,name,abbreviation,city,conference,division")),
  fetchPaged(() => supabase.from("games").select("id,external_id,season,game_date,start_time_utc,status,away_team_id,home_team_id,away_score,home_score")),
  fetchPaged(() => supabase.from("players").select("id,external_id,full_name,first_name,last_name,team_id,position,is_active")),
  fetchPaged(() => supabase.from("player_game_stats").select("game_id,player_id,team_id,season,points,rebounds,assists,steals,blocks,turnovers,minutes,did_not_play")),
]);

const teamsById = new Map(teams.map((t) => [t.id, t]));
const playersById = new Map(players.map((p) => [p.id, p]));
const { statsByGame, rejectedTeamMismatch, rejectedUnknownGame, rejectedDuplicates } =
  buildGamePlayerStats(games, stats, playersById, teamsById);

console.log(JSON.stringify({
  teams: teams.length,
  games: games.length,
  players: players.length,
  stats: stats.length,
  rejectedTeamMismatch,
  rejectedUnknownGame,
  rejectedDuplicates,
}));

const byExternal = new Map(games.map((g) => [g.external_id, g]));
const targets = process.argv.slice(2).length
  ? process.argv.slice(2)
  : ["0022600443", "0022600442", "0022600444", "0022600428", "0022600423", "0022600014"];

for (const ext of targets) {
  const g = byExternal.get(ext);
  if (!g) {
    console.log(ext, "NO EXISTE");
    continue;
  }
  const rows = statsByGame.get(g.id) ?? [];
  const check = verifyGameIntegrity(g, rows);
  const sumByTeam = {};
  for (const r of rows) {
    if (!r.did_not_play && r.points != null) sumByTeam[r.team_id] = (sumByTeam[r.team_id] ?? 0) + r.points;
  }
  const away = teamsById.get(g.away_team_id).abbreviation;
  const home = teamsById.get(g.home_team_id).abbreviation;
  const sumAway = sumByTeam[g.away_team_id] ?? 0;
  const sumHome = sumByTeam[g.home_team_id] ?? 0;
  console.log(JSON.stringify({
    ext,
    status: g.status,
    game_date: (g.game_date ?? "").slice(0, 10),
    oficial: `${away} ${g.away_score}-${g.home_score} ${home}`,
    suma_jugadores: `${sumAway}-${sumHome}`,
    partido_cuadra: sumAway === g.away_score && sumHome === g.home_score,
    filas: rows.length,
    jugadores_unicos: new Set(rows.map((r) => r.player_id)).size,
    equipos_en_stats: [...new Set(rows.map((r) => r.teamAbbreviation))].sort(),
    integridad_ok: check.ok,
    problemas: check.problems.slice(0, 3),
  }));
}

const det = byExternal.get("0022600443");
if (det) {
  console.log("\nDETALLE 0022600443 por equipo:");
  const rows = statsByGame.get(det.id) ?? [];
  for (const ab of ["DET", "CHI"]) {
    const names = rows.filter((r) => r.teamAbbreviation === ab).map((r) => `${r.playerName}(${r.points ?? "-"})`);
    console.log(ab, names.join(", "));
  }
}
