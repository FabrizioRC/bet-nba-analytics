/**
 * Reglas del catálogo de jugadores actuales (sin red ni dependencias).
 *
 * Criterio principal: `players.is_active`. Los jugadores históricos se
 * conservan en Supabase y en los boxscores, pero el catálogo/ranking/selectores
 * de jugadores actuales deben mostrar exclusivamente activos, priorizando los
 * que tienen equipo asignado.
 */

export type CatalogPlayer = {
  id: string;
  full_name: string;
  team_id: string | null;
  position: string | null;
  is_active: boolean;
};

/** Filtra exclusivamente jugadores activos (criterio principal `is_active`). */
export function filterActivePlayers<T extends Pick<CatalogPlayer, "is_active">>(
  players: T[],
): T[] {
  return players.filter((player) => player.is_active);
}

/**
 * Ordena el catálogo priorizando jugadores activos con equipo asignado.
 * No filtra: solo ordena (los históricos quedarían al final si se pasaran).
 */
export function sortCurrentPlayers<T extends CatalogPlayer>(players: T[]): T[] {
  return [...players].sort((left, right) => {
    const leftActive = left.is_active ? 0 : 1;
    const rightActive = right.is_active ? 0 : 1;
    if (leftActive !== rightActive) return leftActive - rightActive;
    const leftHasTeam = left.team_id ? 0 : 1;
    const rightHasTeam = right.team_id ? 0 : 1;
    if (leftHasTeam !== rightHasTeam) return leftHasTeam - rightHasTeam;
    return left.full_name.localeCompare(right.full_name);
  });
}

/**
 * Catálogo de jugadores actuales: activos, ordenados priorizando los que
 * tienen equipo. Los jugadores históricos quedan fuera de este listado.
 */
export function currentPlayersCatalog<T extends CatalogPlayer>(
  players: T[],
): T[] {
  return sortCurrentPlayers(filterActivePlayers(players));
}
