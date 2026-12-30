import assert from "node:assert/strict";
import test from "node:test";

import {
  buildInjuryView,
  deriveInjuryDesignation,
  extractRawInjuryFields,
  isUnreportedInjury,
  selectLatestInjuryViews,
  type InjuryRawRow,
} from "../src/lib/injury-availability.ts";

const NOW = new Date("2026-12-30T06:00:00Z");

const players = new Map([
  ["p-duren", { external_id: 1, full_name: "Jalen Duren" }],
  ["p-other", { external_id: 2, full_name: "Cade Other" }],
]);
const teams = new Map([["t-det", "DET"]]);

function hoursAgo(hours: number): string {
  return new Date(NOW.getTime() - hours * 3600 * 1000).toISOString();
}

function reportedRow(overrides: Partial<InjuryRawRow> = {}): InjuryRawRow {
  return {
    player_id: "p-duren",
    team_id: "t-det",
    snapshot_at: "2026-12-30T02:58:50+00:00",
    status: "Out",
    designation: "Questionable",
    reason: "Duren (hamstring) is questionable for Wednesday's game against the Pelicans.",
    source: "espn",
    source_url: "https://www.espn.com/nba/player/_/id/1",
    raw_payload: {
      status: "Out",
      date: hoursAgo(9),
      shortComment: "Duren (hamstring) is questionable for Wednesday's game against the Pelicans.",
      details: {
        fantasyStatus: { abbreviation: "GTD", description: "GTD" },
        type: "Hamstring",
        returnDate: "2026-12-30",
      },
      derived: { reported: true, designation: "Questionable" },
    },
    ...overrides,
  };
}

function unreportedRow(): InjuryRawRow {
  return {
    player_id: "p-other",
    team_id: "t-det",
    snapshot_at: "2026-12-30T02:58:50+00:00",
    status: "Unknown",
    designation: "Unknown",
    reason: null,
    source: "espn",
    source_url: null,
    raw_payload: { derived: { reported: false, designation: "Unknown" } },
  };
}

test("designation: Duren Out + GTD + texto questionable → status Out, designation Questionable", () => {
  assert.equal(
    deriveInjuryDesignation(
      "Out",
      "Duren (hamstring) is questionable for Wednesday's game against the Pelicans.",
      "GTD",
    ),
    "Questionable",
  );
  const view = buildInjuryView(reportedRow(), {
    now: NOW,
    playerById: players,
    teamAbbreviationById: teams,
    gameDay: "2026-12-30",
  });
  assert.equal(view.status, "Out");
  assert.equal(view.designation, "Questionable");
});

test("designation: Day-To-Day con texto probable → Probable", () => {
  assert.equal(deriveInjuryDesignation("Day-To-Day", "Smith is probable for Wednesday", "GTD"), "Probable");
});

test("designation: Out con fantasyStatus OUT → Out", () => {
  assert.equal(deriveInjuryDesignation("Out", "Smith (knee) has been ruled out", "OUT"), "Out");
  assert.equal(deriveInjuryDesignation("Out", null, "OUT"), "Out");
});

test("designation: Doubtful detectado", () => {
  assert.equal(deriveInjuryDesignation("Day-To-Day", "Smith is doubtful for Wednesday", "GTD"), "Doubtful");
  assert.equal(deriveInjuryDesignation("Out", "Smith is doubtful", "GTD"), "Doubtful");
});

test("designation: sin evidencia → Unknown (no se inventa Available)", () => {
  assert.equal(deriveInjuryDesignation("Weird", null, null), "Unknown");
});

test("MCP: campos nuevos presentes y compatibilidad con los campos existentes", () => {
  const view = buildInjuryView(reportedRow(), {
    now: NOW,
    playerById: players,
    teamAbbreviationById: teams,
    gameDay: "2026-12-30",
  });
  // Campos que Claude ya consume (compatibilidad).
  assert.equal(view.player_id, 1);
  assert.equal(view.name, "Jalen Duren");
  assert.equal(view.team, "DET");
  assert.equal(view.status, "Out");
  assert.equal(view.designation, "Questionable");
  assert.equal(typeof view.reason, "string");
  assert.equal(view.source, "espn");
  assert.equal(view.source_url, "https://www.espn.com/nba/player/_/id/1");
  // updated_at sigue siendo snapshot_at (sincronización), no la fecha de nota.
  assert.equal(view.updated_at, "2026-12-30T02:58:50+00:00");
  assert.notEqual(view.updated_at, view.note_published_at);
  // Campos nuevos.
  assert.equal(view.reported, true);
  assert.equal(view.note_published_at, hoursAgo(9));
  assert.equal(view.note_age_hours, 9);
  assert.equal(view.fantasy_status, "GTD");
  assert.equal(view.injury_type, "Hamstring");
  assert.equal(view.return_date, "2026-12-30");
  assert.equal(view.freshness, "vigente");
  // ESPN Out contradice el texto "questionable": feed_quality lo marca incierto
  // (no confirmado) aunque la nota sea reciente.
  assert.equal(view.reliability, "incierto");
  assert.equal(view.stale, false);
});

