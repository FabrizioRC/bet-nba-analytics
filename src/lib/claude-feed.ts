import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { createClient } from "@/lib/server";
import {
  assessInjuryNote,
  availabilityLabel,
  type InjuryAssessment,
} from "@/lib/injury-assessment";
import { buildCombinedAvailability, type OfficialRowInput } from "@/lib/injury-sources";

/**
 * Fuente pública de Claude en vivo: misma forma que `public/datos.json`
 * (generado por `scripts/generar_datos_nba.py`), pero leyendo Supabase en el
 * momento de la petición. `/api/datos` y `/api/resumen` la exponen.
 */

export const CLAUDE_FEED_SCHEMA_VERSION = "2.1";
export const CLAUDE_FEED_RECENT_GAMES = 15;
const NBA_TIME_ZONE = "America/New_York";

type PageResult<T> = {
  data: T[] | null;
  error: { message: string } | null;
};

type TeamRow = {
  id: string;
  external_id: number;
  name: string;
  abbreviation: string;
  city: string | null;
  conference: string | null;
  division: string | null;
};

type PlayerRow = {
  id: string;
  external_id: number;
  full_name: string;
  team_id: string | null;
  position: string | null;
  is_active: boolean;
};

type GameRow = {
  id: string;
  external_id: string;
  season: string;
  game_date: string;
  start_time_utc: string | null;
  status: string;
  away_team_id: string;
  home_team_id: string;
  away_score: number | null;
  home_score: number | null;
};

type PlayerGameStatRow = {
  game_id: string;
  player_id: string;
  team_id: string;
  season: string;
  started: boolean;
  did_not_play: boolean;
  minutes: number | null;
  points: number | null;
  rebounds: number | null;
  assists: number | null;
  steals: number | null;
  blocks: number | null;
  turnovers: number | null;
  offensive_rebounds: number | null;
  defensive_rebounds: number | null;
};

type SeasonStatRow = {
  player_id: string;
  team_id: string | null;
  season: string;
  season_type: string;
  games_played: number | null;
  minutes_per_game: number | null;
  points_per_game: number | null;
  rebounds_per_game: number | null;
  assists_per_game: number | null;
  steals_per_game: number | null;
  blocks_per_game: number | null;
  turnovers_per_game: number | null;
};

type InjurySnapshotRow = {
  player_id: string;
  team_id: string | null;
  snapshot_at: string;
  status: string;
  designation: string | null;
  reason: string | null;
  source: string;
  source_url: string | null;
  /** Fecha real de la nota según ESPN (`raw_payload.date`); null si ESPN no la envía. */
  note_published_at?: string | null;
  /** Fila original: para `nba_official` guarda `report` (url/hora) y `row` (partido). */
  raw_payload?: Record<string, unknown> | null;
};

type StandingRow = {
  team_id: string;
  snapshot_date: string;
  conference: string | null;
  conference_rank: number | null;
  division_rank: number | null;
  wins: number | null;
  losses: number | null;
  win_pct: number | null;
  current_streak: string | null;
  home_record: string | null;
  away_record: string | null;
  last_ten_record: string | null;
};

type OddsContext = {
  spread: number | null;
  spread_team: string | null;
  home_spread: number | null;
  away_spread: number | null;
  total: number | null;
  moneyline: { away: number | null; home: number | null };
  odds_source: string;
  back_to_back: { away: boolean; home: boolean };
};

export type ClaudeGameLog = {
  game_id: string;
  date: string | null;
  /** Equipo con el que el jugador disputó ESE partido (null si no hay dato verificable). */
  team: string | null;
  opponent: string | null;
  home: boolean | null;
  result: string | null;
  started: boolean;
  minutes: number | null;
  points: number | null;
  rebounds: number | null;
  assists: number | null;
  steals: number | null;
  blocks: number | null;
  turnovers: number | null;
  PRA: number | null;
  PR: number | null;
  PA: number | null;
  RA: number | null;
  did_not_play?: boolean;
};

export type ClaudeFeed = {
  schema_version: string;
  generated_at_utc: string;
  date: string;
  timezone: string;
  season: string;
  status: string;
  source: Record<string, string | null>;
  games: Array<{
    game_id: string;
    date: string | null;
    start_time_utc: string | null;
    status: string;
    away: { team_id: number; name: string; abbreviation: string; city: string; home: false };
    home: { team_id: number; name: string; abbreviation: string; city: string; home: true };
    score: { away: number | null; home: number | null };
    context: OddsContext;
  }>;
  injuries: Array<{
    name: string | null;
    player_id: number | null;
    team: string | null;
    status: string;
    detail: string;
    reason: string | null;
    updated_at: string | null;
    source: string;
    assessment: InjuryAssessment;
  }>;
  players: Array<Record<string, unknown>>;
  teams: Array<Record<string, unknown>>;
  warnings: string[];
};

const PAGE_SIZE = 1000;

const ESPN_STATUS_LABELS: Record<string, string> = {
  available: "disponible",
  active: "disponible",
  out: "baja (out)",
  "injured reserve": "baja (injured reserve)",
  "day-to-day": "día a día",
  questionable: "duda (questionable)",
  doubtful: "duda (doubtful)",
  probable: "probable",
  suspended: "suspendido",
  "not with team": "no con el equipo",
  "personal leave": "permiso personal",
};

function describeStatus(status: string | null | undefined): string {
  if (!status) return "desconocido";
  return ESPN_STATUS_LABELS[status.trim().toLowerCase()] ?? status.trim();
}

function isAvailableStatus(status: string | null | undefined): boolean {
  if (!status) return false;
  const normalized = status.trim().toLowerCase();
  return normalized === "available" || normalized === "active";
}

/** Designaci previa/derivada para la vista combinada (nunca inventa Available). */
function bestDesignation(combinedStatus: string, baseDesignation: string | null | undefined): string | null {
  if (combinedStatus && combinedStatus !== "Unknown") return combinedStatus;
  return baseDesignation ?? null;
}

function numberOrNull(value: number | string | null | undefined): number | null {
  if (value === null || value === undefined || value === "") return null;
  const parsed = typeof value === "number" ? value : Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}

function round(value: number, digits = 2): number {
  const factor = 10 ** digits;
  return Math.round(value * factor) / factor;
}

function average(values: Array<number | null>): number | null {
  const clean = values.filter((value): value is number => value !== null);
  if (!clean.length) return null;
  return round(clean.reduce((total, value) => total + value, 0) / clean.length);
}

