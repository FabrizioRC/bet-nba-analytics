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
import { buildCombinedAvailability, type AvailabilityGameContext, type OfficialRowInput } from "./injury-sources.ts";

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
  // Partido del jugador (opcional): solo se usa para validar la fuente oficial
  // (fecha, equipos, hora de inicio antes de la que debe publicarse).
  gameByPlayerId?: Map<string, AvailabilityGameContext | null>;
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
export const NBA_OFFICIAL_SOURCE = "nba_official";

/** ¿La fila es del NBA Official Injury Report? */
export function isOfficialSource(row: Pick<InjuryRawRow, "source">): boolean {
  return String(row.source ?? "").toLowerCase() === NBA_OFFICIAL_SOURCE;
}

/** Reconstruye la fila oficial (partido/equipo/fecha) guardada en `raw_payload`. */
export function extractOfficialRow(row: InjuryRawRow): OfficialRowInput {
  const payload = asRecord(row.raw_payload) ?? {};
  const inner = asRecord(payload.row) ?? {};
  const report = asRecord(payload.report) ?? {};
  return {
    player_name: scalar(inner.player_name) ?? null,
    team: scalar(inner.team) ?? null,
    status: scalar(inner.status) ?? row.status,
    reason: scalar(inner.reason) ?? row.reason,
    game_date: scalar(inner.game_date) ?? null,
    game_time_et: scalar(inner.game_time_et) ?? null,
    matchup: scalar(inner.matchup) ?? null,
    away_abbr: scalar(inner.away_abbr) ?? null,
    home_abbr: scalar(inner.home_abbr) ?? null,
    report_published_at: scalar(report.report_published_at) ?? row.snapshot_at,
    source_url: scalar(report.source_url) ?? row.source_url,
    report_time_et: scalar(report.report_time_et) ?? null,
  };
}

export type CombinedInjuryView = InjuryView & {
  availability_status: string;
  available_confirmed: boolean;
  confidence: string;
  presence: string;
  conflict: boolean;
  conflict_reason: string | null;
  pick_eligible: boolean;
  sources: Array<Record<string, unknown>>;
  validation_notes: string[];
  official_status: string | null;
  official_matchup: string | null;
  official_game_date: string | null;
};

/**
 * Construye las vistas combinadas del MCP a partir de filas de ESPN y del
 * reporte oficial (ambas en `injury_snapshots`, separadas por `source`).
 *
 * - Conserva todos los campos originales de `InjuryView` (compatibilidad).
 * - Añade el estado combinado, procedencia (`sources`), confianza, conflicto,
 *   `pick_eligible` y validación por partido.
 * - `available_confirmed` solo es `true` si `Available` explícito, válido para
 *   el partido y vigente; un conflicto deja `status=Unknown` y sin pick.
 */
export function buildCombinedInjuryViews(
  rows: InjuryRawRow[],
  options: InjuryViewOptions & { includeUnreported?: boolean } = {},
): CombinedInjuryView[] {
  const now = options.now ?? new Date();
  const includeUnreported = options.includeUnreported === true;
  const espnByPlayer = new Map<string, InjuryRawRow[]>();
  const officialByPlayer = new Map<string, InjuryRawRow[]>();
  for (const row of rows) {
    const bucket = isOfficialSource(row) ? officialByPlayer : espnByPlayer;
    const list = bucket.get(row.player_id) ?? [];
    list.push(row);
    bucket.set(row.player_id, list);
  }
  const byTimeDesc = (left: InjuryRawRow, right: InjuryRawRow) =>
    String(right.snapshot_at ?? "").localeCompare(String(left.snapshot_at ?? ""));
  for (const list of espnByPlayer.values()) list.sort(byTimeDesc);
  for (const list of officialByPlayer.values()) list.sort(byTimeDesc);

  const playerIds = new Set([...espnByPlayer.keys(), ...officialByPlayer.keys()]);
  const views: CombinedInjuryView[] = [];
  for (const playerId of playerIds) {
    const espnRow = espnByPlayer.get(playerId)?.[0] ?? null;
    const officialRows = officialByPlayer.get(playerId) ?? [];
    const officialRow = officialRows[0] ?? null;
    const game = options.gameByPlayerId?.get(playerId) ?? null;
    if (!espnRow && !officialRow) continue;
    const espnView = espnRow ? buildInjuryView(espnRow, options) : null;
    const officialRowInput = officialRow ? extractOfficialRow(officialRow) : null;
    const espnSource = espnRow && espnView
      ? {
        source: "espn",
        status: espnView.status,
        designation: espnView.designation,
        reason: espnView.reason,
        source_url: espnView.source_url,
        snapshot_at: espnRow.snapshot_at,
        note_published_at: espnView.note_published_at,
        freshness: espnView.freshness,
        reliability: espnView.reliability,
        valid_for_game: espnView.reported,
        validation_notes: espnView.reported ? [] : ["sin_reporte_espn"],
      }
      : null;
    const combined = buildCombinedAvailability({
      espn: espnSource,
      official: officialRowInput,
      player: {
        player_id: options.playerById?.get(playerId)?.external_id ?? null,
        name: options.playerById?.get(playerId)?.full_name ?? null,
        team: null,
      },
      game,
      gameDay: options.gameDay ?? null,
      now,
    });
    // Vista base: preferir el oficial si existe (es más reciente/específico),
    // conservando la vista ESPN si no hay oficial. Si el estado combinado es
    // Unknown (conflicto/validación fallida), el campo legacy `status` NO debe
    // mostrar un Available oficial sin confirmar: se usa la vista ESPN.
    const useOfficialBase = officialRow !== null && combined.status !== "Unknown";
    const baseView = useOfficialBase
      ? buildInjuryView(officialRow, options)
      : ((espnView ?? buildInjuryView(officialRow as InjuryRawRow, options)) as InjuryView);
    const officialMatchup = officialRowInput?.matchup ?? null;
    const view: CombinedInjuryView = {
      ...baseView,
      // El estado combinado manda en `designation` (nunca `Available` sin confirmar).
      designation: combined.status,
      updated_at: baseView.updated_at,
      availability_status: combined.status,
      available_confirmed: combined.available_confirmed,
      confidence: combined.confidence,
      presence: combined.presence,
      conflict: combined.conflict,
      conflict_reason: combined.conflict_reason,
      pick_eligible: combined.pick_eligible,
      sources: combined.sources as unknown as Array<Record<string, unknown>>,
      validation_notes: combined.validation_notes,
      official_status: officialRowInput?.status ?? null,
      official_matchup: officialMatchup,
      official_game_date: officialRowInput?.game_date ?? null,
    };
    const hasRealReport = (espnView?.reported ?? false) || officialRow !== null;
    if (!includeUnreported && !hasRealReport) continue;
    if (!includeUnreported && view.report_type !== "medical" && officialRow === null) continue;
    views.push(view);
  }
  return views;
}
