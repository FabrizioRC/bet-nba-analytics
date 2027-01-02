/**
 * Disponibilidad combinada: ESPN + NBA Official Injury Report.
 *
 * Archivo puro (sin red, sin Supabase) para probarlo con `npm run test:ts`.
 * Replica las reglas conservadoras de `scripts/injury_sources.py`:
 * - `Available` solo si una fuente primaria explícita lo dice, la fila es
 *   válida para el partido (fecha, matchup, equipo, hora de publicación antes
 *   del inicio) y es vigente.
 * - Ausencia, `Not Yet Submitted` o dato caducado nunca equivalen a `Available`.
 * - Si las fuentes discrepan, el estado queda `Unknown` con conflicto explicado y
 *   `pickEligible=false`.
 */

import { assessInjuryNote } from "./injury-assessment.ts";

export type AvailabilitySourceStatus =
  | "Available"
  | "Out"
  | "Questionable"
  | "Probable"
  | "Doubtful"
  | "Day-To-Day"
  | "Unknown";

export type SourceStatus = {
  source: string;
  status: string;
  designation?: string | null;
  reason?: string | null;
  source_url?: string | null;
  snapshot_at?: string | null;
  note_published_at?: string | null;
  freshness?: string | null;
  reliability?: string | null;
  valid_for_game?: boolean;
  validation_notes?: string[];
  matchup?: string | null;
  game_date?: string | null;
  game_time_et?: string | null;
};

export type OfficialRowInput = {
  player_name?: string | null;
  team?: string | null;
  status?: string | null;
  reason?: string | null;
  game_date?: string | null;
  game_time_et?: string | null;
  matchup?: string | null;
  away_abbr?: string | null;
  home_abbr?: string | null;
  report_published_at?: string | null;
  source_url?: string | null;
  report_time_et?: string | null;
};

export type AvailabilityGameContext = {
  game_id?: string | null;
  away?: { abbreviation?: string | null; name?: string | null } | null;
  home?: { abbreviation?: string | null; name?: string | null } | null;
  start_time_utc?: string | null;
};

export type AvailabilityPlayerContext = {
  player_id?: string | number | null;
  name?: string | null;
  team?: { abbreviation?: string | null; name?: string | null } | null;
  opponent?: { abbreviation?: string | null } | null;
};

export type CombinedAvailability = {
  status: string;
  availability_status: string;
  available: boolean;
  available_confirmed: boolean;
  confidence: string;
  presence: string;
  conflict: boolean;
  conflict_reason: string | null;
  freshness: string | null;
  reliability: string | null;
  pick_eligible: boolean;
  sources: SourceStatus[];
  validation_notes: string[];
};

const EASTERN_OFFSET_MINUTES = -5 * 60;
const GAME_TIME_TOLERANCE_MINUTES = 20;

export function canonicalStatus(value: unknown): string {
  const text = String(value ?? "").trim().toLowerCase();
  if (!text) return "Unknown";
  if (text === "available" || text === "active") return "Available";
  if (text === "out" || text === "injured reserve" || text === "suspended" || text === "not with team") return "Out";
  if (text === "questionable") return "Questionable";
  if (text === "probable") return "Probable";
  if (text === "doubtful") return "Doubtful";
  if (text === "day-to-day" || text === "day to day" || text === "day_to_day") return "Day-To-Day";
  if (text === "unknown" || text === "desconocido") return "Unknown";
  return String(value).trim();
}

export function statusClass(value: unknown): string {
  const status = canonicalStatus(value);
  if (status === "Available") return "available";
  if (status === "Out") return "out";
  if (status === "Questionable") return "questionable";
  if (status === "Probable") return "probable";
  if (status === "Doubtful") return "doubtful";
  if (status === "Day-To-Day") return "day_to_day";
  return "unknown";
}

function parseTime(value: string | null | undefined): number | null {
  if (!value) return null;
  const text = String(value).trim();
  if (!text) return null;
  const normalized = text.endsWith("Z") ? text.slice(0, -1) + "+00:00" : text;
  const time = Date.parse(normalized);
  return Number.isFinite(time) ? time : null;
}

