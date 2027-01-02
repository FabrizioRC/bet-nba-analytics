import assert from "node:assert/strict";
import test from "node:test";

import {
  buildCombinedAvailability,
  canonicalStatus,
  statusClass,
  type OfficialRowInput,
} from "../src/lib/injury-sources.ts";
import {
  buildCombinedInjuryViews,
  selectLatestInjuryViews,
  type InjuryRawRow,
} from "../src/lib/injury-availability.ts";

const NOW = new Date("2027-01-02T12:00:00Z");
const GAME = {
  game_id: "0022600491",
  away: { abbreviation: "BOS" },
  home: { abbreviation: "UTA" },
  start_time_utc: "2027-01-02T02:30:00+00:00", // 9:30 PM ET del 1-ene
};
const PLAYER = {
  player_id: "p-sarr",
  name: "Alex Sarr",
  team: { abbreviation: "BOS", name: "Boston Celtics" },
};

function official(overrides: Partial<OfficialRowInput> = {}): OfficialRowInput {
  return {
    player_name: "Sarr, Alex",
    team: "Boston Celtics",
    status: "Available",
    reason: "Injury/Illness - Right Thumb Sprain",
    game_date: "2027-01-01",
    game_time_et: "09:30",
    matchup: "BOS@UTA",
    away_abbr: "BOS",
    home_abbr: "UTA",
    report_published_at: "2027-01-01T22:00:00+00:00", // 5 PM ET, pre-juego
    source_url: "https://ak-static.cms.nba.com/referee/injury/Injury-Report_2027-01-01_05_00PM.pdf",
    ...overrides,
  };
}

test("canonicalStatus/statusClass normalizan los 5 estados y Unknown", () => {
  assert.equal(canonicalStatus("available"), "Available");
  assert.equal(canonicalStatus("active"), "Available");
  assert.equal(canonicalStatus("out"), "Out");
  assert.equal(canonicalStatus("Questionable"), "Questionable");
  assert.equal(canonicalStatus("probable"), "Probable");
  assert.equal(canonicalStatus("doubtful"), "Doubtful");
  assert.equal(canonicalStatus("day-to-day"), "Day-To-Day");
  assert.equal(canonicalStatus("something"), "something");
  assert.equal(canonicalStatus(null), "Unknown");
  assert.equal(statusClass("Active"), "available");
  assert.equal(statusClass("Out"), "out");
  assert.equal(statusClass("Unknown"), "unknown");
});

test("official Available válido y vigente confirma pick", () => {
  const result = buildCombinedAvailability({
    official: official(),
    player: PLAYER,
    game: GAME,
    gameDay: "2027-01-01",
    now: NOW,
  });
  assert.equal(result.status, "Available");
  assert.equal(result.available, true);
  assert.equal(result.available_confirmed, true);
  assert.equal(result.pick_eligible, true);
  assert.equal(result.confidence, "alta");
  assert.equal(result.conflict, false);
  const officialSource = result.sources.find((s) => s.source === "nba_official");
  assert.ok(officialSource);
  assert.equal(officialSource?.valid_for_game, true);
  assert.equal(officialSource?.freshness, "vigente");
  assert.equal(officialSource?.source_url, official().source_url);
  assert.equal(officialSource?.snapshot_at, "2027-01-01T22:00:00+00:00");
});

test("sin fuente o jugador no listado permanece Unknown sin confirmación", () => {
  const result = buildCombinedAvailability({
    official: null,
    player: PLAYER,
    game: GAME,
    gameDay: "2027-01-01",
    now: NOW,
  });
  assert.equal(result.status, "Unknown");
  assert.equal(result.available_confirmed, false);
  assert.equal(result.pick_eligible, false);
  assert.equal(result.confidence, "sin_confirmacion");
});

test("reporte posterior al inicio no confirma", () => {
  const result = buildCombinedAvailability({
    official: official({ report_published_at: "2027-01-02T03:00:00+00:00" }),
    player: PLAYER,
    game: GAME,
    gameDay: "2027-01-01",
    now: NOW,
  });
  assert.equal(result.status, "Unknown");
  assert.equal(result.available_confirmed, false);
  assert.equal(result.pick_eligible, false);
  assert.ok(result.validation_notes.includes("reporte_posterior_al_inicio"));
});

