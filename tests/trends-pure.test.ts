import assert from "node:assert/strict";
import test from "node:test";

import {
  compareGameValuesChronological,
  computeTrendDetails,
  isCountingGame,
  marketValues,
  type TrendGameValue,
} from "../src/lib/trends-pure.ts";

const teams = new Map([
  ["det", { id: "det", external_id: 1, name: "Detroit Pistons", abbreviation: "DET" }],
  ["chi", { id: "chi", external_id: 2, name: "Chicago Bulls", abbreviation: "CHI" }],
]);

const player = {
  id: "p1",
  external_id: 100,
  full_name: "Jugador Test",
  position: "G",
  team_id: "det",
};

function gameValue(
  gameId: string,
  startTimeUtc: string,
  teamId: string,
  points: number,
  minutes = 30,
): TrendGameValue {
  return {
    gameId,
    gameDate: startTimeUtc.slice(0, 10),
    startTimeUtc,
    teamId,
    minutes,
    started: true,
    values: marketValues({
      points,
      rebounds: 5,
      assists: 2,
      steals: 1,
      blocks: 0,
    }),
  };
}

test("isCountingGame excluye pretemporada y All-Star", () => {
  assert.equal(isCountingGame("0022600443"), true); // regular
  assert.equal(isCountingGame("0042600001"), true); // playoffs
  assert.equal(isCountingGame("0062600001"), true); // cup
  assert.equal(isCountingGame("0012600001"), false); // pretemporada
  assert.equal(isCountingGame("0032600001"), false); // all-star
});

test("orden cronológico por start_time_utc, no por game_date ni UUID", () => {
  // Dos partidos que en UTC caen el mismo día pero tienen distinto instante:
  const a = gameValue("game-b", "2026-12-27T01:00:00+00:00", "det", 10);
  const b = gameValue("game-a", "2026-12-27T03:00:00+00:00", "det", 20);
  const sorted = [a, b].sort(compareGameValuesChronological);
  // más reciente primero -> b (03:00) antes que a (01:00), aunque game-date sea igual
  assert.deepEqual(sorted.map((v) => v.gameId), ["game-a", "game-b"]);
});

test("orden usa start_time_utc aunque game_date coincida y UUID diga lo contrario", () => {
  const early = gameValue("zzz-uuid", "2026-12-27T01:00:00+00:00", "det", 10);
  const late = gameValue("aaa-uuid", "2026-12-27T05:00:00+00:00", "det", 30);
  const sorted = [early, late].sort(compareGameValuesChronological);
  assert.deepEqual(sorted.map((v) => v.gameId), ["aaa-uuid", "zzz-uuid"]);
});

test("computeTrendDetails separa series por jugador y por equipo (traspaso)", () => {
  const values = [
    gameValue("g1", "2026-12-01T23:00:00+00:00", "det", 10),
    gameValue("g2", "2026-12-03T23:00:00+00:00", "det", 20),
    gameValue("g3", "2026-12-05T23:00:00+00:00", "chi", 30),
    gameValue("g4", "2026-12-07T23:00:00+00:00", "chi", 40),
  ];
  const result = computeTrendDetails(player, "2026-27", values, [], teams);
  // Serie por jugador: los 4 partidos
  assert.deepEqual(result.seasonSeries.PTS, [40, 30, 20, 10]);
  // Series por equipo separadas
  const chi = result.teamSeries.find((t) => t.teamId === "chi")!;
  const det = result.teamSeries.find((t) => t.teamId === "det")!;
  assert.deepEqual(chi.seasonSeries.PTS, [40, 30]);
  assert.deepEqual(det.seasonSeries.PTS, [20, 10]);
  assert.equal(chi.games, 2);
  assert.equal(det.games, 2);
});

test("ventanas últimos 5/10/15 usan los partidos más recientes", () => {
  const values = Array.from({ length: 15 }, (_, i) =>
    gameValue(`g${i}`, `2026-11-${String(i + 1).padStart(2, "0")}T23:00:00+00:00`, "det", i + 1),
  );
  const result = computeTrendDetails(player, "2026-27", values, [], teams);
  // últimos 5 = días 11..15 -> pts 15,14,13,12,11 => media 13
  assert.equal(result.metrics.PTS.average5, 13);
  // últimos 10 = 6..15 -> media 10.5
  assert.equal(result.metrics.PTS.average10, 10.5);
  assert.equal(result.metrics.PTS.average15, 8);
  assert.equal(result.recentSeries.PTS.length, 15);
});