function gameWindowStart(game: AvailabilityGameContext | null | undefined): number | null {
  if (!game) return null;
  return parseTime(game.start_time_utc ?? null);
}

function parseOfficialGameTime(row: OfficialRowInput): number | null {
  if (!row.game_date || !row.game_time_et) return null;
  const match = /^(\d{1,2}):(\d{2})/.exec(String(row.game_time_et).trim());
  if (!match) return null;
  let hour = Number(match[1]);
  const minute = Number(match[2]);
  if (hour === 0 || hour > 12) return null;
  // El PDF oficial imprime HH:MM en 12h para partidos de tarde/noche: 01-11 = PM.
  if (hour < 12) hour += 12;
  const dayMatch = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(row.game_date).trim());
  if (!dayMatch) return null;
  const dateMs = Date.UTC(Number(dayMatch[1]), Number(dayMatch[2]) - 1, Number(dayMatch[3]), hour, minute);
  return dateMs - EASTERN_OFFSET_MINUTES * 60 * 1000;
}

function teamAbbreviations(game: AvailabilityGameContext | null | undefined): Set<string> {
  const result = new Set<string>();
  for (const side of ["away", "home"]) {
    const value = game && side === "away" ? game.away?.abbreviation : game?.home?.abbreviation;
    if (value) result.add(String(value).toUpperCase());
  }
  return result;
}

export function validateOfficialRow(
  row: OfficialRowInput,
  player: AvailabilityPlayerContext,
  game: AvailabilityGameContext | null | undefined,
  gameDay: string | null | undefined,
  nowMs: number,
): { valid: boolean; reasons: string[]; note_published_at: string | null } {
  const reasons: string[] = [];
  const rowMatchup = String(row.matchup ?? "").toUpperCase();
  const rowGameDate = String(row.game_date ?? "").slice(0, 10);
  if (gameDay && rowGameDate && rowGameDate !== String(gameDay).slice(0, 10)) {
    reasons.push(`fecha_distinta: reporte=${rowGameDate} jornada=${String(gameDay).slice(0, 10)}`);
  }
  const gameAbbrs = teamAbbreviations(game);
  const matchupAbbrs = new Set<string>();
  if (rowMatchup.includes("@")) {
    const [awayAbbr, homeAbbr] = rowMatchup.split("@");
    if (awayAbbr) matchupAbbrs.add(awayAbbr.trim().toUpperCase());
    if (homeAbbr) matchupAbbrs.add(homeAbbr.trim().toUpperCase());
  }
  if (gameAbbrs.size && matchupAbbrs.size) {
    const same = gameAbbrs.size === matchupAbbrs.size && [...gameAbbrs].every((item) => matchupAbbrs.has(item));
    if (!same) reasons.push(`partido_distinto: reporte=${rowMatchup} feed=${[...gameAbbrs].sort().join(",")}`);
  }
  const playerTeam = String(player.team?.abbreviation ?? "").toUpperCase();
  if (playerTeam && gameAbbrs.size && !gameAbbrs.has(playerTeam)) {
    reasons.push(`equipo_jugador_fuera_del_partido: ${playerTeam} vs ${[...gameAbbrs].join(",")}`);
  }
  const rowTeam = String(row.team ?? "").trim().toLowerCase();
  const playerTeamName = String(player.team?.name ?? "").trim().toLowerCase();
  if (rowTeam && playerTeam && rowTeam !== playerTeamName && rowTeam !== playerTeam.toLowerCase()) {
    reasons.push(`equipo_distinto: reporte=${rowTeam} jugador=${playerTeamName || playerTeam}`);
  }
  const officialTime = parseOfficialGameTime(row);
  const feedTime = gameWindowStart(game);
  if (officialTime !== null && feedTime !== null) {
    const deltaMinutes = Math.abs(officialTime - feedTime) / 60000;
    if (deltaMinutes > GAME_TIME_TOLERANCE_MINUTES) {
      reasons.push("hora_partido_distinta");
    }
  }
  const published = parseTime(row.report_published_at ?? null);
  if (published !== null && feedTime !== null && published > feedTime) {
    reasons.push("reporte_posterior_al_inicio");
  }
  if (published !== null && published > nowMs) {
    reasons.push("reporte_con_fecha_futura");
  }
  return {
    valid: reasons.length === 0,
    reasons,
    note_published_at: published !== null ? new Date(published).toISOString() : null,
  };
}

