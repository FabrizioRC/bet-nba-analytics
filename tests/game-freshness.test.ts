import assert from "node:assert/strict";
import test from "node:test";

import {
  assessGameFreshness,
  dateOnly,
  gameAgeMinutes,
  LIVE_STALE_AFTER_MINUTES,
  presentGameDates,
} from "../src/lib/game-freshness.ts";

const NOW = new Date("2026-12-30T05:30:00Z");

function row(overrides: Partial<{
  status: string | null;
  start_time_utc: string | null;
  updated_at: string | null;
  source_updated_at: string | null;
}> = {}) {
  return {
    status: "scheduled",
    start_time_utc: "2026-12-30T23:00:00Z",
    updated_at: "2026-12-30T05:00:00Z",
    source_updated_at: "2026-12-30T05:00:00Z",
    ...overrides,
  };
}

test("stale: scheduled con updated_at reciente NO es stale", () => {
  const result = assessGameFreshness(row(), NOW);
  assert.equal(result.stale, false);
  assert.equal(result.reason, "reciente");
  assert.equal(result.age_minutes, 30);
  assert.equal(result.stale_after_minutes, LIVE_STALE_AFTER_MINUTES);
});

test("stale: scheduled con updated_at antiguo SÍ es stale", () => {
  const result = assessGameFreshness(row({ updated_at: "2026-12-30T02:53:00Z" }), NOW);
  assert.equal(result.stale, true);
  assert.equal(result.reason, "updated_at_antiguo");
  // 2h37m = 157 min
  assert.equal(result.age_minutes, 157);
});

test("stale: in_progress en el límite exacto (45 min) NO es stale; un minuto más sí", () => {
  const atLimit = assessGameFreshness(
    row({ status: "in_progress", updated_at: "2026-12-30T04:45:00Z" }),
    NOW,
  );
  assert.equal(atLimit.age_minutes, 45);
  assert.equal(atLimit.stale, false);

  const overLimit = assessGameFreshness(
    row({ status: "in_progress", updated_at: "2026-12-30T04:44:00Z" }),
    NOW,
  );
  assert.equal(overLimit.age_minutes, 46);
  assert.equal(overLimit.stale, true);
});

test("stale: finished nunca es stale aunque updated_at sea viejo", () => {
  const result = assessGameFreshness(
    row({ status: "finished", updated_at: "2026-12-24T00:00:00Z" }),
    NOW,
  );
  assert.equal(result.stale, false);
  assert.equal(result.reason, "estado_terminal");
});

test("stale: postponed/cancelled no son stale (no dependen de refresco en vivo)", () => {
  for (const status of ["postponed", "cancelled"]) {
    const result = assessGameFreshness(
      row({ status, updated_at: "2026-12-24T00:00:00Z" }),
      NOW,
    );
    assert.equal(result.stale, false, status);
    assert.equal(result.reason, "estado_terminal");
  }
});

test("stale: scheduled/in_progress sin updated_at ni source_updated_at es stale por no verificable", () => {
  const result = assessGameFreshness(
    row({ updated_at: null, source_updated_at: null }),
    NOW,
  );
  assert.equal(result.stale, true);
  assert.equal(result.reason, "sin_updated_at");
  assert.equal(result.age_minutes, null);
});

test("stale: si falta updated_at se usa source_updated_at como respaldo", () => {
  const result = assessGameFreshness(
    row({ updated_at: null, source_updated_at: "2026-12-30T05:10:00Z" }),
    NOW,
  );
  assert.equal(result.stale, false);
  assert.equal(result.age_minutes, 20);
});

test("stale: timestamp futuro se normaliza a 0 minutos y no es stale", () => {
  const result = assessGameFreshness(
    row({ updated_at: "2026-12-30T06:00:00Z" }),
    NOW,
  );
  assert.equal(result.age_minutes, 0);
  assert.equal(result.stale, false);
});

test("gameAgeMinutes devuelve null ante fechas inválidas o ausentes", () => {
  assert.equal(gameAgeMinutes(row({ updated_at: "no-es-fecha", source_updated_at: null }), NOW), null);
  assert.equal(gameAgeMinutes(row({ updated_at: null, source_updated_at: null }), NOW), null);
});

test("presentGameDates separa game_date (fecha ET) de start_time_utc (instante UTC)", () => {
  // Partido oficial 29/12 ET con tipoff 30/12 03:00 UTC (22:00 ET del 29).
  const dates = presentGameDates("2026-12-29T00:00:00+00:00", "2026-12-30T03:00:00+00:00");
  assert.equal(dates.game_date, "2026-12-29");
  assert.equal(dates.start_time_utc, "2026-12-30T03:00:00+00:00");
});

test("presentGameDates tolera nulls", () => {
  assert.deepEqual(presentGameDates(null, null), { game_date: null, start_time_utc: null });
});

test("dateOnly extrae solo YYYY-MM-DD sin conversión de zona", () => {
  assert.equal(dateOnly("2026-12-29T00:00:00+00:00"), "2026-12-29");
  assert.equal(dateOnly("2026-12-29"), "2026-12-29");
  assert.equal(dateOnly(""), null);
  assert.equal(dateOnly(null), null);
  assert.equal(dateOnly("basura"), null);
});

test("LIVE_STALE_AFTER_MINUTES es un umbral razonable y documentado", () => {
  assert.ok(LIVE_STALE_AFTER_MINUTES >= 30, "debe tolerar al menos 2 crons de 15 min");
  assert.ok(LIVE_STALE_AFTER_MINUTES <= 90, "no debe permitir horas de desfase");
});