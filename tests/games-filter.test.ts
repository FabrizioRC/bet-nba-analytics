import assert from "node:assert/strict";
import test from "node:test";

import {
  filterCalendarGames,
  gameCalendarDatePeru,
  type CalendarGame,
} from "../src/lib/games-filter.ts";

const games: CalendarGame[] = [
  {
    // 2026-12-27 20:00 Peru (01:00Z del 28). Día oficial ET: 27.
    season: "2026-27",
    status: "finished",
    home_team_id: "chi",
    away_team_id: "det",
    game_date: "2026-12-27T00:00:00+00:00",
    start_time_utc: "2026-12-28T01:00:00+00:00",
  },
  {
    // 2026-12-27 23:30 Peru (04:30Z del 28). Día oficial ET: 27.
    season: "2026-27",
    status: "finished",
    home_team_id: "gsw",
    away_team_id: "lal",
    game_date: "2026-12-27T00:00:00+00:00",
    start_time_utc: "2026-12-28T04:30:00+00:00",
  },
  {
    // 2026-12-28 00:30 Peru (05:30Z del 28). Día oficial ET: 28.
    season: "2026-27",
    status: "scheduled",
    home_team_id: "chi",
    away_team_id: "lal",
    game_date: "2026-12-28T00:00:00+00:00",
    start_time_utc: "2026-12-28T05:30:00+00:00",
  },
  {
    // Partido programado SIN start_time_utc: se usa game_date como calendario.
    season: "2026-27",
    status: "scheduled",
    home_team_id: "det",
    away_team_id: "gsw",
    game_date: "2026-12-29T00:00:00+00:00",
    start_time_utc: null,
  },
];

test("gameCalendarDatePeru: deriva la fecha desde start_time_utc en America/Lima", () => {
  assert.equal(gameCalendarDatePeru(games[0]), "2026-12-27");
  assert.equal(gameCalendarDatePeru(games[1]), "2026-12-27");
  assert.equal(gameCalendarDatePeru(games[2]), "2026-12-28");
});

test("gameCalendarDatePeru: sin instante usa game_date (no resta un día)", () => {
  assert.equal(gameCalendarDatePeru(games[3]), "2026-12-29");
});

test("filtro de fecha 27: incluye los partidos de la noche del 27 en Perú", () => {
  const result = filterCalendarGames(games, {
    season: "2026-27",
    date: "2026-12-27",
  });
  assert.deepEqual(
    result.map((game) => game.away_team_id),
    ["det", "lal"],
  );
});

test("filtro de fecha 28: NO incluye los partidos que en Perú siguen siendo 27", () => {
  const result = filterCalendarGames(games, { date: "2026-12-28" });
  assert.deepEqual(
    result.map((game) => game.home_team_id),
    ["chi"],
  );
});

test("filtros combinados: temporada, equipo, estado y fecha", () => {
  const result = filterCalendarGames(games, {
    season: "2026-27",
    team: "chi",
    status: "scheduled",
    date: "2026-12-28",
  });
  assert.equal(result.length, 1);
  assert.equal(result[0].home_team_id, "chi");
  assert.equal(result[0].away_team_id, "lal");
});

test("sin filtro de fecha devuelve todos los del equipo", () => {
  const result = filterCalendarGames(games, { team: "chi" });
  assert.equal(result.length, 2);
});