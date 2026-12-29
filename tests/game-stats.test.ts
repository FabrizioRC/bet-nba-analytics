import assert from "node:assert/strict";
import test from "node:test";

import {
  buildGamePlayerStats,
  groupResolvedGameStatsByTeam,
  isResultTeamOfGame,
  selectGamePlayerStats,
  splitGameStatsByTeam,
  teamBoxscoreTotals,
  verifyGameIntegrity,
  type GamePlayerStatInput,
  type PlayerIdentity,
  type TeamIdentity,
} from "../src/lib/game-stats.ts";

const teams = new Map<string, TeamIdentity>([
  ["det", { id: "det", name: "Detroit Pistons", abbreviation: "DET" }],
  ["chi", { id: "chi", name: "Chicago Bulls", abbreviation: "CHI" }],
  ["lal", { id: "lal", name: "Los Angeles Lakers", abbreviation: "LAL" }],
  ["gsw", { id: "gsw", name: "Golden State Warriors", abbreviation: "GSW" }],
]);

const players = new Map<string, PlayerIdentity>([
  // Jugador traspasado: SU EQUIPO ACTUAL es LAL, pero en el partido jugó con CHI.
  ["hield", { id: "hield", full_name: "Buddy Hield", team_id: "lal" }],
  ["claxton", { id: "claxton", full_name: "Nic Claxton", team_id: "chi" }],
  ["giddey", { id: "giddey", full_name: "Josh Giddey", team_id: "chi" }],
  ["robinson", { id: "robinson", full_name: "Duncan Robinson", team_id: "det" }],
  // Jugador inactivo (fuera de la plantilla actual), aún así debe resolverse el nombre.
  ["huerter", { id: "huerter", full_name: "Kevin Huerter", team_id: null }],
  ["other", { id: "other", full_name: "Jugador De Otro Equipo", team_id: "gsw" }],
]);

const game = {
  id: "game-443",
  away_team_id: "det",
  home_team_id: "chi",
};

function stat(
  overrides: Partial<GamePlayerStatInput> & Pick<GamePlayerStatInput, "player_id" | "team_id">,
): GamePlayerStatInput {
  return {
    game_id: game.id,
    points: 10,
    rebounds: 5,
    assists: 3,
    steals: 1,
    blocks: 0,
    turnovers: 2,
    minutes: 30,
    did_not_play: false,
    ...overrides,
  };
}

test("isResultTeamOfGame: solo local o visitante", () => {
  assert.equal(isResultTeamOfGame("det", game), true);
  assert.equal(isResultTeamOfGame("chi", game), true);
  assert.equal(isResultTeamOfGame("lal", game), false);
});

test("el equipo se toma del team_id del stat, nunca del equipo actual del jugador", () => {
  const rows: GamePlayerStatInput[] = [
    // Hield juega con CHI en este partido aunque su team_id actual sea LAL.
    stat({ player_id: "hield", team_id: "chi" }),
    stat({ player_id: "claxton", team_id: "chi" }),
    stat({ player_id: "robinson", team_id: "det" }),
    // Huerter no está activo (team_id null) pero debe resolver nombre y equipo.
    stat({ player_id: "huerter", team_id: "det" }),
  ];

  const result = selectGamePlayerStats(game, rows, players, teams);
  assert.equal(result.rows.length, 4);
  assert.equal(result.rejectedTeamMismatch, 0);

  const hield = result.rows.find((row) => row.player_id === "hield")!;
  assert.equal(hield.teamAbbreviation, "CHI");
  assert.equal(hield.teamName, "Chicago Bulls");
  assert.equal(hield.isHomeTeam, true, "CHI es local en este partido");

  const robinson = result.rows.find((row) => row.player_id === "robinson")!;
  assert.equal(robinson.teamAbbreviation, "DET");
  assert.equal(robinson.isHomeTeam, false, "DET es visitante");

  const huerter = result.rows.find((row) => row.player_id === "huerter")!;
  assert.equal(huerter.playerName, "Kevin Huerter");
  assert.equal(huerter.teamAbbreviation, "DET");
});

