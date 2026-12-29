/**
 * Lógica pura de tendencias (sin red, sin Supabase, sin Next) para poder
 * probarla con `node --test`.
 */
import {
  MARKET_OPTIONS,
  average,
  standardDeviation,
  summarizeMarket,
  type MarketKey,
  type MarketSummary,
} from "./trend-metrics.ts";

export type TrendGameStatRow = {
  game_id: string;
  player_id: string;
  team_id: string;
  season: string;
  points: number | null;
  rebounds: number | null;
  assists: number | null;
  steals: number | null;
  blocks: number | null;
  minutes: number | null;
  started: boolean;
  did_not_play: boolean;
};

export type TrendGameRow = {
  id: string;
  external_id: string;
  game_date: string;
  start_time_utc: string | null;
  status: string;
  season: string;
};

export type TrendSeasonStatRow = {
  player_id: string;
  team_id: string;
  season: string;
  season_type: string;
  points_per_game: number | null;
  rebounds_per_game: number | null;
  assists_per_game: number | null;
  steals_per_game: number | null;
  blocks_per_game: number | null;
};

export type TrendPlayerRow = {
  id: string;
  external_id: number;
  full_name: string;
  position: string | null;
  team_id: string | null;
};

export type TrendTeamRow = {
  id: string;
  external_id: number;
  name: string;
  abbreviation: string;
};

export type TrendGameValue = {
  gameId: string;
  gameDate: string;
  startTimeUtc: string | null;
  teamId: string;
  minutes: number | null;
  started: boolean;
  values: Record<MarketKey, number | null>;
};

/**
 * Un partido cuenta para tendencias de temporada regular/playoffs/Cup
 * (prefijos NBA 002/004/006). Excluye pretemporada (001) y All-Star (003).
 */
export function isCountingGame(externalId: string): boolean {
  const text = String(externalId ?? "");
  if (/^00[1-6]\d{7}$/.test(text)) {
    return /^00[246]/.test(text);
  }
  return true;
}

export function marketValues(
  row: Pick<TrendGameStatRow, "points" | "rebounds" | "assists" | "steals" | "blocks">,
): Record<MarketKey, number | null> {
  const points = row.points;
  const rebounds = row.rebounds;
  const assists = row.assists;
  const pra =
    points === null || rebounds === null || assists === null
      ? null
      : points + rebounds + assists;
  const pr = points === null || rebounds === null ? null : points + rebounds;
  const pa = points === null || assists === null ? null : points + assists;
  const ra = rebounds === null || assists === null ? null : rebounds + assists;
  return {
    PTS: points,
    REB: rebounds,
    AST: assists,
    STL: row.steals,
    BLK: row.blocks,
    PRA: pra,
    PR: pr,
    PA: pa,
    RA: ra,
  };
}

export function compareGameValuesChronological(
  left: TrendGameValue,
  right: TrendGameValue,
): number {
  // Orden cronológico real por instante UTC de inicio (más reciente primero).
  // Si empatan exactamente, se desempata por game_id solo por estabilidad.
  const leftInstant = left.startTimeUtc ?? left.gameDate;
  const rightInstant = right.startTimeUtc ?? right.gameDate;
  const instantComparison = rightInstant.localeCompare(leftInstant);
  return instantComparison !== 0
    ? instantComparison
    : right.gameId.localeCompare(left.gameId);
}

export type TrendPlayerComputed = {
  id: string;
  externalId: number;
  name: string;
  position: string | null;
  teamId: string | null;
  teamName: string | null;
  teamAbbreviation: string | null;
  teamExternalId: number | null;
  season: string;
  gameCount: number;
  metrics: Record<MarketKey, MarketSummary>;
  seasonAverage: Record<MarketKey, number | null>;
  recentSeries: Record<MarketKey, number[]>;
  seasonSeries: Record<MarketKey, number[]>;
  teamSeries: Array<{
    teamId: string;
    teamAbbreviation: string | null;
    games: number;
    recentSeries: Record<MarketKey, number[]>;
    seasonSeries: Record<MarketKey, number[]>;
  }>;
  minutesAverage5: number | null;
  minutesAverage10: number | null;
  minutesSeasonAverage: number | null;
  minutesStandardDeviation: number | null;
  startsLast10: number;
  gamesLast10: number;
};

