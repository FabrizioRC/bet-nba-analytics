import assert from "node:assert/strict";
import test from "node:test";

import {
  easternDateKeyFromInstant,
  peruDateKeyFromInstant,
} from "../src/lib/date-time.ts";

test("día de juego oficial (ET) desde start_time_utc", () => {
  // DET @ CHI: arranca 01:00Z del 27 -> día oficial 26 (ET).
  assert.equal(easternDateKeyFromInstant("2026-12-27T01:00:00+00:00"), "2026-12-26");
  // Partido de medianoche UTC en verano (EDT=UTC-4): 23:00 ET del 26 = 03:00Z del 27.
  assert.equal(easternDateKeyFromInstant("2026-07-27T03:00:00Z"), "2026-07-26");
});

test("fecha Perú desde start_time_utc (America/Lima)", () => {
  assert.equal(peruDateKeyFromInstant("2026-12-27T01:00:00+00:00"), "2026-12-26");
  // 04:30Z del 27 -> 23:30 Lima del 26 (aún 26).
  assert.equal(peruDateKeyFromInstant("2026-12-27T04:30:00Z"), "2026-12-26");
  // 06:00Z del 27 -> 01:00 Lima del 27.
  assert.equal(peruDateKeyFromInstant("2026-12-27T06:00:00Z"), "2026-12-27");
});

test("valores nulos o inválidos devuelven vacío", () => {
  assert.equal(easternDateKeyFromInstant(null), "");
  assert.equal(peruDateKeyFromInstant("no-es-fecha"), "");
});