test("rechaza estadísticas de un equipo que no disputó el partido", () => {
  const rows: GamePlayerStatInput[] = [
    stat({ player_id: "giddey", team_id: "chi" }),
    // Invasor: jugador cuyo team_id es LAL (no juega este partido).
    stat({ player_id: "hield", team_id: "lal", points: 99 }),
    // Otro jugador de GSW.
    stat({ player_id: "other", team_id: "gsw" }),
  ];

  const result = selectGamePlayerStats(game, rows, players, teams);
  assert.equal(result.rows.length, 1);
  assert.equal(result.rows[0].player_id, "giddey");
  assert.equal(result.rejectedTeamMismatch, 2);
});

test("ignora estadísticas de otros partidos (game_id distinto)", () => {
  const rows: GamePlayerStatInput[] = [
    stat({ player_id: "giddey", team_id: "chi" }),
    stat({ player_id: "robinson", team_id: "det", game_id: "game-999" }),
  ];

  const result = selectGamePlayerStats(game, rows, players, teams);
  assert.equal(result.rows.length, 1);
  assert.equal(result.rejectedUnknownGame, 1);
});

test("no permite jugadores duplicados en el mismo partido", () => {
  const rows: GamePlayerStatInput[] = [
    stat({ player_id: "giddey", team_id: "chi", points: 11 }),
    stat({ player_id: "giddey", team_id: "chi", points: 11 }),
    stat({ player_id: "robinson", team_id: "det" }),
  ];

  const result = selectGamePlayerStats(game, rows, players, teams);
  assert.equal(result.rows.length, 2);
  assert.equal(result.rejectedDuplicates, 1);
  assert.deepEqual(
    result.rows.map((row) => row.player_id),
    ["giddey", "robinson"],
  );
});

test("buildGamePlayerStats agrupa por game_id y reporta rechazos", () => {
  const games = [game];
  const rows: GamePlayerStatInput[] = [
    stat({ player_id: "giddey", team_id: "chi" }),
    stat({ player_id: "robinson", team_id: "det" }),
    stat({ player_id: "hield", team_id: "lal" }),
    stat({ player_id: "other", team_id: "gsw", game_id: "game-otro" }),
  ];

  const result = buildGamePlayerStats(games, rows, players, teams);
  assert.equal(result.rejectedTeamMismatch, 1);
  assert.equal(result.rejectedUnknownGame, 1);
  assert.equal(result.rejectedDuplicates, 0);
  assert.equal(result.statsByGame.get("game-443")?.length, 2);
});

test("verifyGameIntegrity detecta filas incoherentes", () => {
  const good = selectGamePlayerStats(
    game,
    [stat({ player_id: "giddey", team_id: "chi" })],
    players,
    teams,
  ).rows;
  assert.equal(verifyGameIntegrity(game, good).ok, true);

  const bad = [
    {
      ...good[0],
      team_id: "lal",
    },
  ];
  const check = verifyGameIntegrity(game, bad);
  assert.equal(check.ok, false);
  assert.match(check.problems.join(" "), /no es local ni visitante/);
});

test("splitGameStatsByTeam separa local y visitante por team_id sin mezclar", () => {
  const rows: GamePlayerStatInput[] = [
    stat({ player_id: "giddey", team_id: "chi" }),
    stat({ player_id: "claxton", team_id: "chi" }),
    stat({ player_id: "robinson", team_id: "det" }),
    // invasor: equipo fuera del partido -> se descarta, no se reasigna
    stat({ player_id: "hield", team_id: "lal" }),
    // duplicado del mismo jugador -> se conserva la primera
    stat({ player_id: "robinson", team_id: "det", points: 99 }),
    // game_id ajeno -> no entra
    stat({ player_id: "other", team_id: "chi", game_id: "otro" }),
  ];
  const split = splitGameStatsByTeam(game, rows, players, teams);
  assert.equal(split.home.side, "home");
  assert.equal(split.home.teamId, "chi");
  assert.equal(split.away.teamId, "det");
  assert.deepEqual(split.home.rows.map((r) => r.player_id), ["giddey", "claxton"]);
  assert.deepEqual(split.away.rows.map((r) => r.player_id), ["robinson"]);
  assert.equal(split.home.rows.every((r) => r.team_id === "chi"), true);
  assert.equal(split.away.rows.every((r) => r.team_id === "det"), true);
  assert.equal(split.rejectedTeamMismatch, 1);
  assert.equal(split.rejectedDuplicates, 1);
  assert.equal(split.rejectedUnknownGame, 1);
  // nombres y equipo resueltos
  assert.equal(split.home.rows[0].playerName, "Josh Giddey");
  assert.equal(split.home.rows[0].teamName, "Chicago Bulls");
  assert.equal(split.away.rows[0].teamAbbreviation, "DET");
});

