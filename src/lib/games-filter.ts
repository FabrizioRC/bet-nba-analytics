/**
 * Filtros puros del calendario de partidos (sin React, sin red) para poder
 * probarlos con `node --test`.
 *
 * Regla de fecha visible: la fecha de un partido para el usuario es la del
 * día en Perú (America/Lima), derivada de `start_time_utc`. Nunca se usa la
 * fecha UTC directa. Si un partido no tiene `start_time_utc` (p. ej. un
 * programado sin hora), se usa `game_date` como fecha de calendario tal cual
 * (día oficial ET) para no dejarlo fuera de todos los filtros.
 */
import { peruDateKeyFromInstant } from "./date-time.ts";

export type CalendarGame = {
  season: string;
  status: string;
  home_team_id: string;
  away_team_id: string;
  /** Día oficial del partido (ET), YYYY-MM-DD. */
  game_date: string;
  /** Instante UTC de inicio (fuente cronológica real). */
  start_time_utc: string | null;
};

export type CalendarFilter = {
  season?: string;
  team?: string;
  status?: string;
  /** Fecha de calendario a mostrar en Peru (YYYY-MM-DD). */
  date?: string;
};

/** Fecha de calendario (YYYY-MM-DD) del partido para la vista en Perú. */
export function gameCalendarDatePeru(
  game: Pick<CalendarGame, "start_time_utc" | "game_date">,
): string {
  const peru = peruDateKeyFromInstant(game.start_time_utc);
  if (peru) return peru;
  return (game.game_date ?? "").slice(0, 10);
}

export function filterCalendarGames<G extends CalendarGame>(
  games: G[],
  filter: CalendarFilter,
): G[] {
  return games.filter((game) => {
    if (filter.season && game.season !== filter.season) return false;
    if (
      filter.team &&
      filter.team !== "all" &&
      game.home_team_id !== filter.team &&
      game.away_team_id !== filter.team
    ) {
      return false;
    }
    if (filter.status && filter.status !== "all" && game.status !== filter.status) {
      return false;
    }
    if (filter.date && gameCalendarDatePeru(game) !== filter.date) {
      return false;
    }
    return true;
  });
}