test("MCP: jugador sin reporte → reported=false, Unknown, stale=true, sin motivo inventado", () => {
  const view = buildInjuryView(unreportedRow(), {
    now: NOW,
    playerById: players,
    teamAbbreviationById: teams,
  });
  assert.equal(view.reported, false);
  assert.equal(view.status, "Unknown");
  assert.equal(view.designation, "Unknown");
  assert.equal(view.reason, null);
  assert.equal(view.note_published_at, null);
  assert.equal(view.note_age_hours, null);
  assert.equal(view.freshness, null);
  assert.equal(view.reliability, null);
  assert.equal(view.stale, true);
  assert.equal(isUnreportedInjury(unreportedRow()), true);
  assert.equal(isUnreportedInjury(reportedRow()), false);
});

test("MCP: nota de hace 15 días → desactualizada/stale", () => {
  const row = reportedRow({
    reason: "Smith (knee) has been ruled out for Wednesday's game against the Pelicans.",
    raw_payload: {
      status: "Out",
      date: hoursAgo(15 * 24),
      shortComment: "Smith (knee) has been ruled out for Wednesday's game against the Pelicans.",
      details: { fantasyStatus: { abbreviation: "OUT" } },
      derived: { reported: true },
    },
  });
  const view = buildInjuryView(row, { now: NOW, playerById: players, teamAbbreviationById: teams, gameDay: "2026-12-30" });
  assert.equal(view.freshness, "desactualizada");
  assert.equal(view.reliability, "desactualizado");
  assert.equal(view.stale, true);
  assert.equal(view.note_age_hours, 360);
});

test("MCP: nota de hace 100 días → desactualizada/stale", () => {
  const row = reportedRow({
    reason: "Smith underwent surgery and will be re-evaluated in approximately three weeks.",
    raw_payload: {
      status: "Out",
      date: hoursAgo(100 * 24),
      shortComment: "Smith underwent surgery and will be re-evaluated in approximately three weeks.",
      details: { fantasyStatus: { abbreviation: "OUT" } },
      derived: { reported: true },
    },
  });
  const view = buildInjuryView(row, { now: NOW, playerById: players, teamAbbreviationById: teams, gameDay: "2026-12-30" });
  assert.equal(view.freshness, "desactualizada");
  assert.equal(view.stale, true);
});

test("MCP: nota de otro día → desactualizada/stale", () => {
  const row = reportedRow({
    reason: "Smith (knee) has been ruled out for Tuesday's game against the Pelicans.",
    raw_payload: {
      status: "Out",
      date: hoursAgo(20),
      shortComment: "Smith (knee) has been ruled out for Tuesday's game against the Pelicans.",
      details: { fantasyStatus: { abbreviation: "OUT" } },
      derived: { reported: true },
    },
  });
  const view = buildInjuryView(row, { now: NOW, playerById: players, teamAbbreviationById: teams, gameDay: "2026-12-30" });
  assert.equal(view.freshness, "desactualizada");
  assert.equal(view.stale, true);
});

test("extractRawInjuryFields: lee fantasyStatus/type/returnDate/date y reported=false", () => {
  const fields = extractRawInjuryFields(reportedRow().raw_payload);
  assert.equal(fields.fantasy_status, "GTD");
  assert.equal(fields.injury_type, "Hamstring");
  assert.equal(fields.return_date, "2026-12-30");
  assert.equal(fields.reported, true);
  assert.notEqual(fields.note_published_at, null);
  const unreported = extractRawInjuryFields(unreportedRow().raw_payload);
  assert.equal(unreported.reported, false);
  assert.equal(unreported.fantasy_status, null);
  assert.equal(unreported.note_published_at, null);
});

test("designation: notas de otros casos no producen estados inventados", () => {
  // Texto dice disponible: solo se usa si ESPN lo reporta; no se convierte Out en Available.
  assert.equal(deriveInjuryDesignation("Out", "Smith is available", "OUT"), "Out");
});

test("MCP: por defecto solo reportes reales; sin duplicados; el último snapshot gana", () => {
  const olderDuren = reportedRow({ snapshot_at: "2026-12-29T17:53:00+00:00", status: "Out", designation: "Out" });
  const newerDuren = reportedRow({ snapshot_at: "2026-12-30T02:58:50+00:00", designation: "Questionable" });
  const rows: InjuryRawRow[] = [
    newerDuren,
    unreportedRow(),
    olderDuren,
    // Duplicado exacto del mismo jugador/snapshot (no debería existir en DB, pero
    // si llegara la selección no debe duplicar la salida).
    newerDuren,
  ];
  const views = selectLatestInjuryViews(rows, {
    now: NOW,
    playerById: players,
    teamAbbreviationById: teams,
    gameDay: "2026-12-30",
  });
  // Solo Duren (reportado); el jugador Unknown queda fuera por defecto.
  assert.equal(views.length, 1);
  assert.equal(views[0].name, "Jalen Duren");
  assert.equal(views[0].updated_at, "2026-12-30T02:58:50+00:00");
  assert.equal(views[0].reported, true);
  // Con includeUnreported aparecen ambos, sin duplicados por jugador.
  const all = selectLatestInjuryViews(rows, {
    now: NOW,
    playerById: players,
    teamAbbreviationById: teams,
    includeUnreported: true,
  });
  assert.equal(all.length, 2);
  assert.equal(new Set(all.map((v) => v.name)).size, all.length);
});