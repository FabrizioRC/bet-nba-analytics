/**
 * Vista de disponibilidad para `get_injuries` del MCP.
 *
 * Archivo puro (sin red, sin Supabase) para probarlo con `npm run test:ts`.
 *
 * Reutiliza `assessInjuryNote` (la misma lógica que `feed_quality.py`) para
 * calcular frescura/fiabilidad de cada nota y añade la derivación de
 * `designation` a partir del estado ESPN, `fantasyStatus` y texto de la nota
 * (misma regla que `derive_designation` en `scripts/ingest_injury_snapshots.py`,
 * para que lo guardado y lo servido no diverjan).
 */

import { assessInjuryNote } from "./injury-assessment.ts";
import { classifyReportType } from "./report-classification.ts";

export type InjuryRawRow = {
  player_id: string;
  team_id: string | null;
  snapshot_at: string;
  status: string;
  designation: string | null;
  reason: string | null;
  source: string;
  source_url: string | null;
  note_published_at?: string | null;
  raw_payload?: Record<string, unknown> | null;
};

export type InjuryView = {
  player_id: string | number | null;
  name: string;
  team: string | null;
  status: string;
  designation: string;
  reason: string | null;
  source: string;
  source_url: string | null;
  // Semántica original: hora de sincronización del snapshot.
  updated_at: string;
  reported: boolean;
  note_published_at: string | null;
  note_age_hours: number | null;
  fantasy_status: string | null;
  injury_type: string | null;
  report_type: string;
  return_date: string | null;
  freshness: "vigente" | "desactualizada" | "no_verificable" | null;
  reliability: "confirmado" | "incierto" | "desactualizado" | null;
  stale: boolean;
};

