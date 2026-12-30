/**
 * Frescura de partidos para la respuesta del MCP (`get_games_by_date`).
 *
 * Archivo puro: sin red, sin Supabase y sin dependencias, para poder probarlo
 * con el ejecutor de pruebas de Node (`npm run test:ts`).
 *
 * Por qué existe: el MCP consulta Supabase directamente; si la última ingesta
 * de partidos tiene horas de antigüedad (por ejemplo entre la ventana diaria y
 * la intradiaria), un partido `scheduled` o `in_progress` puede estar
 * desactualizado aunque el endpoint responda sin error. `stale` permite al
 * consumidor (Claude / picks) saber cuándo un estado/marcador no es confiable
 * como dato en vivo.
 */

/** Minutos de antigüedad permitidos antes de marcar un partido como stale. */
export const LIVE_STALE_AFTER_MINUTES = 45;

/** Estados que el consumidor quiere vigilar; `finished`/`postponed` no expiran. */
const FRESHNESS_RELEVANT_STATUSES = new Set(["scheduled", "in_progress"]);

export type GameFreshness = {
  stale: boolean;
  age_minutes: number | null;
  stale_after_minutes: number;
  reason: string;
};

export type GameFreshnessRow = {
  status: string | null;
  start_time_utc: string | null;
  updated_at: string | null;
  source_updated_at: string | null;
};

function parseInstant(value: string | null | undefined): number | null {
  if (!value) return null;
  const time = new Date(value).getTime();
  return Number.isNaN(time) ? null : time;
}

/** Antigüedad en minutos de la última sincronización de un partido. */
export function gameAgeMinutes(row: GameFreshnessRow, now: Date): number | null {
  const updated = parseInstant(row.updated_at) ?? parseInstant(row.source_updated_at);
  if (updated === null) return null;
  const minutes = Math.round(((now.getTime() - updated) / 60000) * 100) / 100;
  // Un timestamp en el futuro (relojes/reloj de Actions) no es "stale".
  return minutes < 0 ? 0 : minutes;
}

/**
 * ¿Está desactualizado un partido `scheduled`/`in_progress`?
 *
 * Regla: stale si el último `updated_at` (o `source_updated_at` si falta) es
 * anterior a `LIVE_STALE_AFTER_MINUTES`. Con el cron intradiario cada 15 min
 * y una ingesta de ~1-2 min, 45 min tolera 3 ejecuciones perdidas o una ventana
 * fuera de horario; evita falsos positivos normales sin dejar pasar horas.
 *
 * - `finished`, `postponed`, `cancelled`: nunca stale (no van a cambiar por
 *   refrescar el estado en vivo).
 * - `scheduled`/`in_progress` sin `updated_at`/`source_updated_at`: stale
 *   (no se puede verificar vigencia → mejor marcarlo que asumirlo actual).
 */
export function assessGameFreshness(row: GameFreshnessRow, now: Date): GameFreshness {
  const status = String(row.status ?? "").trim().toLowerCase();
  const age = gameAgeMinutes(row, now);
  const staleAfter = LIVE_STALE_AFTER_MINUTES;

  if (!FRESHNESS_RELEVANT_STATUSES.has(status)) {
    return {
      stale: false,
      age_minutes: age,
      stale_after_minutes: staleAfter,
      reason: "estado_terminal",
    };
  }
  if (age === null) {
    return {
      stale: true,
      age_minutes: null,
      stale_after_minutes: staleAfter,
      reason: "sin_updated_at",
    };
  }
  if (age > staleAfter) {
    return {
      stale: true,
      age_minutes: age,
      stale_after_minutes: staleAfter,
      reason: "updated_at_antiguo",
    };
  }
  return {
    stale: false,
    age_minutes: age,
    stale_after_minutes: staleAfter,
    reason: "reciente",
  };
}

/**
 * Forma estable y clara de `game_date` (día oficial NBA en hora del Este,
 * guardado como fecha `YYYY-MM-DD` en Supabase) y de `start_time_utc` (instante
 * real de inicio en UTC). Evita que el consumidor confunda la fecha de
 * calendario con el instante de inicio (un partido del Este con tipoff 22:00 ET
 * tiene `start_time_utc` del día UTC siguiente).
 */
export function presentGameDates(game_date: string | null, start_time_utc: string | null): {
  game_date: string | null;
  start_time_utc: string | null;
} {
  const date = game_date ? dateOnly(game_date) : null;
  return {
    game_date: date,
    start_time_utc: start_time_utc ?? null,
  };
}

/** `YYYY-MM-DD...` -> `YYYY-MM-DD` (día ET oficial, sin conversión de zona). */
export function dateOnly(value: string | null): string | null {
  if (!value) return null;
  const match = value.match(/^(\d{4}-\d{2}-\d{2})/);
  return match ? match[1] : null;
}