function total(...values: Array<number | null>): number | null {
  if (values.some((value) => value === null)) return null;
  const clean = values.filter((value): value is number => value !== null);
  return round(clean.reduce((sum, value) => sum + value, 0));
}

async function fetchPagedRows<T>(
  fetchPage: (from: number, to: number) => Promise<PageResult<T>>,
): Promise<T[]> {
  const rows: T[] = [];
  let start = 0;
  while (true) {
    const result = await fetchPage(start, start + PAGE_SIZE - 1);
    if (result.error) {
      throw new Error(result.error.message);
    }
    const page = result.data ?? [];
    rows.push(...page);
    if (page.length < PAGE_SIZE) break;
    start += PAGE_SIZE;
  }
  return rows;
}

function isCountingSeasonGame(externalId: string): boolean {
  // NBA: 001 pretemporada, 002 temporada regular, 003 All-Star, 004 playoffs, 006 Cup.
  return externalId.startsWith("002") || externalId.startsWith("004") || externalId.startsWith("006");
}

function currentSeason(moment: Date): string {
  const year = moment.getUTCFullYear();
  return moment.getUTCMonth() + 1 >= 10
    ? `${year}-${String(year + 1).slice(-2)}`
    : `${year - 1}-${String(year).slice(-2)}`;
}

