const PERU_TIME_ZONE = "America/Lima";
const NBA_EASTERN_TIME_ZONE = "America/New_York";

function zonedDateKey(instant: string | null, timeZone: string): string {
  if (!instant) return "";
  const date = new Date(instant);
  if (Number.isNaN(date.getTime())) return "";
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(date);
  const value = (type: Intl.DateTimeFormatPartTypes) =>
    parts.find((part) => part.type === type)?.value ?? "";
  return `${value("year")}-${value("month")}-${value("day")}`;
}

/** Fecha (YYYY-MM-DD) del partido en hora de Peru a partir de start_time_utc. */
export function peruDateKeyFromInstant(instant: string | null): string {
  return zonedDateKey(instant, PERU_TIME_ZONE);
}

/** Fecha oficial del dia de juego NBA (EE. UU. Este) a partir de start_time_utc. */
export function easternDateKeyFromInstant(instant: string | null): string {
  return zonedDateKey(instant, NBA_EASTERN_TIME_ZONE);
}

export function peruTodayDate(): string {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: PERU_TIME_ZONE,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).formatToParts(new Date());
  const value = (type: Intl.DateTimeFormatPartTypes) =>
    parts.find((part) => part.type === type)?.value ?? "";
  return `${value("year")}-${value("month")}-${value("day")}`;
}

function dateKey(value: string): string {
  return value.match(/^(\d{4}-\d{2}-\d{2})/)?.[1] ?? "";
}

/**
 * Formatea una fecha de calendario (YYYY-MM-DD) sin conversión de zona.
 * Para partidos usa `formatPeruDateFromInstant` (deriva de `start_time_utc`).
 */
export function formatPeruDateOnly(value: string | null): string {
  if (!value) return "Fecha no disponible";
  const key = dateKey(value);
  if (!key) return "Fecha no disponible";
  return new Intl.DateTimeFormat("es-PE", {
    dateStyle: "medium",
    timeZone: "UTC",
  }).format(new Date(`${key}T12:00:00Z`));
}

/**
 * Fecha de partido en Peru formateada a partir del instante UTC de inicio.
 * La fecha oficial del partido es ET (`game_date`); para la vista peruana se
 * deriva de `start_time_utc` a America/Lima.
 */
export function formatPeruDateFromInstant(instant: string | null): string {
  const key = peruDateKeyFromInstant(instant);
  if (!key) return "Fecha no disponible";
  return new Intl.DateTimeFormat("es-PE", {
    dateStyle: "medium",
    timeZone: "UTC",
  }).format(new Date(`${key}T12:00:00Z`));
}

export function formatPeruDateTime(value: string | null): string {
  if (!value) return "Hora no disponible";
  return new Intl.DateTimeFormat("es-PE", {
    dateStyle: "medium",
    timeStyle: "short",
    timeZone: PERU_TIME_ZONE,
  }).format(new Date(value));
}

export function formatPeruTime(value: string | null): string {
  if (!value) return "Hora no disponible";
  return new Intl.DateTimeFormat("es-PE", {
    timeStyle: "short",
    timeZone: PERU_TIME_ZONE,
  }).format(new Date(value));
}

/**
 * Fecha corta de un partido para la vista peruana.
 *
 * - Si hay `start_time_utc`: deriva la fecha en America/Lima (sin desplazarse).
 * - Si solo hay fecha calendario (`game_date` YYYY-MM-DD, día oficial ET): se
 *   muestra tal cual esa fecha de calendario. Nunca se interpreta `YYYY-MM-DD`
 *   como medianoche UTC (eso caería al día anterior en Perú).
 */
export function formatPeruGameDate(
  startTimeUtc: string | null | undefined,
  gameDateOnly?: string | null,
): string {
  const peruKey = peruDateKeyFromInstant(startTimeUtc ?? null);
  if (peruKey) return formatPeruDateOnly(peruKey);
  if (gameDateOnly) return formatPeruDateOnly(gameDateOnly);
  return "Fecha no disponible";
}

/** Hora de inicio de un partido en Perú (vacío si no hay instante). */
export function formatPeruGameTime(startTimeUtc: string | null | undefined): string {
  if (!startTimeUtc) return "Hora no disponible";
  return formatPeruTime(startTimeUtc);
}
