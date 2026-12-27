import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import test from "node:test";

import {
  assessInjuryNote,
  availabilityLabel,
  parseTimestamp,
  teamSearchTokens,
  type AssessmentTeam,
  type InjuryAssessment,
  type InjuryAssessmentInput,
} from "../src/lib/injury-assessment.ts";

type FixtureCase = {
  id: string;
  input: InjuryAssessmentInput;
  expected: Partial<Pick<InjuryAssessment, "reliability" | "freshness" | "freshness_basis" | "consistency">>;
};
type Fixture = { teams: AssessmentTeam[]; cases: FixtureCase[] };

const fixture = JSON.parse(
  readFileSync(resolve(import.meta.dirname, "fixtures", "injury_assessment_cases.json"), "utf8"),
) as Fixture;

test("casos compartidos con la implementación de Python", () => {
  for (const item of fixture.cases) {
    const result = assessInjuryNote({ ...item.input, teams: fixture.teams });
    for (const [key, expected] of Object.entries(item.expected)) {
      assert.equal(result[key as keyof InjuryAssessment], expected, `${item.id} → ${key}`);
    }
  }
});

test("una nota nunca se convierte en estado definitivo sin confirmación", () => {
  for (const item of fixture.cases) {
    const result = assessInjuryNote({ ...item.input, teams: fixture.teams });
    if (result.reliability !== "confirmado") assert.equal(result.status_confirmed, null, item.id);
    if (result.consistency === "contradiccion" || result.consistency === "mixto") {
      assert.notEqual(result.reliability, "confirmado", item.id);
    }
  }
});

test("fechas sin zona horaria se interpretan como UTC", () => {
  assert.equal(parseTimestamp("2026-12-25T10:00:00")?.getUTCHours(), 10);
  assert.equal(parseTimestamp("2026-12-25T10:00:00Z")?.getUTCHours(), 10);
  assert.equal(parseTimestamp("no es fecha"), null);
  assert.equal(parseTimestamp(null), null);
  assert.equal(parseTimestamp("nan"), null);
});

test("la fecha de publicación se devuelve en formato ISO con +00:00", () => {
  const result = assessInjuryNote({
    status: "Out",
    reason: "Smith (ankle) has been ruled out for Friday's game against the Nuggets.",
    now_utc: "2026-12-25T11:00:00Z",
    note_published_at: "2026-12-25T09:00:00Z",
    game_day: "2026-12-25",
    team_abbreviation: "GSW",
    upcoming_opponent: "DEN",
    teams: fixture.teams,
  });
  assert.equal(result.note_published_at, "2026-12-25T09:00:00+00:00");
  assert.equal(result.note_age_hours, 2);
  assert.equal(result.reliability, "confirmado");
});

test("las ciudades se deducen del nombre aunque falte la columna city", () => {
  const tokens = teamSearchTokens(fixture.teams);
  assert.ok(tokens.get("GSW")?.has("golden state"));
  assert.ok(tokens.get("OKC")?.has("oklahoma city"));
  assert.ok(tokens.get("GSW")?.has("warriors"));
});

test("etiqueta de disponibilidad marca lo no confirmado", () => {
  const base = { status_espn: "Out" } as InjuryAssessment;
  assert.equal(availabilityLabel("baja (out)", { ...base, reliability: "confirmado" }), "baja (out)");
  assert.equal(availabilityLabel("baja (out)", { ...base, reliability: "incierto" }), "baja (out) [INCIERTO]");
  assert.equal(availabilityLabel("baja (out)", { ...base, reliability: "desactualizado" }), "baja (out) [DESACTUALIZADO]");
  assert.equal(availabilityLabel("disponible", null), "disponible");
});
