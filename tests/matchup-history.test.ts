import assert from "node:assert/strict";
import test from "node:test";

import { buildPlayerMatchupHistory } from "../src/lib/matchup-history.ts";

const games = [
  {
    id: "g1",
    status: "finished",
    home_team_id: "det",
    away_team_id: "chi",
    home_score: 110,
    away_score: 100,
    game_date: "2026-12-01",
    start_time_utc: "2026-12-01T23:00:00+00:00",
  },
  {
    id: "g2",
    status: "finished",
    home_team_id: "chi",
    away_team_id: "det",
    home_score: 90,
    away_score: 95,
    game_date: "2026-12-05",
    start_time_utc: "2026-12-05T23:00:00+00:00",
  },
  {
    id: "g3",
    status: "finished",
    home_team_id: "det",
    away_team_id: "bos",
    home_score: 101,
    away_score: 99,
    game_date: "2026-12-08",
    start_time_utc: "2026-12-08T23:00:00+00:00",
  },
  {
    id: "g4",
    status: "scheduled",
    home_team_id: "det",
    away_team_id: "chi",
    home_score: null,
    away_score: null,
    game_date: "2026-12-20",
    start_time_utc: "2026-12-20T23:00:00+00:00",
  },
];

const stats = [
  // jugador jugó con DET en g1 (local), con DET en g2 (visitante), con DET en g3
  { game_id: "g1", player_id: "p1", team_id: "det", points: 20, rebounds: 5, assists: 3 },
  { game_id: "g2", player_id: "p1", team_id: "det", points: 12, rebounds: 2, assists: 1 },
  { game_id: "g3", player_id: "p1", team_id: "det", points: 30, rebounds: 7, assists: 4 },
  // partido programado no debe contar
  { game_id: "g4", player_id: "p1", team_id: "det", points: null, rebounds: null, assists: null },
];

test("historial vs rival usa el equipo del partido (stat.team_id) y el rival correcto", () => {
  const history = buildPlayerMatchupHistory(games, stats, "p1", { opponentId: "chi" });
  // solo g1 y g2 (g3 es vs BOS, g4 no finalizado)
  assert.deepEqual(history.map((entry) => entry.game.id), ["g2", "g1"]);
  // resultados desde la perspectiva de DET
  assert.equal(history[0].result, "W"); // g2 DET visitante 95>90
  assert.equal(history[1].result, "W"); // g1 DET local 110>100
  assert.equal(history[0].teamId, "det");
  assert.equal(history[0].opponentId, "chi");
});

test("si el equipo del jugador en el partido cambió (traspaso), usa el del partido", () => {
  const tradedStats = [
    // jugó con CHI en g1 (visitante) -> rival DET, perdió
    { game_id: "g1", player_id: "p1", team_id: "chi", points: 10, rebounds: 1, assists: 1 },
    // jugó con DET en g2 (visitante) -> rival CHI, ganó
    { game_id: "g2", player_id: "p1", team_id: "det", points: 15, rebounds: 2, assists: 2 },
  ];
  // vs CHI: solo g2 cuenta (en g1 su equipo era CHI, no jugó vs CHI)
  const vsChi = buildPlayerMatchupHistory(games, tradedStats, "p1", { opponentId: "chi" });
  assert.deepEqual(vsChi.map((entry) => entry.game.id), ["g2"]);
  assert.equal(vsChi[0].teamId, "det");
  // vs DET: solo g1
  const vsDet = buildPlayerMatchupHistory(games, tradedStats, "p1", { opponentId: "det" });
  assert.deepEqual(vsDet.map((entry) => entry.game.id), ["g1"]);
  assert.equal(vsDet[0].teamId, "chi");
  assert.equal(vsDet[0].result, "L"); // CHI visitante 100<110
});

test("excluye DNP y partidos donde el team del stat no pertenece al partido", () => {
  const rows = [
    { game_id: "g1", player_id: "p1", team_id: "det", points: 20, rebounds: 5, assists: 3 },
    { game_id: "g2", player_id: "p1", team_id: "det", points: 12, rebounds: 2, assists: 1, did_not_play: true },
    // team que no juega g3
    { game_id: "g3", player_id: "p1", team_id: "lal", points: 20, rebounds: 5, assists: 3 },
  ];
  const history = buildPlayerMatchupHistory(games, rows, "p1");
  assert.deepEqual(history.map((entry) => entry.game.id), ["g1"]);
});
