const PERU_TIME_ZONE = "America/Lima";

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

export function formatPeruDateOnly(value: string | null): string {
  if (!value) return "Fecha no disponible";
  const key = dateKey(value);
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