export function assessOfficialFreshness(
  row: OfficialRowInput,
  gameDay: string | null | undefined,
  gameStartMs: number | null,
  nowMs: number,
): { freshness: string; reliability: string; reasons: string[] } {
  const assessment = assessInjuryNote({
    status: row.status ?? "Unknown",
    reason: row.reason ?? null,
    now_utc: new Date(nowMs).toISOString(),
    note_published_at: row.report_published_at ?? null,
    game_day: gameDay ?? null,
  });
  let freshness = assessment.freshness;
  const reasons = [...(assessment.reasons ?? [])];
  const published = parseTime(row.report_published_at ?? null);
  if (published !== null && gameStartMs !== null && published > gameStartMs) {
    freshness = "desactualizada";
    reasons.push("reporte_posterior_al_inicio_del_partido");
  } else if (freshness === "vigente" && published !== null && gameDay) {
    const publishedEt = new Date(published + EASTERN_OFFSET_MINUTES * 60 * 1000).toISOString().slice(0, 10);
    if (publishedEt !== String(gameDay).slice(0, 10)) {
      freshness = "desactualizada";
      reasons.push("reporte_de_otro_dia");
    }
  } else if (freshness === "no_verificable" && published !== null) {
    // El reporte oficial es fuente de autoridad: si se publicó el mismo día de
    // la jornada (y antes del inicio, ya comprobado) es vigente aunque no
    // traiga texto de motivo. Sin fecha o de otro día no lo es.
    const publishedEt = new Date(published + EASTERN_OFFSET_MINUTES * 60 * 1000).toISOString().slice(0, 10);
    const sameDay = !gameDay || publishedEt === String(gameDay).slice(0, 10);
    const ageHours = (nowMs - published) / 3600000;
    if (sameDay && ageHours <= 24) {
      freshness = "vigente";
      reasons.push("reporte_oficial_publicado_el_dia_de_la_jornada");
    } else if (!sameDay) {
      freshness = "desactualizada";
      reasons.push("reporte_de_otro_dia");
    }
  }
  const reliability =
    freshness === "desactualizada" ? "desactualizado" : freshness === "vigente" ? "confirmado" : "incierto";
  return { freshness, reliability, reasons };
}

