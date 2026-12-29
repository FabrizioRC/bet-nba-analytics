/**
 * Evaluación de notas de lesión para la fuente pública de Claude.
 *
 * Es la contraparte TypeScript de `assess_injury_note` en
 * `scripts/feed_quality.py`. Ambas implementaciones se prueban con los mismos
 * casos (`tests/fixtures/injury_assessment_cases.json`): si cambias una regla,
 * cámbiala en las dos.
 *
 * Archivo puro: sin red, sin Supabase y sin dependencias, para poder probarlo
 * con el ejecutor de pruebas de Node (`npm run test:ts`).
 */

export type InjuryReliability = "confirmado" | "incierto" | "desactualizado";

export type InjuryAssessment = {
  status_espn: string | null;
  text_signals: string[];
  consistency: string;
  freshness: "vigente" | "desactualizada" | "no_verificable";
  freshness_basis: string;
  note_published_at: string | null;
  note_age_hours: number | null;
  reliability: InjuryReliability;
  reasons: string[];
  status_confirmed: string | null;
};

export type AssessmentTeam = { abbreviation?: string | null; name?: string | null; city?: string | null };

export type InjuryAssessmentInput = {
  status: string | null | undefined;
  reason: string | null | undefined;
  now_utc?: string | null;
  note_published_at?: string | null;
  game_day?: string | null;
  team_abbreviation?: string | null;
  upcoming_opponent?: string | null;
  teams?: AssessmentTeam[] | null;
};

export const RELIABILITY_CONFIRMED: InjuryReliability = "confirmado";
const RELIABILITY_UNCERTAIN: InjuryReliability = "incierto";
const RELIABILITY_STALE: InjuryReliability = "desactualizado";

const INVALID_TEXT_VALUES = new Set(["", "nan", "none", "null", "n/a", "undefined", "<na>", "nat"]);
const OUT_STATUSES = new Set(["out", "injured reserve", "suspended", "not with team"]);
const PARTIAL_STATUSES: Record<string, string> = {
  questionable: "questionable",
  doubtful: "doubtful",
  probable: "probable",
  "day-to-day": "day_to_day",
};
const AVAILABLE_STATUSES = new Set(["available", "active"]);

const MAX_SHORT_NOTE_AGE_HOURS = 168;
const MAX_LONG_TERM_AGE_HOURS = 720;