function easternDate(moment: Date): string {
  // en-CA devuelve YYYY-MM-DD
  return new Intl.DateTimeFormat("en-CA", {
    timeZone: NBA_TIME_ZONE,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).format(moment);
}

function addDays(day: string, amount: number): string {
  const parsed = new Date(`${day}T12:00:00Z`);
  parsed.setUTCDate(parsed.getUTCDate() + amount);
  return parsed.toISOString().slice(0, 10);
}

function gameDayWindow(day: string): { startUtc: string; endUtc: string } {
  // Medianoche en Nueva York. Se obtiene el desfase real con Intl para respetar DST.
  const startUtc = zonedMidnightToUtc(day);
  const endUtc = zonedMidnightToUtc(addDays(day, 1));
  return { startUtc, endUtc };
}

function zonedMidnightToUtc(day: string): string {
  const guess = new Date(`${day}T05:00:00Z`);
  const parts = new Intl.DateTimeFormat("en-US", {
    timeZone: NBA_TIME_ZONE,
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  }).formatToParts(guess);
  const hour = Number(parts.find((part) => part.type === "hour")?.value ?? "0");
  const minute = Number(parts.find((part) => part.type === "minute")?.value ?? "0");
  const offsetMinutes = hour * 60 + minute;
  const adjusted = new Date(guess.getTime() - offsetMinutes * 60_000);
  return adjusted.toISOString();
}

function marketValues(row: PlayerGameStatRow) {
  const points = numberOrNull(row.points);
  const rebounds = numberOrNull(row.rebounds);
  const assists = numberOrNull(row.assists);
  const steals = numberOrNull(row.steals);
  const blocks = numberOrNull(row.blocks);
  const turnovers = numberOrNull(row.turnovers);
  return {
    PTS: points,
    REB: rebounds,
    AST: assists,
    STL: steals,
    BLK: blocks,
    TOV: turnovers,
    PRA: total(points, rebounds, assists),
    PR: total(points, rebounds),
    PA: total(points, assists),
    RA: total(rebounds, assists),
  };
}

function summarizeGames(games: ClaudeGameLog[]): Record<string, number | null> | null {
  const played = games.filter((game) => !game.did_not_play && game.minutes !== null);
  if (!played.length) return null;
  const summary: Record<string, number | null> = { games: played.length };
  for (const field of ["minutes", "points", "rebounds", "assists", "steals", "blocks", "turnovers", "PRA", "PR", "PA", "RA"] as const) {
    summary[field] = average(played.map((game) => (game[field] as number | null) ?? null));
  }
  summary.starts = played.filter((game) => game.started).length;
  return summary;
}

function latestWindow(games: ClaudeGameLog[], count: number): { summary: Record<string, number | null> | null; dnp: number } {
  const slot = games.slice(0, count);
  return { summary: summarizeGames(slot), dnp: slot.filter((game) => game.did_not_play).length };
}

function buildOddsContext(): OddsContext {
  return {
    spread: null,
    spread_team: null,
    home_spread: null,
    away_spread: null,
    total: null,
    moneyline: { away: null, home: null },
    odds_source: "no_disponible",
    back_to_back: { away: false, home: false },
  };
}

// --- Cuotas ESPN (misma lógica que scripts/generar_datos_nba.py) -------------

const ESPN_SCOREBOARD = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard";
const ESPN_SUMMARY = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary";
const ESPN_TEAM_ABBREVIATIONS: Record<string, string> = {
  GS: "GSW",
  NY: "NYK",
  SA: "SAS",
  NO: "NOP",
  UTAH: "UTA",
  PHO: "PHX",
  WSH: "WAS",
  BKL: "BKN",
};

function espnAbbreviation(value: string | null | undefined): string {
  const text = (value ?? "").trim().toUpperCase();
  return ESPN_TEAM_ABBREVIATIONS[text] ?? text;
}

function oddsNumber(value: unknown): number | null {
  if (value === null || value === undefined || value === "") return null;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}

function moneylineToInt(value: unknown): number | null {
  if (value === null || value === undefined || value === "") return null;
  const parsed = Number(String(value).replace("+", "").trim());
  return Number.isFinite(parsed) ? Math.trunc(parsed) : null;
}

function moneylineFromOdds(side: Record<string, unknown> | undefined, moneylines: unknown): number | null {
  if (moneylines && typeof moneylines === "object") {
    const close = (moneylines as Record<string, unknown>).close ?? (moneylines as Record<string, unknown>).open;
    if (close && typeof close === "object") {
      const value = moneylineToInt((close as Record<string, unknown>).odds);
      if (value !== null) return value;
    }
  }
  if (side) return moneylineToInt(side.moneyLine);
  return null;
}

type EspnGame = {
  espnId: string;
  dateEt: string;
  awayAbbr: string;
  homeAbbr: string;
  spread: number | null;
  spreadTeam: string | null;
  total: number | null;
  details: string | null;
  awayMoneyline: number | null;
  homeMoneyline: number | null;
  provider: string;
};

async function fetchEspnGamesForDay(day: string): Promise<EspnGame[]> {
  const url = `${ESPN_SCOREBOARD}?dates=${day.replaceAll("-", "")}&limit=60`;
  try {
    const response = await fetch(url, { cache: "no-store", signal: AbortSignal.timeout(15000) });
    if (!response.ok) return [];
    const payload = (await response.json()) as { events?: Array<Record<string, unknown>> };
    const games: EspnGame[] = [];
    for (const event of payload.events ?? []) {
      const competitions = (event.competitions as Array<Record<string, unknown>> | undefined) ?? [];
      const competition = competitions[0] ?? {};
      const competitors = (competition.competitors as Array<Record<string, unknown>> | undefined) ?? [];
      const away = competitors.find((item) => item.homeAway === "away");
      const home = competitors.find((item) => item.homeAway === "home");
      if (!away || !home) continue;
      const oddsList = (competition.odds as Array<Record<string, unknown>> | undefined) ?? [];
      const odds = oddsList[0] ?? {};
      const provider = odds.provider as Record<string, unknown> | undefined;
      const awayOdds = (odds.awayTeamOdds as Record<string, unknown> | undefined) ?? {};
      const homeOdds = (odds.homeTeamOdds as Record<string, unknown> | undefined) ?? {};
      const awayTeam = ((away.team as Record<string, unknown> | undefined) ?? {}).abbreviation as string | undefined;
      const homeTeam = ((home.team as Record<string, unknown> | undefined) ?? {}).abbreviation as string | undefined;
      const details = typeof odds.details === "string" ? odds.details : null;
      let spreadTeam: string | null = null;
      if (details) spreadTeam = espnAbbreviation(details.split(" ")[0]);
      else if (awayOdds.favorite) spreadTeam = espnAbbreviation(awayTeam);
      else if (homeOdds.favorite) spreadTeam = espnAbbreviation(homeTeam);
      games.push({
        espnId: String(event.id ?? ""),
        dateEt: String(event.date ?? ""),
        awayAbbr: espnAbbreviation(awayTeam),
        homeAbbr: espnAbbreviation(homeTeam),
        spread: oddsNumber(odds.spread),
        spreadTeam,
        total: oddsNumber(odds.overUnder),
        details,
        awayMoneyline: moneylineFromOdds(awayOdds, odds.moneyline ? (odds.moneyline as Record<string, unknown>).away : undefined),
        homeMoneyline: moneylineFromOdds(homeOdds, odds.moneyline ? (odds.moneyline as Record<string, unknown>).home : undefined),
        provider: (provider?.name as string | undefined) ?? "espn",
      });
    }
    return games;
  } catch {
    return [];
  }
}

async function fetchEspnSummaryOdds(eventId: string): Promise<Partial<EspnGame> | null> {
  try {
    const response = await fetch(`${ESPN_SUMMARY}?event=${eventId}`, {
      cache: "no-store",
      signal: AbortSignal.timeout(15000),
    });
    if (!response.ok) return null;
    const payload = (await response.json()) as { pickcenter?: Array<Record<string, unknown>> };
    const pick = payload.pickcenter?.[0];
    if (!pick) return null;
    const provider = pick.provider as Record<string, unknown> | undefined;
    const details = typeof pick.details === "string" ? pick.details : null;
    const pickProvider = (pick.name as string | undefined) ?? (provider?.name as string | undefined) ?? "espn";
    return {
      spread: oddsNumber(pick.spread),
      total: oddsNumber(pick.overUnder),
      details,
      spreadTeam: details ? espnAbbreviation(details.split(" ")[0]) : null,
      awayMoneyline: moneylineFromOdds(pick.awayTeamOdds as Record<string, unknown> | undefined, pick.moneyline ? (pick.moneyline as Record<string, unknown>).away : undefined),
      homeMoneyline: moneylineFromOdds(pick.homeTeamOdds as Record<string, unknown> | undefined, pick.moneyline ? (pick.moneyline as Record<string, unknown>).home : undefined),
      provider: pickProvider,
    };
  } catch {
    return null;
  }
}

async function resolveLiveOdds(
  gameRows: GameRow[],
  teamsById: Map<string, TeamRow>,
  day: string,
): Promise<Map<string, OddsContext>> {
  const result = new Map<string, OddsContext>();
  if (!gameRows.length) return result;
  const candidates: EspnGame[] = [];
  for (const offset of [0, -1, 1]) {
    candidates.push(...(await fetchEspnGamesForDay(addDays(day, offset))));
  }
  const used = new Set<string>();
  for (const game of gameRows) {
    const awayAbbr = teamsById.get(game.away_team_id)?.abbreviation ?? "";
    const homeAbbr = teamsById.get(game.home_team_id)?.abbreviation ?? "";
    let best: { item: EspnGame; diff: number } | null = null;
    for (const item of candidates) {
      if (used.has(item.espnId) || item.awayAbbr !== awayAbbr || item.homeAbbr !== homeAbbr) continue;
      let diff = 0;
      if (game.start_time_utc && item.dateEt) {
        diff = Math.abs(new Date(game.start_time_utc).getTime() - new Date(item.dateEt).getTime()) / 60000;
      }
      if (!best || diff < best.diff) best = { item, diff };
    }
    let odds: Partial<EspnGame> | null = null;
    if (best && best.diff <= 600) {
      used.add(best.item.espnId);
      odds = best.item;
    } else {
      const fallback = candidates.find((item) => item.awayAbbr === awayAbbr && item.homeAbbr === homeAbbr && !used.has(item.espnId));
      if (fallback) {
        used.add(fallback.espnId);
        odds = await fetchEspnSummaryOdds(fallback.espnId);
      }
    }
    if (!odds) continue;
    // ESPN expone `spread` como la línea del LOCAL; se normaliza a favorito negativo.
    const rawSpread = odds.spread ?? null;
    const total = odds.total ?? null;
    if (rawSpread === null && total === null) continue;
    let spreadTeam: string | null = null;
    let homeSpread: number | null = null;
    let awaySpread: number | null = null;
    let favouriteLine: number | null = null;
    if (rawSpread !== null) {
      const details = (odds.details ?? "").toUpperCase();
      spreadTeam =
        (odds.spreadTeam ? espnAbbreviation(odds.spreadTeam) : null) ??
        [awayAbbr, homeAbbr].find((abbr) => abbr && details.startsWith(abbr)) ??
        (rawSpread < 0 ? homeAbbr : awayAbbr);
      homeSpread = round(rawSpread, 1);
      awaySpread = round(-rawSpread, 1);
      favouriteLine = round(-Math.abs(rawSpread), 1);
    }
    result.set(game.external_id, {
      spread: favouriteLine,
      spread_team: spreadTeam,
      home_spread: homeSpread,
      away_spread: awaySpread,
      total: total === null ? null : round(total, 1),
      moneyline: { away: odds.awayMoneyline ?? null, home: odds.homeMoneyline ?? null },
      odds_source: odds.provider ?? "espn",
      back_to_back: { away: false, home: false },
    });
  }
  return result;
}

type PlayerProfile = {
  name?: string | null;
  position?: string | null;
  profile?: {
    position: string | null;
    jersey_number: string | null;
    height: string | null;
    weight: string | null;
    college: string | null;
    country: string | null;
    draft_year: number | null;
    draft_round: number | null;
    draft_number: number | null;
  } | null;
};

function loadProfiles(): Map<string, PlayerProfile> {
  try {
    const raw = readFileSync(resolve(process.cwd(), "public", "jugadores_perfil.json"), "utf8");
    const parsed = JSON.parse(raw) as Record<string, PlayerProfile>;
    return new Map(Object.entries(parsed));
  } catch {
    return new Map();
  }
}

export async function loadClaudeFeed(): Promise<ClaudeFeed> {
  const supabase = await createClient();
  const now = new Date();
  const season = currentSeason(now);
  const today = easternDate(now);

  const [teams, players, seasonStats, finishedGames, finishedStats, injuries, standings] = await Promise.all([
    fetchPagedRows<TeamRow>(async (from, to) => {
      const result = await supabase
        .from("teams")
        .select("id,external_id,name,abbreviation,city,conference,division")
        .order("id")
        .range(from, to);
      return { data: result.data as TeamRow[] | null, error: result.error };
    }),
    fetchPagedRows<PlayerRow>(async (from, to) => {
      const result = await supabase
        .from("players")
        .select("id,external_id,full_name,team_id,position,is_active")
        .eq("is_active", true)
        .order("id")
        .range(from, to);
      return { data: result.data as PlayerRow[] | null, error: result.error };
    }),
    fetchPagedRows<SeasonStatRow>(async (from, to) => {
      const result = await supabase
        .from("player_season_stats")
        .select(
          "player_id,team_id,season,season_type,games_played,minutes_per_game,points_per_game,rebounds_per_game,assists_per_game,steals_per_game,blocks_per_game,turnovers_per_game",
        )
        .eq("season", season)
        .eq("season_type", "Regular Season")
        .order("id")
        .range(from, to);
      return { data: result.data as SeasonStatRow[] | null, error: result.error };
    }),
    fetchPagedRows<GameRow>(async (from, to) => {
      const result = await supabase
        .from("games")
        .select(
          "id,external_id,season,game_date,start_time_utc,status,away_team_id,home_team_id,away_score,home_score",
        )
        .eq("status", "finished")
        .eq("season", season)
        .order("start_time_utc", { ascending: true })
        .range(from, to);
      return { data: result.data as GameRow[] | null, error: result.error };
    }),
    fetchPagedRows<PlayerGameStatRow>(async (from, to) => {
      const result = await supabase
        .from("player_game_stats")
        .select(
          "game_id,player_id,team_id,season,started,did_not_play,minutes,points,rebounds,assists,steals,blocks,turnovers,offensive_rebounds,defensive_rebounds",
        )
        .eq("season", season)
        .order("id")
        .range(from, to);
      return { data: result.data as PlayerGameStatRow[] | null, error: result.error };
    }),
    fetchPagedRows<InjurySnapshotRow>(async (from, to) => {
      if (from > 0) return { data: [], error: null };
      const cutoff = new Date(now.getTime() - 96 * 3600 * 1000).toISOString();
      const result = await supabase
        .from("injury_snapshots")
        .select("player_id,team_id,snapshot_at,status,designation,reason,source,source_url,raw_payload,note_published_at:raw_payload->>date")
        .gte("snapshot_at", cutoff)
        .order("snapshot_at", { ascending: false })
        .range(from, Math.min(to, 999));
      return { data: result.data as InjurySnapshotRow[] | null, error: result.error };
    }),
    fetchPagedRows<StandingRow>(async (from, to) => {
      const result = await supabase
        .from("standings")
        .select(
          "team_id,snapshot_date,conference,conference_rank,division_rank,wins,losses,win_pct,current_streak,home_record,away_record,last_ten_record",
        )
        .eq("season", season)
        .order("snapshot_date", { ascending: false })
        .range(from, to);
      return { data: result.data as StandingRow[] | null, error: result.error };
    }),
  ]);

  const teamsById = new Map(teams.map((team) => [team.id, team]));
  const playersById = new Map(players.map((player) => [player.id, player]));

  // Jornada: hoy en ET; si no hay, la próxima fecha con partidos.
  const warnings: string[] = [
    "Disponibilidad y lesiones provienen del último reporte público de ESPN; no incluye titularidad de partidos que aún no han empezado.",
  ];
  let jornadaDay = today;
  let gameRows: GameRow[] = [];

  async function loadDayGames(day: string, byDateFallback = true): Promise<GameRow[]> {
    const { startUtc, endUtc } = gameDayWindow(day);
    const byWindow = await fetchPagedRows<GameRow>(async (from, to) => {
      const result = await supabase
        .from("games")
        .select(
          "id,external_id,season,game_date,start_time_utc,status,away_team_id,home_team_id,away_score,home_score",
        )
        .gte("start_time_utc", startUtc)
        .lt("start_time_utc", endUtc)
        .order("start_time_utc", { ascending: true })
        .range(from, to);
      return { data: result.data as GameRow[] | null, error: result.error };
    });
    if (byWindow.length || !byDateFallback) return byWindow;
    return fetchPagedRows<GameRow>(async (from, to) => {
      const result = await supabase
        .from("games")
        .select(
          "id,external_id,season,game_date,start_time_utc,status,away_team_id,home_team_id,away_score,home_score",
        )
        .eq("game_date", day)
        .order("start_time_utc", { ascending: true })
        .range(from, to);
      return { data: result.data as GameRow[] | null, error: result.error };
    });
  }

  gameRows = await loadDayGames(today);
  const hasUpcoming = (rows: GameRow[]) => rows.some((row) => row.status === "scheduled" || row.status === "in_progress");
  if (!gameRows.length || !hasUpcoming(gameRows)) {
    for (let offset = 1; offset <= 14; offset += 1) {
      const probe = addDays(today, offset);
      const candidate = await loadDayGames(probe);
      if (candidate.length) {
        if (gameRows.length) {
          warnings.push(`Los partidos del ${today} ya finalizaron; se usa la jornada del ${probe}.`);
        } else {
          warnings.push(`No hay partidos el ${today}; se usa la próxima jornada disponible.`);
        }
        jornadaDay = probe;
        gameRows = candidate;
        break;
      }
    }
  }

  // Back-to-back: ¿jugó el equipo el día anterior (solo ventana ET, sin fallback por fecha UTC)?
  const previous = await loadDayGames(addDays(jornadaDay, -1), false);
  const previousTeams = new Set<string>();
  for (const game of previous) {
    if (game.status === "finished") {
      previousTeams.add(game.away_team_id);
      previousTeams.add(game.home_team_id);
    }
  }

  // Logs por jugador (últimos 15, más reciente primero).
  const countingGames = finishedGames.filter((game) => isCountingSeasonGame(game.external_id));
  const finishedById = new Map(countingGames.map((game) => [game.id, game]));
  const logsByPlayer = new Map<string, ClaudeGameLog[]>();
  for (const row of finishedStats) {
    const game = finishedById.get(row.game_id);
    if (!game) continue;
    // Si el equipo del jugador no coincide con ninguno de los dos del partido no se
    // sabe la localía, el rival ni el resultado: no se adivinan.
    const isHome: boolean | null = row.team_id === game.home_team_id ? true : row.team_id === game.away_team_id ? false : null;
    const opponentId = isHome === null ? null : isHome ? game.away_team_id : game.home_team_id;
    const teamScore = isHome === null ? null : isHome ? game.home_score : game.away_score;
    const opponentScore = isHome === null ? null : isHome ? game.away_score : game.home_score;
    const result = teamScore !== null && opponentScore !== null ? (teamScore > opponentScore ? "W" : teamScore < opponentScore ? "L" : null) : null;
    const values = marketValues(row);
    const minutes = numberOrNull(row.minutes);
    const didNotPlay = row.did_not_play || minutes === null;
    const entry: ClaudeGameLog = {
      game_id: game.external_id,
      date: game.game_date?.slice(0, 10) ?? null,
      team: teamsById.get(row.team_id ?? "")?.abbreviation ?? null,
      opponent: opponentId ? (teamsById.get(opponentId)?.abbreviation ?? null) : null,
      home: isHome,
      result,
      started: row.started,
      minutes,
      points: values.PTS,
      rebounds: values.REB,
      assists: values.AST,
      steals: values.STL,
      blocks: values.BLK,
      turnovers: values.TOV,
      PRA: values.PRA,
      PR: values.PR,
      PA: values.PA,
      RA: values.RA,
      ...(didNotPlay ? { did_not_play: true } : {}),
    };
    const list = logsByPlayer.get(row.player_id) ?? [];
    list.push(entry);
    logsByPlayer.set(row.player_id, list);
  }
  for (const [playerId, games] of logsByPlayer) {
    games.sort((left, right) => `${right.date ?? ""}|${right.game_id}`.localeCompare(`${left.date ?? ""}|${left.game_id}`));
    logsByPlayer.set(playerId, games.slice(0, CLAUDE_FEED_RECENT_GAMES));
  }

  // Logs por equipo.
  const teamLogs = new Map<string, Array<Record<string, unknown>>>();
  for (const game of countingGames) {
    if (game.home_score === null || game.away_score === null) continue;
    const common = { game_id: game.external_id, date: game.game_date.slice(0, 10) };
    const home = {
      ...common,
      opponent: teamsById.get(game.away_team_id)?.abbreviation ?? null,
      home: true,
      result: game.home_score > game.away_score ? "W" : game.home_score < game.away_score ? "L" : "T",
      points_for: game.home_score,
      points_against: game.away_score,
    };
    const away = {
      ...common,
      opponent: teamsById.get(game.home_team_id)?.abbreviation ?? null,
      home: false,
      result: game.away_score > game.home_score ? "W" : game.away_score < game.home_score ? "L" : "T",
      points_for: game.away_score,
      points_against: game.home_score,
    };
    const homeList = teamLogs.get(game.home_team_id) ?? [];
    homeList.push(home);
    teamLogs.set(game.home_team_id, homeList);
    const awayList = teamLogs.get(game.away_team_id) ?? [];
    awayList.push(away);
    teamLogs.set(game.away_team_id, awayList);
  }
  for (const [teamId, games] of teamLogs) {
    games.sort((left, right) => `${String(right.date)}|${String(right.game_id)}`.localeCompare(`${String(left.date)}|${String(left.game_id)}`));
    teamLogs.set(teamId, games.slice(0, CLAUDE_FEED_RECENT_GAMES));
  }

  // Lesiones: último snapshot por jugador, separando ESPN y NBA Official.
  const latestInjuryByPlayer = new Map<string, InjurySnapshotRow & { previous_status: string | null }>();
  const latestOfficialByPlayer = new Map<string, InjurySnapshotRow>();
  const latestEspnByPlayer = new Map<string, InjurySnapshotRow & { previous_status: string | null }>();
  for (const row of injuries) {
    const isOfficial = String(row.source ?? "").toLowerCase() === "nba_official";
    if (isOfficial) {
      const existingOfficial = latestOfficialByPlayer.get(row.player_id);
      if (!existingOfficial || String(row.snapshot_at) > String(existingOfficial.snapshot_at)) {
        latestOfficialByPlayer.set(row.player_id, row);
      }
      continue;
    }
    const existing = latestEspnByPlayer.get(row.player_id);
    if (!existing) {
      latestEspnByPlayer.set(row.player_id, { ...row, previous_status: null });
    } else if (existing.previous_status === null && existing.snapshot_at !== row.snapshot_at) {
      existing.previous_status = row.status;
    }
  }
  for (const [playerId, row] of latestEspnByPlayer) latestInjuryByPlayer.set(playerId, row);
  // Rival de cada equipo en la jornada (cualquier estado) y catálogo para detectar rivales en las notas.
  const dayOpponents = new Map<string, string>();
  for (const game of gameRows) {
    const away = teamsById.get(game.away_team_id)?.abbreviation;
    const home = teamsById.get(game.home_team_id)?.abbreviation;
    if (away && home) {
      dayOpponents.set(away, home);
      dayOpponents.set(home, away);
    }
  }
  const teamsIndex = [...teamsById.values()];
  const assess = (row: InjurySnapshotRow, teamAbbreviation: string | null, opponent: string | null): InjuryAssessment =>
    assessInjuryNote({
      status: row.status,
      reason: row.reason,
      now_utc: now.toISOString(),
      note_published_at: row.note_published_at ?? null,
      game_day: jornadaDay,
      team_abbreviation: teamAbbreviation,
      upcoming_opponent: opponent,
      teams: teamsIndex,
    });
  // Fila oficial (partido/equipo/fecha) guardada en `raw_payload.row`.
  const officialRowFor = (row: InjurySnapshotRow | undefined): OfficialRowInput | null => {
    if (!row) return null;
    const payload = (row.raw_payload ?? {}) as Record<string, unknown>;
    const inner = (payload.row ?? {}) as Record<string, unknown>;
    const report = (payload.report ?? {}) as Record<string, unknown>;
    const scalar = (value: unknown) => (typeof value === "string" && value.trim() !== "" ? value.trim() : null);
    return {
      player_name: scalar(inner.player_name),
      team: scalar(inner.team),
      status: scalar(inner.status) ?? row.status,
      reason: scalar(inner.reason) ?? row.reason,
      game_date: scalar(inner.game_date),
      game_time_et: scalar(inner.game_time_et),
      matchup: scalar(inner.matchup),
      away_abbr: scalar(inner.away_abbr),
      home_abbr: scalar(inner.home_abbr),
      report_published_at: scalar(report.report_published_at) ?? row.snapshot_at,
      source_url: scalar(report.source_url) ?? row.source_url,
      report_time_et: scalar(report.report_time_et),
    };
  };

  const injuryReports = [
    ...[...latestInjuryByPlayer.values()]
      .filter((row) => !isAvailableStatus(row.status))
      .map((row) => {
        const teamAbbreviation = teamsById.get(row.team_id ?? "")?.abbreviation ?? null;
        const official = latestOfficialByPlayer.get(row.player_id);
        const officialRow = official ? officialRowFor(official) : null;
        return {
          name: playersById.get(row.player_id)?.full_name ?? "Jugador no disponible",
          player_id: playersById.get(row.player_id)?.external_id ?? null,
          team: teamAbbreviation,
          status: row.status,
          detail: describeStatus(row.status),
          reason: row.reason,
          updated_at: row.snapshot_at,
          source: row.source,
          assessment: assess(row, teamAbbreviation, teamAbbreviation ? (dayOpponents.get(teamAbbreviation) ?? null) : null),
          official_status: officialRow?.status ?? null,
          official_matchup: officialRow?.matchup ?? null,
        };
      }),
    // Filas oficiales de jugadores que ESPN no reporta (p. ej. Out/Questionable
    // en el reporte NBA) o cuyo estado oficial difiere del de ESPN.
    ...[...latestOfficialByPlayer.values()]
      .filter((official) => {
        const espn = latestEspnByPlayer.get(official.player_id);
        const officialRow = officialRowFor(official);
        if (!officialRow || officialRow.status === "Available") return false;
        return !espn || espn.status !== officialRow.status;
      })
      .map((official) => {
        const officialRow = officialRowFor(official)!;
        const teamAbbreviation = teamsById.get(official.team_id ?? "")?.abbreviation ?? null;
        const officialAssessment: InjuryAssessment | null = assessInjuryNote({
          status: officialRow.status ?? "Unknown",
          reason: officialRow.reason ?? null,
          now_utc: now.toISOString(),
          note_published_at: officialRow.report_published_at ?? null,
          game_day: jornadaDay,
          team_abbreviation: teamAbbreviation,
          upcoming_opponent: teamAbbreviation ? (dayOpponents.get(teamAbbreviation) ?? null) : null,
          teams: teamsIndex,
        });
        return {
          name: playersById.get(official.player_id)?.full_name ?? "Jugador no disponible",
          player_id: playersById.get(official.player_id)?.external_id ?? null,
          team: teamAbbreviation,
          status: officialRow.status ?? "Unknown",
          detail: describeStatus(officialRow.status ?? "Unknown"),
          reason: officialRow.reason ?? null,
          updated_at: official.snapshot_at,
          source: official.source,
          assessment: officialAssessment,
          official_status: officialRow.status ?? null,
          official_matchup: officialRow.matchup ?? null,
        };
      }),
  ].sort((left, right) => (left.team ?? "").localeCompare(right.team ?? "") || (left.name ?? "").localeCompare(right.name ?? ""));

  // Próximo partido por equipo.
  const upcomingByTeam = new Map<string, { game: GameRow; opponent: TeamRow | undefined }>();
  for (const game of gameRows) {
    if (game.status !== "scheduled" && game.status !== "in_progress") continue;
    if (!upcomingByTeam.has(game.home_team_id)) {
      upcomingByTeam.set(game.home_team_id, { game, opponent: teamsById.get(game.away_team_id) });
    }
    if (!upcomingByTeam.has(game.away_team_id)) {
      upcomingByTeam.set(game.away_team_id, { game, opponent: teamsById.get(game.home_team_id) });
    }
  }

  const seasonStatsByPlayer = new Map<string, SeasonStatRow>();
  for (const row of seasonStats) {
    if (!seasonStatsByPlayer.has(row.player_id)) seasonStatsByPlayer.set(row.player_id, row);
  }

  const profiles = loadProfiles();

  const playersPayload = players
    .filter((player) => player.team_id && teamsById.has(player.team_id))
    .map((player) => {
      const team = teamsById.get(player.team_id as string) as TeamRow;
      const matchup = upcomingByTeam.get(team.id);
      const games = logsByPlayer.get(player.id) ?? [];
      const seasonRow = seasonStatsByPlayer.get(player.id);
      const injury = latestInjuryByPlayer.get(player.id);
      const officialInjury = latestOfficialByPlayer.get(player.id);
      const officialRow = officialRowFor(officialInjury);
      const last5 = latestWindow(games, 5);
      const last10 = latestWindow(games, 10);
      const last15 = latestWindow(games, 15);
      const seasonValues = {
        games: seasonRow?.games_played ?? null,
        minutes: numberOrNull(seasonRow?.minutes_per_game),
        points: numberOrNull(seasonRow?.points_per_game),
        rebounds: numberOrNull(seasonRow?.rebounds_per_game),
        assists: numberOrNull(seasonRow?.assists_per_game),
        steals: numberOrNull(seasonRow?.steals_per_game),
        blocks: numberOrNull(seasonRow?.blocks_per_game),
        turnovers: numberOrNull(seasonRow?.turnovers_per_game),
      };
      return {
        player_id: player.external_id,
        name: player.full_name,
        position: player.position ?? profiles.get(String(player.external_id))?.position ?? null,
        team: { team_id: team.external_id, name: team.name, abbreviation: team.abbreviation },
        opponent: matchup?.opponent
          ? { team_id: matchup.opponent.external_id, name: matchup.opponent.name, abbreviation: matchup.opponent.abbreviation }
          : null,
        home: matchup ? matchup.game.home_team_id === team.id : null,
        game_id: matchup?.game.external_id ?? null,
        plays_today: Boolean(matchup),
        availability: (() => {
          if (!injury && !officialInjury) {
            return {
              status: "unknown", available: null, available_confirmed: null,
              availability_status: "Unknown", confidence: "sin_confirmacion", presence: "unknown",
              conflict: false, conflict_reason: null, pick_eligible: false,
              sources: [], validation_notes: ["sin_fuente"],
              detail: "Sin reporte de lesiones", source: null, updated_at: null, previous_status: null, assessment: null,
            };
          }
          const assessment = injury && !isAvailableStatus(injury.status)
            ? assess(injury, team.abbreviation, dayOpponents.get(team.abbreviation) ?? null)
            : null;
          const espnSource = injury ? {
            source: "espn",
            status: injury.status,
            designation: injury.designation,
            reason: injury.reason,
            source_url: injury.source_url,
            snapshot_at: injury.snapshot_at,
            note_published_at: injury.note_published_at ?? null,
            freshness: assessment?.freshness ?? null,
            reliability: assessment?.reliability ?? null,
            valid_for_game: injury.status !== "Unknown",
            validation_notes: injury.status === "Unknown" ? ["sin_reporte_espn"] : [],
          } : null;
          const gameContext = matchup ? {
            game_id: matchup.game.external_id,
            away: { abbreviation: teamsById.get(matchup.game.away_team_id)?.abbreviation ?? null },
            home: { abbreviation: teamsById.get(matchup.game.home_team_id)?.abbreviation ?? null },
            start_time_utc: matchup.game.start_time_utc,
          } : null;
          const combined = buildCombinedAvailability({
            espn: espnSource,
            official: officialRow,
            player: {
              player_id: player.external_id,
              name: player.full_name,
              team: { abbreviation: team.abbreviation, name: team.name },
              opponent: matchup?.opponent ? { abbreviation: matchup.opponent.abbreviation } : null,
            },
            game: gameContext,
            gameDay: jornadaDay,
            now,
          });
          const baseRow = officialInjury ?? injury;
          const combinedStatus = combined.status;
          // Cuando el estado combinado es Unknown (validaci\u00f3n fallida, conflicto,
          // reporte posterior al inicio...), el campo legacy `status` NO debe
          // mostrar un Available oficial sin confirmar: se usa el estado ESPN
          // (o Unknown). `official_status` conserva el estado oficial crudo.
          const legacyStatus = combinedStatus === "Unknown"
            ? (injury?.status ?? "Unknown")
            : combinedStatus;
          return {
            // Campos originales (compatibilidad).
            status: legacyStatus,
            available: legacyStatus === "Available",
            available_confirmed: combined.available_confirmed,
            detail: describeStatus(legacyStatus),
            designation: bestDesignation(combinedStatus, injury?.designation ?? null),
            reason: baseRow?.reason ?? null,
            source: baseRow?.source ?? null,
            source_url: baseRow?.source_url ?? null,
            updated_at: baseRow?.snapshot_at ?? null,
            previous_status: injury?.previous_status ?? null,
            assessment,
            // Campos combinados/nuevos (aditivos).
            availability_status: combinedStatus,
            confidence: combined.confidence,
            presence: combined.presence,
            conflict: combined.conflict,
            conflict_reason: combined.conflict_reason,
            pick_eligible: combined.pick_eligible,
            sources: combined.sources,
            freshness: combined.freshness,
            reliability: combined.reliability,
            validation_notes: combined.validation_notes,
            espn_status: injury?.status ?? null,
            official_status: officialRow?.status ?? null,
            official_matchup: officialRow?.matchup ?? null,
            official_game_date: officialRow?.game_date ?? null,
          };
        })(),
        season: {
          ...seasonValues,
          PRA: total(seasonValues.points, seasonValues.rebounds, seasonValues.assists),
          PR: total(seasonValues.points, seasonValues.rebounds),
          PA: total(seasonValues.points, seasonValues.assists),
          RA: total(seasonValues.rebounds, seasonValues.assists),
        },
        season_type: "Regular Season",
        last_5: last5.summary,
        last_10: last10.summary,
        last_15: last15.summary,
        dnp_last_15: last15.dnp,
        last_15_games: games,
      };
    })
    .sort((left, right) => Number(right.plays_today) - Number(left.plays_today) || left.team.name.localeCompare(right.team.name) || left.name.localeCompare(right.name));

  const latestStandingByTeam = new Map<string, StandingRow>();
  for (const row of standings) {
    if (!latestStandingByTeam.has(row.team_id)) latestStandingByTeam.set(row.team_id, row);
  }

  const teamsPayload = teams
    .map((team) => {
      const recent = (teamLogs.get(team.id) ?? []).slice(0, CLAUDE_FEED_RECENT_GAMES);
      const pointsFor = average(recent.map((game) => numberOrNull(game.points_for as number | null)));
      const pointsAgainst = average(recent.map((game) => numberOrNull(game.points_against as number | null)));
      const standing = latestStandingByTeam.get(team.id);
      return {
        team_id: team.external_id,
        name: team.name,
        abbreviation: team.abbreviation,
        conference: team.conference,
        division: team.division,
        standing: standing
          ? {
            snapshot_date: standing.snapshot_date,
            conference_rank: standing.conference_rank,
            division_rank: standing.division_rank,
            wins: standing.wins,
            losses: standing.losses,
            win_pct: standing.win_pct,
            current_streak: standing.current_streak,
            home_record: standing.home_record,
            away_record: standing.away_record,
            last_ten_record: standing.last_ten_record,
          }
          : null,
        last_15: {
          games: recent.length,
          wins: recent.filter((game) => game.result === "W").length,
          losses: recent.filter((game) => game.result === "L").length,
          points_for: pointsFor,
          points_against: pointsAgainst,
          net_points: pointsFor !== null && pointsAgainst !== null ? round(pointsFor - pointsAgainst) : null,
        },
        last_15_games: recent,
      };
    })
    .sort((left, right) => left.name.localeCompare(right.name));

  const liveOdds = await resolveLiveOdds(gameRows, teamsById, jornadaDay);
  if (gameRows.length && !liveOdds.size) {
    warnings.push(
      "Cuotas (spread/total) no disponibles para esta jornada: ESPN no publicó líneas para estos partidos.",
    );
  }

  const gamesPayload = gameRows.map((game) => {
    const away = teamsById.get(game.away_team_id);
    const home = teamsById.get(game.home_team_id);
    const odds = liveOdds.get(game.external_id) ?? buildOddsContext();
    return {
      game_id: game.external_id,
      date: game.game_date?.slice(0, 10) ?? null,
      start_time_utc: game.start_time_utc,
      status: game.status,
      away: {
        team_id: away?.external_id ?? 0,
        name: away?.name ?? "",
        abbreviation: away?.abbreviation ?? "",
        city: away?.city ?? "",
        home: false as const,
      },
      home: {
        team_id: home?.external_id ?? 0,
        name: home?.name ?? "",
        abbreviation: home?.abbreviation ?? "",
        city: home?.city ?? "",
        home: true as const,
      },
      score: { away: game.away_score, home: game.home_score },
      context: {
        ...odds,
        back_to_back: {
          away: previousTeams.has(game.away_team_id),
          home: previousTeams.has(game.home_team_id),
        },
      },
    };
  });

  return {
    schema_version: CLAUDE_FEED_SCHEMA_VERSION,
    generated_at_utc: now.toISOString(),
    date: jornadaDay,
    timezone: NBA_TIME_ZONE,
    season,
    status: gamesPayload.length ? (playersPayload.length ? "ok" : "sin_jugadores") : "sin_partidos",
    source: {
      supabase: "games, players, player_game_stats, player_season_stats, injury_snapshots, standings",
      nba_api: null,
      odds: liveOdds.size ? "ESPN scoreboard/summary" : null,
      live: "api/datos (Next.js en tiempo real)",
    },
    games: gamesPayload,
    injuries: injuryReports,
    players: playersPayload,
    teams: teamsPayload,
    warnings,
  };
}

function summarizeTriple(summary: Record<string, unknown> | null | undefined): string {
  if (!summary) return "n/d";
  const values = [summary.points, summary.rebounds, summary.assists];
  return values.map((value) => (typeof value === "number" ? String(value) : "-")).join("/");
}

export function buildClaudeSummary(data: ClaudeFeed): string {
  const lines = [
    "BET NBA Analytics - Resumen para Claude",
    `Generado (UTC): ${data.generated_at_utc}`,
    `Jornada: ${data.date} (${data.timezone})`,
    `Estado: ${data.status} · Partidos: ${data.games.length} · Jugadores: ${data.players.length} · Lesiones: ${data.injuries.length}`,
    "",
  ];
  if (!data.games.length) {
    lines.push("No hay partidos disponibles para la jornada.");
    return lines.join("\n") + "\n";
  }
  lines.push("PARTIDOS (hora UTC)");
  for (const game of data.games) {
    const b2b = game.context.back_to_back;
    const ctx = game.context;
    const spreadText = ctx.spread === null ? "n/d" : `${ctx.spread_team ?? "?"} ${ctx.spread > 0 ? "+" : ""}${ctx.spread}`;
    const totalText = ctx.total === null ? "n/d" : String(ctx.total);
    const mlText = ctx.moneyline.away !== null && ctx.moneyline.home !== null ? `${game.away.abbreviation} ${ctx.moneyline.away} / ${game.home.abbreviation} ${ctx.moneyline.home}` : "n/d";
    lines.push(
      `- ${game.game_id} | ${game.away.abbreviation} @ ${game.home.abbreviation} | ${game.start_time_utc ?? "hora n/d"} | ${game.status} | Spread ${spreadText} | Total ${totalText} | ML ${mlText} | B2B ${game.away.abbreviation}=${b2b.away ? "si" : "no"} ${game.home.abbreviation}=${b2b.home ? "si" : "no"}`,
    );
  }
  lines.push("", "LESIONES / DISPONIBILIDAD (último reporte por jugador)");
  if (!data.injuries.length) lines.push("- Sin lesiones reportadas.");
  lines.push(
    "Fiabilidad de cada nota: confirmado = estado y texto coinciden y la nota es vigente; incierto = contradicción, nota sin fecha verificable o texto de recuperación; desactualizado = la nota habla de otro día/rival o es antigua.",
  );
  for (const injury of data.injuries) {
    const reasons = injury.assessment.reasons.join(", ");
    lines.push(
      `- ${injury.name} (${injury.team ?? "—"}) | ${injury.detail} | ${injury.reason ?? "sin motivo"} | snapshot ${injury.updated_at ?? "sin hora"} | nota publicada: ${injury.assessment.note_published_at ?? "fecha n/d"} | fiabilidad: ${injury.assessment.reliability}${reasons ? ` (${reasons})` : ""}`,
    );
  }
  lines.push("", "JUGADORES — TEMPORADA, ÚLTIMOS 5/10/15 Y PARTIDO A PARTIDO (últimos 15)");
  for (const player of data.players) {
    const team = (player.team as { abbreviation?: string } | undefined)?.abbreviation ?? "—";
    const opponent = (player.opponent as { abbreviation?: string } | null)?.abbreviation ?? "—";
    const home = player.home as boolean | null;
    const side = home === true ? "local" : home === false ? "visitante" : "localía n/d";
    const availabilityData = player.availability as { detail?: string; assessment?: InjuryAssessment | null } | undefined;
    const availability = availabilityLabel(availabilityData?.detail, availabilityData?.assessment);
    lines.push(
      `- ${String(player.name)} | ${team} vs ${opponent} (${side}) | ${availability} | Temporada ${summarizeTriple(player.season as Record<string, unknown>)} PTS/REB/AST | 5J ${summarizeTriple(player.last_5 as Record<string, unknown> | null)} | 10J ${summarizeTriple(player.last_10 as Record<string, unknown> | null)} | 15J ${summarizeTriple(player.last_15 as Record<string, unknown> | null)}`,
    );
    for (const game of (player.last_15_games as ClaudeGameLog[] | undefined) ?? []) {
      if (game.did_not_play) {
        lines.push(`    ${game.date} [${game.team ?? "?"}] vs ${game.opponent ?? "?"} | NO JUGÓ`);
        continue;
      }
      const location = game.home === true ? "L" : game.home === false ? "V" : "-";
      lines.push(
        `    ${game.date} [${game.team ?? "?"}] vs ${game.opponent ?? "?"} (${location}) | ${game.started ? "TITULAR" : "SUPLENTE"} | MIN ${game.minutes} | PTS ${game.points} REB ${game.rebounds} AST ${game.assists} | STL ${game.steals} BLK ${game.blocks} TOV ${game.turnovers} | PRA ${game.PRA} PR ${game.PR} PA ${game.PA} RA ${game.RA}`,
      );
    }
  }
  if (data.warnings.length) {
    lines.push("", "AVISOS");
    for (const warning of data.warnings) lines.push(`- ${warning}`);
  }
  return lines.join("\n") + "\n";
}
