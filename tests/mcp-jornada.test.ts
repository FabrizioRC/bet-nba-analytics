import assert from "node:assert/strict";
import test from "node:test";

import {
  buildPaginationOmitted,
  buildLineMetadata,
  buildWindowSummary,
  median,
  populationStandardDeviation,
  type PlayerWindowRow,
} from "../src/lib/mcp-jornada.ts";

function row(overrides: Partial<PlayerWindowRow> = {}): PlayerWindowRow {
  return {
    game_id: "001",
    date: "2027-01-01",
    start_time_utc: "2027-01-02T02:00:00Z",
    opponent: "BOS",
    home: true,
    started: true,
    did_not_play: false,
    minutes: 30,
    points: 20,
    rebounds: 5,
    assists: 4,
    PTS: 20,
    REB: 5,
    AST: 4,
    PR: 25,
    RA: 9,
    PRA: 29,
    ...overrides,
  };
}

test("line metadata never presents a real or projected line", () => {
  const metadata = buildLineMetadata();
  assert.equal(metadata.real_market_line, null);
  assert.equal(metadata.real_market_source, null);
  assert.equal(metadata.real_market_updated_at, null);
  assert.equal(metadata.analysis_line, null);
  assert.equal(metadata.statistical_projection, null);
  assert.match(metadata.line_status, /real_line_not_available/);
});

test("window summary includes L5 L10 L15 averages and medians", () => {
  const rows = [
    row({ PTS: 30, points: 30, minutes: 34 }),
    row({ PTS: 20, points: 20, minutes: 30 }),
    row({ PTS: 25, points: 25, minutes: 32 }),
  ];
  const summary = buildWindowSummary(rows);
  assert.equal(summary.played_games, 3);
  assert.equal(summary.L5.games, 3);
  assert.equal(summary.L10.games, 3);
  assert.equal(summary.L15.games, 3);
  assert.equal(summary.L5.points, 25);
  assert.equal(summary.L5.median.PTS, 25);
});

test("DNP is separated and not counted as a played game", () => {
  const rows = [
    row({ did_not_play: true, minutes: null, PTS: null, points: null }),
    row({ PTS: 18, points: 18 }),
  ];
  const summary = buildWindowSummary(rows);
  assert.equal(summary.played_games, 1);
  assert.equal(summary.dnp_last_15, 1);
  assert.equal(summary.L5.games, 1);
});

test("pagination omitted is zero on the final complete page", () => {
  assert.deepEqual(buildPaginationOmitted(10, 8, 2), []);
  assert.deepEqual(buildPaginationOmitted(10, 0, 2), [
    "partidos: faltan 8 registros por recuperar",
  ]);
  assert.deepEqual(buildPaginationOmitted(10, 6, 2), [
    "partidos: faltan 2 registros por recuperar",
  ]);
});

test("median and population deviation are computed from real values", () => {
  assert.equal(median([10, 20, 30]), 20);
  assert.equal(median([10, 20]), 15);
  assert.equal(populationStandardDeviation([10, 10, 10]), 0);
});