const TEXT_SIGNAL_PATTERNS: Array<[string, RegExp]> = [
  [
    "out",
    /\b(ruled out|will not play|won['’]t play|will miss|expected to miss|is out|are out|listed as out|remains out|out indefinitely|out for the (?:season|year)|season-ending|will be sidelined|has been sidelined|stepping away)\b/i,
  ],
  ["doubtful", /\bdoubtful\b/i],
  ["questionable", /\bquestionable\b/i],
  ["probable", /\bprobable\b/i],
  ["day_to_day", /\b(day-to-day|game-time decision)\b/i],
];
const PROGRESS_PATTERN =
  /\b(cleared for|cleared to|participat\w+|progress\w+|full[- ]contact|on-court (?:work|workload|workouts?)|increas\w+ (?:the )?(?:intensity|workload)|ramp\w+ up|scrimmage\w*|shooting drills)\b/i;
const LONG_TERM_PATTERN =
  /\b(surgery|surgical|torn|tear|fracture[d]?|broken|rupture[d]?|acl|achilles|season-ending|out for the (?:season|year)|miss the \d{4}-\d{2,4} season|re-?evaluated in|re-?evaluat\w+ in)\b/i;
const PRESEASON_PATTERN = /\b(pre-?season|summer league|training camp)\b/i;

const WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"] as const;
const WEEKDAY_ALT = WEEKDAYS.join("|");
const GAME_WEEKDAY_SOURCES = [
  `\\b(${WEEKDAY_ALT})['’]?s?\\s+(?:\\d+-\\d+\\s+)?(?:game|matchup|meeting|contest|tilt|clash|win|loss|defeat|victory|practice|shootaround)\\b`,
  `\\b(${WEEKDAY_ALT})\\s+(?:versus|vs\\.?|against|at)\\b`,
];
const NUMBER_ALT = "\\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve";
const HORIZON_PATTERN = new RegExp(
  `re-?evaluated\\s+in\\s+(?:approximately\\s+|about\\s+|around\\s+)?(${NUMBER_ALT})(?:\\s*(?:-|to|-to-)\\s*(${NUMBER_ALT}))?[\\s-]*(day|week|month)s?\\b`,
  "i",
);
const NUMBER_WORDS: Record<string, number> = {
  one: 1,
  two: 2,
  three: 3,
  four: 4,
  five: 5,
  six: 6,
  seven: 7,
  eight: 8,
  nine: 9,
  ten: 10,
  eleven: 11,
  twelve: 12,
};
const UNIT_HOURS: Record<string, number> = { day: 24, week: 168, month: 720 };

function cleanScalar(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const text = value.trim();
  return INVALID_TEXT_VALUES.has(text.toLowerCase()) ? null : text;
}

function normalizeStatus(status: unknown): string {
  return String(status ?? "").trim().toLowerCase();
}

/** ISO-8601 -> Date (UTC). Sin zona horaria se interpreta como UTC, igual que en Python. */
export function parseTimestamp(value: unknown): Date | null {
  const text = cleanScalar(value);
  if (text === null) return null;
  const withZone = /(?:Z|[+-]\d{2}:?\d{2})$/i.test(text) ? text : `${text}Z`;
  const parsed = new Date(withZone);
  return Number.isNaN(parsed.getTime()) ? null : parsed;
}

function isoUtc(date: Date): string {
  return date.toISOString().replace(".000Z", "+00:00").replace("Z", "+00:00");
}

function parseDay(value: unknown): Date | null {
  const text = cleanScalar(value);
  if (text === null || !/^\d{4}-\d{2}-\d{2}/.test(text)) return null;
  const parsed = new Date(`${text.slice(0, 10)}T00:00:00Z`);
  return Number.isNaN(parsed.getTime()) ? null : parsed;
}

function statusClass(status: string): string {
  if (AVAILABLE_STATUSES.has(status)) return "available";
  if (OUT_STATUSES.has(status)) return "out";
  if (status in PARTIAL_STATUSES) return PARTIAL_STATUSES[status];
  return "unknown";
}

export function textSignals(reason: string | null): string[] {
  if (!reason) return [];
  return TEXT_SIGNAL_PATTERNS.filter(([, pattern]) => pattern.test(reason)).map(([name]) => name);
}

function consistencyOf(status: string, signals: string[], hasText: boolean): string {
  if (!hasText) return "sin_texto";
  if (signals.length === 0) return "sin_senal_en_texto";
  if (signals.length > 1) return "mixto";
  const signal = signals[0];
  if (status === "unknown") return "estado_desconocido";
  if (status === "available") return "contradiccion";
  if (status === "out") return signal === "out" ? "consistente" : "contradiccion";
  if (status === "day_to_day") return "consistente";
  return signal === status ? "consistente" : "contradiccion";
}

function escapeRegExp(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

export function teamSearchTokens(teams: AssessmentTeam[]): Map<string, Set<string>> {
  const prefixes = new Map<string, Set<string>>();
  const nicknames = new Map<string, Set<string>>();
  for (const team of teams) {
    const abbreviation = String(team.abbreviation ?? "").trim();
    const name = String(team.name ?? "").trim();
    const words = name.split(/\s+/).filter(Boolean);
    if (!abbreviation || words.length < 2) continue;
    const city = String(team.city ?? "").trim();
    const startsWithCity = city !== "" && name.toLowerCase().startsWith(city.toLowerCase());
    const candidates = new Set<string>();
    for (let count = 1; count < words.length; count += 1) candidates.add(words.slice(0, count).join(" ").toLowerCase());
    if (startsWithCity) candidates.add(city.toLowerCase());
    prefixes.set(abbreviation, candidates);
    const extras = new Set<string>([name.toLowerCase(), words[words.length - 1].toLowerCase()]);
    if (startsWithCity) {
      const nickname = name.slice(city.length).trim().toLowerCase();
      if (nickname) extras.add(nickname);
    } else {
      for (let count = 1; count < words.length; count += 1) extras.add(words.slice(count).join(" ").toLowerCase());
    }
    nicknames.set(abbreviation, new Set([...extras].filter((value) => value.length >= 4)));
  }
  const occurrences = new Map<string, number>();
  for (const candidates of prefixes.values()) {
    for (const candidate of candidates) occurrences.set(candidate, (occurrences.get(candidate) ?? 0) + 1);
  }
  const tokens = new Map<string, Set<string>>();
  for (const [abbreviation, candidates] of prefixes) {
    const result = new Set<string>();
    for (const candidate of candidates) {
      if (candidate.length >= 4 && occurrences.get(candidate) === 1) result.add(candidate);
    }
    for (const nickname of nicknames.get(abbreviation) ?? []) result.add(nickname);
    tokens.set(abbreviation, result);
  }
  return tokens;
}

export function mentionedTeams(reason: string, teams: AssessmentTeam[], exclude?: string | null): Set<string> {
  const found = new Set<string>();
  const text = reason.toLowerCase();
  for (const [abbreviation, values] of teamSearchTokens(teams)) {
    if (abbreviation === exclude) continue;
    for (const value of values) {
      if (new RegExp(`(?<![a-z0-9])${escapeRegExp(value)}(?![a-z0-9])`).test(text)) {
        found.add(abbreviation);
        break;
      }
    }
  }
  return found;
}

function horizonHours(reason: string): number | null {
  const match = HORIZON_PATTERN.exec(reason);
  if (!match) return null;
  const toNumber = (raw: string | undefined): number | null => {
    if (raw === undefined) return null;
    if (/^\d+$/.test(raw)) return Number(raw);
    return NUMBER_WORDS[raw.toLowerCase()] ?? null;
  };
  const values = [toNumber(match[1]), toNumber(match[2])].filter((value): value is number => value !== null && value !== 0);
  if (values.length === 0) return null;
  return Math.max(...values) * UNIT_HOURS[match[3].toLowerCase()];
}

function gameWeekdays(reason: string): Set<string> {
  const found = new Set<string>();
  for (const source of GAME_WEEKDAY_SOURCES) {
    for (const match of reason.matchAll(new RegExp(source, "gi"))) found.add(match[1].toLowerCase());
  }
  return found;
}

export function assessInjuryNote(input: InjuryAssessmentInput): InjuryAssessment {
  const normalized = normalizeStatus(input.status);
  const klass = statusClass(normalized);
  const text = cleanScalar(input.reason);
  const signals = textSignals(text);
  const progress = text !== null && PROGRESS_PATTERN.test(text);
  const longTerm = text !== null && LONG_TERM_PATTERN.test(text);
  const preseason = text !== null && PRESEASON_PATTERN.test(text);
  const consistency = consistencyOf(klass, signals, text !== null);

  const now = parseTimestamp(input.now_utc);
  const published = parseTimestamp(input.note_published_at);
  let ageHours: number | null = null;
  if (published !== null && now !== null) {
    ageHours = Math.round(((now.getTime() - published.getTime()) / 3_600_000) * 100) / 100;
  }

  const day = parseDay(input.game_day);
  const weekdays = text !== null ? gameWeekdays(text) : new Set<string>();
  const teams = input.teams ?? [];
  const mentions = text !== null ? mentionedTeams(text, teams, input.team_abbreviation) : new Set<string>();
  const horizon = text !== null ? horizonHours(text) : null;
  const opponent = input.upcoming_opponent ?? null;

  let freshness: InjuryAssessment["freshness"] = "no_verificable";
  let basis = "sin_fecha_de_publicacion";

  if (text === null) {
    basis = "sin_nota";
  } else if (preseason) {
    freshness = "desactualizada";
    basis = "menciona_pretemporada";
  } else if (ageHours !== null && ageHours < 0) {
    basis = "fecha_de_publicacion_futura";
  } else if (longTerm && weekdays.size === 0) {
    if (ageHours === null) {
      basis = "sin_fecha_de_publicacion";
    } else {
      const limit = horizon !== null ? horizon : MAX_LONG_TERM_AGE_HOURS;
      if (ageHours > limit) {
        freshness = "desactualizada";
        basis = "plazo_de_reevaluacion_superado";
      } else {
        freshness = "vigente";
        basis = "dentro_del_plazo_de_reevaluacion";
      }
    }
  } else if (weekdays.size > 0 && day !== null) {
    const todayName = WEEKDAYS[(day.getUTCDay() + 6) % 7];
    if (!weekdays.has(todayName)) {
      freshness = "desactualizada";
      basis = "referencia_a_otro_dia";
    } else if (mentions.size > 0 && opponent) {
      if (mentions.has(opponent)) {
        freshness = "vigente";
        basis = "dia_y_rival_coinciden";
      } else {
        freshness = "desactualizada";
        basis = "rival_distinto_al_de_hoy";
      }
    } else {
      freshness = "vigente";
      basis = "dia_coincide_con_la_jornada";
    }
  } else if (mentions.size > 0 && opponent) {
    if (mentions.has(opponent)) {
      freshness = "vigente";
      basis = "rival_coincide";
    } else {
      freshness = "desactualizada";
      basis = "rival_distinto_al_de_hoy";
    }
  } else if (ageHours !== null) {
    const limit = longTerm ? MAX_LONG_TERM_AGE_HOURS : MAX_SHORT_NOTE_AGE_HOURS;
    if (ageHours > limit) {
      freshness = "desactualizada";
      basis = "nota_antigua";
    } else {
      freshness = "vigente";
      basis = "fecha_reciente";
    }
  }

  // Una fecha conocida y antigua prevalece sobre una coincidencia de día/rival.
  if (
    freshness === "vigente" &&
    ageHours !== null &&
    ageHours > (longTerm ? MAX_LONG_TERM_AGE_HOURS : MAX_SHORT_NOTE_AGE_HOURS) &&
    !(longTerm && horizon !== null && ageHours <= horizon)
  ) {
    freshness = "desactualizada";
    basis = "nota_antigua";
  }

  const reasons: string[] = [];
  if (consistency === "contradiccion") {
    reasons.push(`texto_indica_${signals.length > 0 ? signals[0] : "otro_estado"}_y_estado_es_${normalized || "desconocido"}`);
  } else if (consistency === "mixto") {
    reasons.push(`texto_con_senales_mixtas:${signals.join("+")}`);
  } else if (consistency === "sin_senal_en_texto") {
    reasons.push("texto_sin_senal_de_disponibilidad");
  } else if (consistency === "sin_texto") {
    reasons.push("sin_texto_para_contrastar");
  } else if (consistency === "estado_desconocido") {
    reasons.push("estado_espn_desconocido");
  }
  if (progress) reasons.push("texto_indica_progreso_de_recuperacion");
  if (freshness === "desactualizada") reasons.push(`nota_desactualizada:${basis}`);
  else if (freshness === "no_verificable") reasons.push(`vigencia_no_verificable:${basis}`);

  let reliability: InjuryReliability;
  if (freshness === "desactualizada") reliability = RELIABILITY_STALE;
  else if (freshness === "vigente" && consistency === "consistente" && !progress) reliability = RELIABILITY_CONFIRMED;
  else reliability = RELIABILITY_UNCERTAIN;

  const statusEspn = cleanScalar(input.status);
  return {
    status_espn: statusEspn,
    text_signals: signals,
    consistency,
    freshness,
    freshness_basis: basis,
    note_published_at: published !== null ? isoUtc(published) : null,
    note_age_hours: ageHours,
    reliability,
    reasons,
    status_confirmed: reliability === RELIABILITY_CONFIRMED ? statusEspn : null,
  };
}

/** Etiqueta corta para el resumen de texto: marca lo que no está confirmado. */
export function availabilityLabel(detail: string | null | undefined, assessment: InjuryAssessment | null | undefined): string {
  const label = detail ?? "desconocido";
  if (!assessment || assessment.reliability === RELIABILITY_CONFIRMED) return label;
  return `${label} [${assessment.reliability === RELIABILITY_STALE ? "DESACTUALIZADO" : "INCIERTO"}]`;
}
