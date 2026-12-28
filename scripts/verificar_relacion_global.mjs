// Verificación global (todos los partidos con stats) del cruce
// partido↔jugador↔equipo usando el módulo real src/lib/game-stats.ts.
//
// Uso: node --experimental-strip-types scripts/verificar_relacion_global.mjs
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

const byExternal = new Map(games.map((g) => [g.external_id, g]));

const COUNTING_PREFIXES = ["002", "004", "006"];
let okGames = 0;
let badGames = [];
let noStatsFinished = 0;
let preseasonIntegrityOk = 0;
for (const g of games) {
  const rows = statsByGame.get(g.id) ?? [];
  if (rows.length === 0) {
    if (g.status === "finished") noStatsFinished += 1;
    continue;
  }
  const check = verifyGameIntegrity(g, rows);
  const isCounting = COUNTING_PREFIXES.some((p) => String(g.external_id).startsWith(p));
  const uniquePlayers = rows.length === new Set(rows.map((r) => r.player_id)).size;
  if (!isCounting) {
    // Pretemporada/All-Star: integridad jugador-equipo sí; no se compara marcador.
    if (check.ok && uniquePlayers && g.status === "finished") preseasonIntegrityOk += 1;
    else badGames.push({ ext: g.external_id, status: g.status, filas: rows.length, problemas: check.problems.slice(0, 3) });
    continue;
  }
  const sumByTeam = {};
  for (const r of rows) {
    if (!r.did_not_play && r.points != null) sumByTeam[r.team_id] = (sumByTeam[r.team_id] ?? 0) + r.points;
  }
  const matches =
    check.ok &&
    uniquePlayers &&
    g.status === "finished"
      ? (sumByTeam[g.away_team_id] ?? 0) === g.away_score && (sumByTeam[g.home_team_id] ?? 0) === g.home_score
      : check.ok;
  if (matches) okGames += 1;
  else badGames.push({ ext: g.external_id, status: g.status, filas: rows.length, problemas: check.problems.slice(0, 3) });
}

console.log(
  JSON.stringify(
    {
      partidos_con_stats: statsByGame.size,
      temporada_regular_ok: okGames,
      pretemporada_integridad_ok: preseasonIntegrityOk,
      partidos_con_problemas: badGames.length,
      partidos_finalizados_sin_stats: noStatsFinished,
      rechazos_team_fuera_partido: rejectedTeamMismatch,
      rechazos_game_inexistente: rejectedUnknownGame,
      rechazos_duplicados: rejectedDuplicates,
      ejemplos_problemas: badGames.slice(0, 10),
    },
    null,
    2,
  ),
);

if (badGames.length > 0) process.exitCode = 1;
void byExternal;
