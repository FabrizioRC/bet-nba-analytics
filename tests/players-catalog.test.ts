import assert from "node:assert/strict";
import test from "node:test";

import {
  currentPlayersCatalog,
  filterActivePlayers,
  sortCurrentPlayers,
} from "../src/lib/players-catalog.ts";

const roster = [
  { id: "a", full_name: "Sin Equipo Activo", team_id: null, position: "G", is_active: true },
  { id: "h", full_name: "Histórico Uno", team_id: null, position: "F", is_active: false },
  { id: "b", full_name: "Zeta Activo", team_id: "chi", position: "G", is_active: true },
  { id: "c", full_name: "Alfa Activo", team_id: "det", position: "C", is_active: true },
  { id: "h2", full_name: "Histórico Dos", team_id: "bos", position: "F", is_active: false },
];

test("filterActivePlayers deja exclusivamente jugadores activos", () => {
  const active = filterActivePlayers(roster);
  assert.equal(active.length, 3);
  assert.equal(active.every((p) => p.is_active), true);
  assert.equal(active.some((p) => p.full_name.startsWith("Histórico")), false);
});

test("currentPlayersCatalog prioriza activos con equipo y excluye históricos", () => {
  const catalog = currentPlayersCatalog(roster);
  // 1º Alfa Activo (det), 2º Zeta Activo (chi), 3º Sin Equipo Activo; los históricos no aparecen
  assert.deepEqual(
    catalog.map((p) => p.id),
    ["c", "b", "a"],
  );
  assert.equal(catalog.some((p) => p.is_active === false), false);
});

test("sortCurrentPlayers no elimina datos (solo ordena)", () => {
  const sorted = sortCurrentPlayers(roster);
  assert.equal(sorted.length, roster.length);
  // activos primero, históricos al final
  const firstInactiveIndex = sorted.findIndex((p) => !p.is_active);
  assert.ok(firstInactiveIndex > 0);
  assert.equal(sorted.slice(firstInactiveIndex).every((p) => !p.is_active), true);
});