test("fecha, partido, equipo o hora distintos invalidan la fila oficial", () => {
  const wrongDate = buildCombinedAvailability({
    official: official({ game_date: "2027-01-02" }),
    player: PLAYER,
    game: GAME,
    gameDay: "2027-01-01",
    now: NOW,
  });
  assert.equal(wrongDate.status, "Unknown");
  assert.equal(wrongDate.available_confirmed, false);

  const wrongMatchup = buildCombinedAvailability({
    official: official({ matchup: "LAL@GSW" }),
    player: PLAYER,
    game: GAME,
    gameDay: "2027-01-01",
    now: NOW,
  });
  assert.equal(wrongMatchup.status, "Unknown");
  assert.equal(wrongMatchup.available_confirmed, false);

  const wrongTeam = buildCombinedAvailability({
    official: official({ team: "Los Angeles Lakers" }),
    player: PLAYER,
    game: GAME,
    gameDay: "2027-01-01",
    now: NOW,
  });
  assert.equal(wrongTeam.available_confirmed, false);

  const wrongTime = buildCombinedAvailability({
    official: official({ game_time_et: "05:00" }),
    player: PLAYER,
    game: GAME,
    gameDay: "2027-01-01",
    now: NOW,
  });
  assert.equal(wrongTime.available_confirmed, false);
});

test("conflicto ESPN Out vs oficial Available queda Unknown y sin pick", () => {
  const result = buildCombinedAvailability({
    espn: {
      source: "espn",
      status: "Out",
      designation: "Out",
      freshness: "vigente",
      reliability: "confirmado",
      snapshot_at: "2027-01-01T21:00:00+00:00",
      valid_for_game: true,
    },
    official: official(),
    player: PLAYER,
    game: GAME,
    gameDay: "2027-01-01",
    now: NOW,
  });
  assert.equal(result.conflict, true);
  assert.equal(result.status, "Unknown");
  assert.equal(result.available_confirmed, false);
  assert.equal(result.pick_eligible, false);
  assert.equal(result.confidence, "baja");
  assert.match(result.conflict_reason ?? "", /nba_official=Available/);
  assert.match(result.conflict_reason ?? "", /espn=Out/);
});

test("Questionable/Probable/Doubtful/Out oficiales no confirman como Available", () => {
  for (const status of ["Out", "Questionable", "Probable", "Doubtful"]) {
    const result = buildCombinedAvailability({
      official: official({ status }),
      player: PLAYER,
      game: GAME,
      gameDay: "2027-01-01",
      now: NOW,
    });
    assert.equal(result.status, status);
    assert.equal(result.available_confirmed, false);
    assert.equal(result.pick_eligible, false);
  }
});

test("reporte de otro día queda desactualizado y no confirma", () => {
  const result = buildCombinedAvailability({
    official: official({ report_published_at: "2026-12-30T22:00:00+00:00" }),
    player: PLAYER,
    game: GAME,
    gameDay: "2027-01-01",
    now: NOW,
  });
  assert.equal(result.available_confirmed, false);
  assert.equal(result.pick_eligible, false);
  assert.notEqual(result.confidence, "alta");
});

