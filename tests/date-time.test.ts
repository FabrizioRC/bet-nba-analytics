import assert from "node:assert/strict";
import test from "node:test";

import {
  easternDateKeyFromInstant,
  formatPeruDateOnly,
  formatPeruGameDate,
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

test("partidos cerca de medianoche: la fecha de Perú no se desplaza un día", () => {
  // 01:00Z del 28 = 20:00 Perú del 27 (día 27, no 28)
  assert.equal(peruDateKeyFromInstant("2026-12-28T01:00:00Z"), "2026-12-27");
  // 04:59Z del 28 = 23:59 Perú del 27
  assert.equal(peruDateKeyFromInstant("2026-12-28T04:59:00Z"), "2026-12-27");
  // 05:00Z del 28 = 00:00 Perú del 28
  assert.equal(peruDateKeyFromInstant("2026-12-28T05:00:00Z"), "2026-12-28");
  // 06:30Z del 28 = 01:30 Perú del 28
  assert.equal(peruDateKeyFromInstant("2026-12-28T06:30:00Z"), "2026-12-28");
});

test("formatPeruGameDate usa el instante UTC y nunca reinterpreta game_date como medianoche UTC", () => {
  // Con instante: usa la fecha de Perú derivada del instante.
  assert.ok(formatPeruGameDate("2026-12-28T03:00:00Z", "2026-12-27").includes("27"));
  // Sin instante: muestra la fecha de calendario tal cual (no la corre a 26 dic).
  assert.ok(formatPeruGameDate(null, "2026-12-27").includes("27"));
  assert.equal(formatPeruGameDate(null, "2026-12-27"), formatPeruDateOnly("2026-12-27"));
  // Sin datos: mensaje explícito.
  assert.equal(formatPeruGameDate(null, null), "Fecha no disponible");
});