test("splitGameStatsByTeam no usa players.team_id actual (Hield jugó con CHI)", () => {
  // Hield tiene team_id actual = lal, pero el stat dice chi -> va a local CHI.
  const split = splitGameStatsByTeam(
    game,
    [stat({ player_id: "hield", team_id: "chi" })],
    players,
    teams,
  );
  assert.deepEqual(split.home.rows.map((r) => r.player_id), ["hield"]);
  assert.equal(split.away.rows.length, 0);
});

test("groupResolvedGameStatsByTeam separa filas ya resueltas por team_id y deduplica", () => {
  const resolved = [
    { game_id: game.id, player_id: "p1", team_id: "chi", playerName: "A", teamName: "Chicago Bulls", teamAbbreviation: "CHI" },
    { game_id: game.id, player_id: "p2", team_id: "det", playerName: "B", teamName: "Detroit Pistons", teamAbbreviation: "DET" },
    { game_id: game.id, player_id: "p1", team_id: "chi", playerName: "A", teamName: "Chicago Bulls", teamAbbreviation: "CHI" },
    { game_id: game.id, player_id: "p3", team_id: "lal", playerName: "C", teamName: "Lakers", teamAbbreviation: "LAL" },
  ];
  const grouped = groupResolvedGameStatsByTeam(
    { ...game, homeTeam: { id: "chi", name: "Chicago Bulls", abbreviation: "CHI" }, awayTeam: { id: "det", name: "Detroit Pistons", abbreviation: "DET" } },
    resolved,
  );
  assert.deepEqual(grouped.home.rows.map((r) => r.player_id), ["p1"]);
  assert.deepEqual(grouped.away.rows.map((r) => r.player_id), ["p2"]);
  assert.equal(grouped.home.teamName, "Chicago Bulls");
  assert.equal(grouped.away.teamAbbreviation, "DET");
  // no hay jugadores mezclados
  const homeIds = new Set(grouped.home.rows.map((r) => r.player_id));
  assert.equal(grouped.away.rows.some((r) => homeIds.has(r.player_id)), false);
});

test("teamBoxscoreTotals suma por equipo sin mezclar y excluye DNP", () => {
  const homeRows = [
    { points: 20, rebounds: 10, assists: 4, steals: 2, blocks: 1, did_not_play: false, minutes: 34 },
    { points: 12, rebounds: 5, assists: 6, steals: 1, blocks: 0, did_not_play: false, minutes: 28 },
    // DNP: no debe sumar (aunque vengan campos a 0)
    { points: 0, rebounds: 0, assists: 0, steals: 0, blocks: 0, did_not_play: true, minutes: null },
  ];
  const awayRows = [
    { points: 30, rebounds: 8, assists: 7, steals: 3, blocks: 2, did_not_play: false, minutes: 36 },
  ];
  assert.deepEqual(teamBoxscoreTotals(homeRows), {
    points: 32,
    rebounds: 15,
    assists: 10,
    steals: 3,
    blocks: 1,
  });
  assert.deepEqual(teamBoxscoreTotals(awayRows), {
    points: 30,
    rebounds: 8,
    assists: 7,
    steals: 3,
    blocks: 2,
  });
  // Un equipo sin filas suma 0, no NaN.
  assert.deepEqual(teamBoxscoreTotals([]), {
    points: 0,
    rebounds: 0,
    assists: 0,
    steals: 0,
    blocks: 0,
  });
});

test("teamBoxscoreTotals ignora campos null como 0", () => {
  const rows = [
    { points: null, rebounds: 4, assists: null, steals: 1, blocks: null, did_not_play: false, minutes: 12 },
  ];
  assert.deepEqual(teamBoxscoreTotals(rows), {
    points: 0,
    rebounds: 4,
    assists: 0,
    steals: 1,
    blocks: 0,
  });
});