export function buildCombinedAvailability(input: {
  espn?: SourceStatus | null;
  official?: OfficialRowInput | null;
  player?: AvailabilityPlayerContext;
  game?: AvailabilityGameContext | null;
  gameDay?: string | null;
  now?: Date;
}): CombinedAvailability {
  const now = input.now ?? new Date();
  const nowMs = now.getTime();
  const player = input.player ?? {};
  const game = input.game ?? null;
  const sources: SourceStatus[] = [];
  const validationNotes: string[] = [];

  if (input.espn) {
    const espn = input.espn;
    const espnStatus = canonicalStatus(espn.status);
    const reported = espnStatus !== "Unknown";
    sources.push({
      ...espn,
      status: espnStatus,
      designation: espn.designation ?? espnStatus,
      valid_for_game: espn.valid_for_game ?? reported,
      validation_notes: espn.validation_notes ?? (reported ? [] : ["sin_reporte_espn"]),
    });
  }

  let officialSource: SourceStatus | null = null;
  if (input.official) {
    const row = input.official;
    const validation = validateOfficialRow(row, player, game, input.gameDay ?? null, nowMs);
    const freshness = assessOfficialFreshness(row, input.gameDay ?? null, gameWindowStart(game), nowMs);
    validationNotes.push(...validation.reasons);
    const valid = validation.valid && freshness.freshness !== "desactualizada";
    officialSource = {
      source: "nba_official",
      status: canonicalStatus(row.status),
      designation: canonicalStatus(row.status),
      reason: row.reason ?? null,
      source_url: row.source_url ?? null,
      snapshot_at: row.report_published_at ?? null,
      note_published_at: validation.note_published_at,
      freshness: freshness.freshness,
      reliability: freshness.reliability,
      valid_for_game: valid,
      validation_notes: validation.reasons,
      matchup: row.matchup ?? null,
      game_date: row.game_date ?? null,
      game_time_et: row.game_time_et ?? null,
    };
    sources.push(officialSource);
  }

  if (!sources.length) {
    return {
      status: "Unknown",
      availability_status: "Unknown",
      available: false,
      available_confirmed: false,
      confidence: "sin_confirmacion",
      presence: "unknown",
      conflict: false,
      conflict_reason: null,
      freshness: null,
      reliability: null,
      pick_eligible: false,
      sources: [],
      validation_notes: ["sin_fuente"],
    };
  }

  const effective = sources.filter((source) => source.valid_for_game !== false);
  if (!effective.length) {
    const pickOne = officialSource?.valid_for_game ? officialSource : sources[0];
    return {
      status: "Unknown",
      availability_status: "Unknown",
      available: false,
      available_confirmed: false,
      confidence: "sin_confirmacion",
      presence: "unknown",
      conflict: false,
      conflict_reason: null,
      freshness: pickOne.freshness ?? null,
      reliability: "incierto",
      pick_eligible: false,
      sources,
      validation_notes: validationNotes.length ? validationNotes : ["fuente_no_valida_para_partido"],
    };
  }

  const classes = new Set(effective.map((source) => statusClass(source.status)).filter((cls) => cls !== "unknown"));
  const conflict = classes.size > 1;
  const conflictReason = conflict
    ? sources
      .map((source) => `${source.source}=${source.status}${source.freshness ? ` (${source.freshness})` : ""}`)
      .join(" | ")
    : null;

  let pick = effective[0];
  const officialEffective = effective.find((source) => source.source === "nba_official");
  const espnEffective = effective.find((source) => source.source === "espn");
  if (officialEffective) pick = officialEffective;
  else if (espnEffective) pick = espnEffective;

  const selectedStatus = conflict ? "Unknown" : pick.status;
  const officialHigh = Boolean(
    officialSource && officialSource.valid_for_game && officialSource.freshness === "vigente" && !conflict,
  );
  const espnConfirmed = Boolean(
    input.espn && input.espn.freshness === "vigente" && input.espn.reliability === "confirmado",
  );
  let confidence = "baja";
  let presence = "unknown";
  if (conflict) {
    confidence = "baja";
    presence = "conflict";
  } else if (officialHigh) {
    confidence = "alta";
    presence = "reported";
  } else if (officialSource && officialSource.freshness === "desactualizada") {
    confidence = "baja";
    presence = "stale";
  } else if (espnConfirmed) {
    confidence = "media";
    presence = "reported";
  }
  const stale = sources.some((source) => source.freshness === "desactualizada");
  const confirmed =
    !conflict &&
    !stale &&
    (confidence === "alta" || confidence === "media") &&
    sources.some(
      (source) =>
        source.valid_for_game !== false &&
        statusClass(source.status) === "available" &&
        (source.source === "nba_official" ? confidence === "alta" : source.reliability === "confirmado"),
    );
  const pickEligible = confirmed && !conflict && !stale;
  const reliability =
    conflict || stale
      ? stale
        ? "desactualizado"
        : "incierto"
      : confidence === "alta"
        ? "confirmado"
        : confidence === "media"
          ? "confirmado"
          : "incierto";

  return {
    status: selectedStatus,
    availability_status: selectedStatus,
    available: confirmed,
    available_confirmed: confirmed,
    confidence,
    presence,
    conflict,
    conflict_reason: conflictReason,
    freshness: pick.freshness ?? null,
    reliability,
    pick_eligible: pickEligible,
    sources,
    validation_notes: validationNotes,
  };
}