function seasonAverageForMarket(
  market: MarketKey,
  seasonRow: TrendSeasonStatRow | undefined,
  gameValues: number[],
): number | null {
  if (seasonRow) {
    const p = seasonRow.points_per_game;
    const r = seasonRow.rebounds_per_game;
    const a = seasonRow.assists_per_game;
    const source: Partial<Record<MarketKey, number | null>> = {
      PTS: p,
      REB: r,
      AST: a,
      STL: seasonRow.steals_per_game,
      BLK: seasonRow.blocks_per_game,
      PRA: p === null || r === null || a === null ? null : p + r + a,
      PR: p === null || r === null ? null : p + r,
      PA: p === null || a === null ? null : p + a,
      RA: r === null || a === null ? null : r + a,
    };
    const value = source[market] ?? null;
    if (typeof value === "number" && Number.isFinite(value)) {
      return value;
    }
  }
  return average(gameValues);
}

/**
 * Construye las métricas de tendencia de un jugador a partir de sus partidos.
 * `gameValues` pueden venir desordenados: se ordenan por `start_time_utc`.
 */
export function computeTrendDetails(
  player: TrendPlayerRow,
  season: string,
  gameValues: TrendGameValue[],
  seasonRows: TrendSeasonStatRow[],
  teamsById: Map<string, TrendTeamRow>,
): TrendPlayerComputed {
  const ordered = [...gameValues].sort(compareGameValuesChronological);
  const recent = ordered.slice(0, 15);
  const seasonRow = seasonRows.length === 1 ? seasonRows[0] : undefined;
  const teamId =
    player.team_id ?? recent.find((value) => value.teamId)?.teamId ?? null;
  const team = teamId ? teamsById.get(teamId) : undefined;

  const metrics = {} as Record<MarketKey, MarketSummary>;
  const recentSeries = {} as Record<MarketKey, number[]>;
  const seasonSeries = {} as Record<MarketKey, number[]>;
  const seasonAverage = {} as Record<MarketKey, number | null>;

  for (const option of MARKET_OPTIONS) {
    const market = option.key;
    const recentValues = recent
      .map((value) => value.values[market])
      .filter((value): value is number => value !== null);
    const allValues = ordered
      .map((value) => value.values[market])
      .filter((value): value is number => value !== null);
    metrics[market] = summarizeMarket(recentValues);
    recentSeries[market] = recentValues;
    seasonSeries[market] = allValues;
    seasonAverage[market] = seasonAverageForMarket(market, seasonRow, allValues);
  }

  const byTeam = new Map<string, TrendGameValue[]>();
  for (const value of ordered) {
    const list = byTeam.get(value.teamId) ?? [];
    list.push(value);
    byTeam.set(value.teamId, list);
  }
  const teamSeries = [...byTeam.entries()]
    .map(([teamOfSeries, values]) => {
      const recentForTeam = values.slice(0, 15);
      const recentByMarket = {} as Record<MarketKey, number[]>;
      const seasonByMarket = {} as Record<MarketKey, number[]>;
      for (const option of MARKET_OPTIONS) {
        const market = option.key;
        recentByMarket[market] = recentForTeam
          .map((value) => value.values[market])
          .filter((value): value is number => value !== null);
        seasonByMarket[market] = values
          .map((value) => value.values[market])
          .filter((value): value is number => value !== null);
      }
      return {
        teamId: teamOfSeries,
        teamAbbreviation: teamsById.get(teamOfSeries)?.abbreviation ?? null,
        games: values.length,
        recentSeries: recentByMarket,
        seasonSeries: seasonByMarket,
      };
    })
    .sort((left, right) => right.games - left.games);

  const minutes = (rows: TrendGameValue[]) =>
    rows
      .map((value) => value.minutes)
      .filter((value): value is number => value !== null);

  return {
    id: player.id,
    externalId: player.external_id,
    name: player.full_name,
    position: player.position,
    teamId,
    teamName: team?.name ?? null,
    teamAbbreviation: team?.abbreviation ?? null,
    teamExternalId: team?.external_id ?? null,
    season,
    gameCount: ordered.length,
    metrics,
    seasonAverage,
    recentSeries,
    seasonSeries,
    teamSeries,
    minutesAverage5: average(minutes(recent.slice(0, 5))),
    minutesAverage10: average(minutes(recent.slice(0, 10))),
    minutesSeasonAverage: average(minutes(ordered)),
    minutesStandardDeviation: standardDeviation(minutes(recent)),
    startsLast10: recent.slice(0, 10).filter((value) => value.started).length,
    gamesLast10: recent.slice(0, 10).length,
  };
}