test("not yet submitted / jugador no listado no generan fila oficial ni Available", () => {
  const officialRow: InjuryRawRow = {
    player_id: "p-sarr",
    team_id: "t-bos",
    snapshot_at: "2027-01-01T22:00:00+00:00",
    status: "Available",
    designation: "Available",
    reason: null,
    source: "nba_official",
    source_url: "https://ak-static.cms.nba.com/referee/injury/Injury-Report_2027-01-01_05_00PM.pdf",
    raw_payload: {
      report: {
        report_date: "2027-01-01",
        report_time_et: "17:00",
        report_published_at: "2027-01-01T22:00:00+00:00",
        source_url: "https://ak-static.cms.nba.com/referee/injury/Injury-Report_2027-01-01_05_00PM.pdf",
      },
      row: {
        player_name: "Sarr, Alex",
        team: "Boston Celtics",
        status: "Available",
        reason: null,
        game_date: "2027-01-01",
        game_time_et: "09:30",
        matchup: "BOS@UTA",
        away_abbr: "BOS",
        home_abbr: "UTA",
      },
      derived: { reported: true },
    },
  };
  const players = new Map([["p-sarr", { external_id: 1, full_name: "Alex Sarr" }]]);
  const teams = new Map([["t-bos", "BOS"]]);
  const gameByPlayerId = new Map([["p-sarr", GAME]]);
  const combinedViews = buildCombinedInjuryViews([officialRow], {
    now: NOW,
    playerById: players,
    teamAbbreviationById: teams,
    gameDay: "2027-01-01",
    gameByPlayerId,
  });
  assert.equal(combinedViews.length, 1);
  assert.equal(combinedViews[0].availability_status, "Available");
  assert.equal(combinedViews[0].available_confirmed, true);
  assert.equal(combinedViews[0].pick_eligible, true);
  assert.equal(combinedViews[0].official_status, "Available");
  assert.equal(combinedViews[0].official_matchup, "BOS@UTA");
  assert.ok(Array.isArray(combinedViews[0].sources));
  assert.equal(combinedViews[0].sources.some((s) => (s as { source?: string }).source === "nba_official"), true);

  // La selección legacy (ESPN) no debe romperse.
  const legacy = selectLatestInjuryViews([officialRow], {
    now: NOW,
    playerById: players,
    teamAbbreviationById: teams,
    includeUnreported: true,
  });
  assert.equal(legacy.length, 1);
});

test("conflicto en la vista MCP: status legacy no expone Available sin confirmar", () => {
  const espnRow: InjuryRawRow = {
    player_id: "p-sarr",
    team_id: "t-bos",
    snapshot_at: "2027-01-01T21:00:00+00:00",
    status: "Day-To-Day",
    designation: "Day-To-Day",
    reason: "Sarr is day-to-day with a thumb sprain",
    source: "espn",
    source_url: "https://www.espn.com/nba/player/_/id/1",
    raw_payload: { status: "Day-To-Day", date: "2027-01-01T20:00:00+00:00", derived: { reported: true } },
  };
  const officialRow: InjuryRawRow = {
    player_id: "p-sarr",
    team_id: "t-bos",
    snapshot_at: "2027-01-01T22:00:00+00:00",
    status: "Available",
    designation: "Available",
    reason: null,
    source: "nba_official",
    source_url: "https://ak-static.cms.nba.com/referee/injury/Injury-Report_2027-01-01_05_00PM.pdf",
    raw_payload: {
      report: { report_published_at: "2027-01-01T22:00:00+00:00", source_url: "u", report_time_et: "17:00" },
      row: { player_name: "Sarr, Alex", team: "Boston Celtics", status: "Available", game_date: "2027-01-01", game_time_et: "09:30", matchup: "BOS@UTA" },
      derived: { reported: true },
    },
  };
  const players = new Map([["p-sarr", { external_id: 1, full_name: "Alex Sarr" }]]);
  const teams = new Map([["t-bos", "BOS"]]);
  const views = buildCombinedInjuryViews([espnRow, officialRow], {
    now: NOW,
    playerById: players,
    teamAbbreviationById: teams,
    gameDay: "2027-01-01",
    gameByPlayerId: new Map([["p-sarr", GAME]]),
  });
  assert.equal(views.length, 1);
  const view = views[0];
  assert.equal(view.availability_status, "Unknown");
  assert.equal(view.conflict, true);
  assert.equal(view.available_confirmed, false);
  assert.equal(view.pick_eligible, false);
  assert.notEqual(view.status, "Available");
  assert.notEqual(view.designation, "Available");
  assert.equal(view.official_status, "Available");
  assert.equal(view.status, "Day-To-Day");
});
