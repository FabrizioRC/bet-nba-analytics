import assert from "node:assert/strict";
import test from "node:test";

import {
  buildStatsRanking,
  type StatsPlayerRef,
  type StatsSeasonRow,
  type StatsTeamRef,
} from "../src/lib/statistics-filter.ts";

const teams: StatsTeamRef[] = [
  { id: "bos", name: "Boston Celtics", abbreviation: "BOS" },
  { id: "bkn", name: "Brooklyn Nets", abbreviation: "BKN" },
  { id: "nop", name: "New Orleans Pelicans", abbreviation: "NOP" },
  { id: "den", name: "Denver Nuggets", abbreviation: "DEN" },
];

const players: StatsPlayerRef[] = [
  // Traspasado: actualmente en BOS, pero jugó parte de la temporada en BKN
  { id: "p1", full_name: "Jugador Traspasado", team_id: "bos" },
  { id: "p2", full_name: "Jayson Tatum", team_id: "bos" },
  { id: "p3", full_name: "Jugador Nets", team_id: "bkn" },
  { id: "p4", full_name: "Jugador Pelicans", team_id: "nop" },
];

function row(
  player_id: string,
  team_id: string,
  games: number,
  ppg: number,
  season = "2026-27",
  season_type = "Regular Season",
): StatsSeasonRow {
  return {
    player_id,
    team_id,
    season,
    season_type,
    games_played: games,
    points_per_game: ppg,
    rebounds_per_game: 5,
    assists_per_game: 4,
    steals_per_game: 1,
    blocks_per_game: 0.5,
    minutes_per_game: 30,
  };
}

const seasonStats: StatsSeasonRow[] = [
  row("p1", "bkn", 10, 12),
  row("p1", "bos", 20, 18),
  row("p2", "bos", 25, 28),
  row("p3", "bkn", 22, 22),
  row("p4", "nop", 18, 19),
  row("p2", "bos", 3, 5, "2025-26"),
  row("p2", "bos", 1, 99, "2026-27", "Preseason"),
];

test("filtro Boston Celtics solo muestra filas de ese equipo (por row.team_id)", () => {
  const rows = buildStatsRanking(seasonStats, players, teams, {
    season: "2026-27",
    team: "bos",
    search: "",
    metric: "points_per_game",
  });
  assert.deepEqual(
    rows.map((item) => [item.player.full_name, item.team?.abbreviation, item.row.points_per_game]),
    [
      ["Jayson Tatum", "BOS", 28],
      ["Jugador Traspasado", "BOS", 18],
    ],
  );
  // Ningún equipo distinto de BOS
  assert.equal(rows.every((item) => item.team?.id === "bos"), true);
});

test("filtro Todos: un jugador traspasado aparece una vez con su equipo actual", () => {
  const rows = buildStatsRanking(seasonStats, players, teams, {
    season: "2026-27",
    team: "all",
    search: "",
    metric: "points_per_game",
  });
  const ids = rows.map((item) => item.row.player_id);
  assert.equal(new Set(ids).size, ids.length);
  const traded = rows.find((item) => item.row.player_id === "p1");
  assert.equal(traded?.team?.abbreviation, "BOS");
  assert.equal(traded?.row.points_per_game, 18);
});

test("filtro Brooklyn Nets muestra la fila de BKN del traspasado", () => {
  const rows = buildStatsRanking(seasonStats, players, teams, {
    season: "2026-27",
    team: "bkn",
    search: "",
    metric: "points_per_game",
  });
  assert.equal(rows.every((item) => item.team?.abbreviation === "BKN"), true);
  const traded = rows.find((item) => item.row.player_id === "p1");
  assert.equal(traded?.row.points_per_game, 12);
});

test("filtros combinados: temporada + equipo + jugador", () => {
  const rows = buildStatsRanking(seasonStats, players, teams, {
    season: "2026-27",
    team: "bos",
    search: "tatum",
    metric: "points_per_game",
  });
  assert.equal(rows.length, 1);
  assert.equal(rows[0].player.full_name, "Jayson Tatum");
});

test("excluye pretemporada y temporadas distintas", () => {
  const rows = buildStatsRanking(seasonStats, players, teams, {
    season: "2026-27",
    team: "all",
    search: "tatum",
    metric: "points_per_game",
  });
  assert.equal(rows.length, 1);
  assert.equal(rows[0].row.season_type, "Regular Season");
  assert.equal(rows[0].row.points_per_game, 28);
});

test("ranking ordenado por la métrica seleccionada de forma descendente", () => {
  const byRebounds = buildStatsRanking(
    seasonStats.map((r, i) => ({ ...r, rebounds_per_game: i })),
    players,
    teams,
    { season: "2026-27", team: "all", search: "", metric: "rebounds_per_game" },
  );
  const values = byRebounds.map((item) => item.row.rebounds_per_game ?? -Infinity);
  assert.deepEqual(values, [...values].sort((a, b) => b - a));
});