const SIGNAL_PATTERNS: Array<[string, RegExp]> = [
  ["Doubtful", /\bdoubtful\b/i],
  ["Probable", /\bprobable\b/i],
  ["Questionable", /\bquestionable\b/i],
  ["Day-To-Day", /\b(day[- ]to[- ]day|game[- ]time decision|gtd)\b/i],
];
const OUT_PATTERN =
  /\b(ruled out|will not play|won['’]t play|will miss|expected to miss|is out|are out|listed as out|remains out|out indefinitely|out for the (?:season|year)|season-ending|will be sidelined|has been sidelined|stepping away)\b/i;
const AVAILABLE_PATTERN = /\b(available|active|will play|cleared to play)\b/i;

function textSignals(reason: string | null): string[] {
  if (!reason) return [];
  const signals: string[] = [];
  for (const [label, pattern] of SIGNAL_PATTERNS) {
    if (pattern.test(reason)) signals.push(label);
  }
  if (OUT_PATTERN.test(reason)) signals.push("Out");
  if (AVAILABLE_PATTERN.test(reason)) signals.push("Available");
  return signals;
}

/** Categoría derivada; no modifica `status` de ESPN. Misma prioridad que la ingesta. */
export function deriveInjuryDesignation(
  status: string | null | undefined,
  reason: string | null | undefined,
  fantasyStatus: string | null | undefined,
): string {
  const normalizedStatus = String(status ?? "").trim().toLowerCase();
  const normalizedFantasy = String(fantasyStatus ?? "").trim().toUpperCase();
  const signals = textSignals(reason ? String(reason) : null);
  for (const candidate of ["Doubtful", "Probable", "Questionable"]) {
    if (signals.includes(candidate)) return candidate;
  }
  if (signals.includes("Out")) return "Out";
  if (normalizedFantasy === "OUT") return "Out";
  if (normalizedFantasy === "GTD") return "Day-To-Day";
  if (signals.includes("Day-To-Day")) return "Day-To-Day";
  if (normalizedStatus === "out") return "Out";
  if (normalizedStatus === "day-to-day" || normalizedStatus === "day to day" || normalizedStatus === "day_to_day") {
    return "Day-To-Day";
  }
  if (normalizedStatus === "available" || normalizedStatus === "active") return "Available";
  if (normalizedFantasy === "OFS") return normalizedStatus === "out" ? "Out" : "Day-To-Day";
  return "Unknown";
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function scalar(value: unknown): string | null {
  return typeof value === "string" && value.trim() !== "" ? value.trim() : null;
}

/** Extrae los campos ESPN relevantes del raw_payload (o null si faltan). */
export function extractRawInjuryFields(rawPayload: unknown): {
  fantasy_status: string | null;
  injury_type: string | null;
  return_date: string | null;
  note_published_at: string | null;
  reported: boolean;
} {
  const payload = asRecord(rawPayload);
  if (!payload) {
    return { fantasy_status: null, injury_type: null, return_date: null, note_published_at: null, reported: false };
  }
  const derived = asRecord(payload.derived);
  if (derived && derived.reported === false) {
    return {
      fantasy_status: null,
      injury_type: null,
      return_date: null,
      note_published_at: null,
      reported: false,
    };
  }
  const details = asRecord(payload.details);
  const fantasy = asRecord(details?.fantasyStatus);
  return {
    fantasy_status: scalar(fantasy?.abbreviation) ?? scalar(fantasy?.description) ?? null,
    injury_type: scalar(details?.type) ?? scalar(payload.type) ?? null,
    return_date: scalar(details?.returnDate),
    note_published_at: scalar(payload.date),
    reported: true,
  };
}

export type InjuryViewOptions = {
  now?: Date;
  playerById?: Map<string, { external_id: string | number; full_name: string }>;
  teamAbbreviationById?: Map<string, string>;
  // Días de juego de la jornada (opcional): si se omite, la frescura se
  // calcula solo por antigüedad de la nota (sin contexto de rival/día).
  gameDay?: string | null;
};

/**
 * Construye la vista de un snapshot de lesión para el MCP.
 *
 * - `status`: estado original de ESPN, sin reescribir.
 * - `designation`: derivado (questionable/doubtful/probable/day-to-day/out/available/unknown).
 * - `updated_at`: `snapshot_at` (sincronización), nunca cambia de significado.
 * - `note_published_at`: fecha de publicación de la nota (raw_payload.date).
 * - `freshness`/`reliability`: de `assessInjuryNote` (misma lógica que feed_quality).
 * - `stale`: true si la nota está desactualizada o no es verificable.
 */
export function buildInjuryView(row: InjuryRawRow, options: InjuryViewOptions = {}): InjuryView {
  const now = options.now ?? new Date();
  const raw = extractRawInjuryFields(row.raw_payload);
  const notePublished = row.note_published_at ?? raw.note_published_at ?? null;
  const reported = raw.reported;
  // Si es un reporte real, derivar la categoría si el snapshot no la trae ya.
  // Si no hay reporte, nunca se inventa: se conserva Unknown.
  const designated = reported
    ? row.designation ?? deriveInjuryDesignation(row.status, row.reason, raw.fantasy_status)
    : row.designation ?? "Unknown";
  const assessment = reported
    ? assessInjuryNote({
      status: row.status,
      reason: row.reason,
      now_utc: now.toISOString(),
      note_published_at: notePublished,
      game_day: options.gameDay ?? null,
    })
    : null;
  const player = options.playerById?.get(row.player_id);
  const team = row.team_id ? options.teamAbbreviationById?.get(row.team_id) ?? null : null;
  const stale = reported
    ? assessment?.freshness === "desactualizada" || assessment?.freshness === "no_verificable"
    : true;
  return {
    player_id: player?.external_id ?? null,
    name: player?.full_name ?? "Jugador no disponible",
    team,
    status: row.status,
    designation: designated,
    reason: row.reason,
    source: row.source,
    source_url: row.source_url,
    updated_at: row.snapshot_at,
    reported,
    note_published_at: notePublished,
    note_age_hours: assessment?.note_age_hours ?? null,
    fantasy_status: raw.fantasy_status,
    report_type: classifyReportType(row.status, row.reason, raw.fantasy_status, raw.injury_type),
    injury_type: raw.injury_type,
    return_date: raw.return_date,
    freshness: assessment?.freshness ?? null,
    reliability: assessment?.reliability ?? null,
    stale,
  };
}

/** ¿Es un jugador sin reporte real de ESPN (relleno Unknown)? */
export function isUnreportedInjury(row: Pick<InjuryRawRow, "raw_payload" | "status" | "reason">): boolean {
  const raw = extractRawInjuryFields(row.raw_payload);
  return !raw.reported;
}

/**
 * Selecciona el último snapshot por jugador y construye las vistas del MCP.
 * Por defecto excluye los jugadores sin reporte real (reported=false).
 */
export function selectLatestInjuryViews(
  rows: InjuryRawRow[],
  options: InjuryViewOptions & { includeUnreported?: boolean } = {},
): InjuryView[] {
  const latestByPlayer = new Map<string, InjuryRawRow>();
  for (const row of rows) {
    if (!latestByPlayer.has(row.player_id)) latestByPlayer.set(row.player_id, row);
  }
  const includeUnreported = options.includeUnreported === true;
  const views: InjuryView[] = [];
  for (const row of latestByPlayer.values()) {
    if (!includeUnreported && isUnreportedInjury(row)) continue;
    const view = buildInjuryView(row, options);
    if (!includeUnreported && view.report_type !== "medical") continue;
    views.push(view);
  }
  return views;
}