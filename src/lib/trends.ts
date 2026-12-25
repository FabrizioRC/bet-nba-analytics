import { createClient } from "@/lib/server";
import {
  MARKET_OPTIONS,
  average,
  standardDeviation,
  summarizeMarket,
  type MarketKey,
  type MarketSummary,
} from "@/lib/trend-metrics";

type PageResult<T> = {
  data: T[] | null;
  error: { message: string } | null;
};

type PlayerRow = {
  id: string;
  external_id: number;
  full_name: string;
  position: string | null;
  team_id: string | null;
};

type TeamRow = {
  id: string;
  external_id: number;
  name: string;
  abbreviation: string;
};

type GameRow = {
  id: string;
  game_date: string;
  status: string;
  season: string;
};

type PlayerGameStatRow = {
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

type SeasonStatRow = {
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

type InjurySnapshotRow = {
  player_id: string;
  team_id: string | null;
  snapshot_at: string;
  status: string;
  designation: string | null;
  reason: string | null;
  source: string;
  source_url: string | null;
};

type GameValue = {
  gameId: string;
  gameDate: string;
  teamId: string;
  minutes: number | null;
  started: boolean;
  values: Record<MarketKey, number | null>;
};

export type TrendPlayer = {
  id: string;
  externalId: number;
  name: string;
  position: string | null;
  teamId: string | null;
  teamName: string | null;
  teamAbbreviation: string | null;
  teamExternalId: number | null;
  injury: {
    status: string;
    designation: string | null;
    reason: string | null;
    snapshotAt: string;
    source: string;
    sourceUrl: string | null;
    previousStatus: string | null;
  } | null;
  season: string;
  gameCount: number;
  metrics: Record<MarketKey, MarketSummary>;
  seasonAverage: Record<MarketKey, number | null>;
  recentSeries: Record<MarketKey, number[]>;
  seasonSeries: Record<MarketKey, number[]>;
  minutesAverage5: number | null;
  minutesAverage10: number | null;
  minutesSeasonAverage: number | null;
  minutesStandardDeviation: number | null;
  startsLast10: number;
  gamesLast10: number;
};

export type TrendData = {
  players: TrendPlayer[];
  seasons: string[];
  teams: Array<{ id: string; externalId: number; name: string; abbreviation: string }>;
  positions: string[];
};

const PAGE_SIZE = 1000;

async function fetchPagedRows<T>(
  fetchPage: (from: number, to: number) => Promise<PageResult<T>>,
): Promise<T[]> {
  const rows: T[] = [];
  let start = 0;

  while (true) {
    const end = start + PAGE_SIZE - 1;
    const result = await fetchPage(start, end);
    if (result.error) {
      throw new Error(result.error.message);
    }
    const page = result.data ?? [];
    rows.push(...page);
    if (page.length < PAGE_SIZE) {
      break;
    }
    start += PAGE_SIZE;
  }

  return rows;
}

function marketValues(
  row: PlayerGameStatRow,
): Record<MarketKey, number | null> {
  const points = row.points;
  const rebounds = row.rebounds;
  const assists = row.assists;
  const pra =
    points === null || rebounds === null || assists === null
      ? null
      : points + rebounds + assists;
  const pr =
    points === null || rebounds === null ? null : points + rebounds;
  const pa =
    points === null || assists === null ? null : points + assists;
  const ra =
    rebounds === null || assists === null ? null : rebounds + assists;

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

function numberOrNull(value: number | null): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function seasonAverageForMarket(
  market: MarketKey,
  seasonRow: SeasonStatRow | undefined,
  gameValues: number[],
): number | null {
  if (seasonRow) {
    const source: Partial<Record<MarketKey, number | null>> = {
      PTS: seasonRow.points_per_game,
      REB: seasonRow.rebounds_per_game,
      AST: seasonRow.assists_per_game,
      STL: seasonRow.steals_per_game,
      BLK: seasonRow.blocks_per_game,
      PRA:
        seasonRow.points_per_game === null ||
        seasonRow.rebounds_per_game === null ||
        seasonRow.assists_per_game === null
          ? null
          : seasonRow.points_per_game +
            seasonRow.rebounds_per_game +
            seasonRow.assists_per_game,
      PR:
        seasonRow.points_per_game === null ||
        seasonRow.rebounds_per_game === null
          ? null
          : seasonRow.points_per_game + seasonRow.rebounds_per_game,
      PA:
        seasonRow.points_per_game === null ||
        seasonRow.assists_per_game === null
          ? null
          : seasonRow.points_per_game + seasonRow.assists_per_game,
      RA:
        seasonRow.rebounds_per_game === null ||
        seasonRow.assists_per_game === null
          ? null
          : seasonRow.rebounds_per_game + seasonRow.assists_per_game,
    };
    const value = numberOrNull(source[market] ?? null);
    if (value !== null) {
      return value;
    }
  }
  return average(gameValues);
}

function buildTrendPlayer(
  player: PlayerRow,
  season: string,
  gameValues: GameValue[],
  seasonRows: SeasonStatRow[],
  teamsById: Map<string, TeamRow>,
  injury: TrendPlayer["injury"],
): TrendPlayer {
  const ordered = [...gameValues].sort((left, right) => {
    const dateComparison = right.gameDate.localeCompare(left.gameDate);
    return dateComparison !== 0
      ? dateComparison
      : right.gameId.localeCompare(left.gameId);
  });
  const recent = ordered.slice(0, 15);
  const seasonRow =
    seasonRows.length === 1 ? seasonRows[0] : undefined;
  const teamId =
    player.team_id ?? recent.find((value) => value.teamId)?.teamId ?? null;
  const team = teamId ? teamsById.get(teamId) : undefined;

  const metrics = {} as Record<MarketKey, MarketSummary>;
  const recentSeries = {} as Record<MarketKey, number[]>;
  const seasonSeries = {} as Record<MarketKey, number[]>;
  const seasonAverageValues = {} as Record<MarketKey, number | null>;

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
    seasonAverageValues[market] = seasonAverageForMarket(
      market,
      seasonRow,
      allValues,
    );
  }

  return {
    id: player.id,
    externalId: player.external_id,
    name: player.full_name,
    position: player.position,
    teamId,
    teamName: team?.name ?? null,
    teamAbbreviation: team?.abbreviation ?? null,
    teamExternalId: team?.external_id ?? null,
    injury,
    season,
    gameCount: ordered.length,
    metrics,
    seasonAverage: seasonAverageValues,
    recentSeries,
    seasonSeries,
    minutesAverage5: average(recent.slice(0, 5).map((value) => value.minutes).filter((value): value is number => value !== null)),
    minutesAverage10: average(recent.slice(0, 10).map((value) => value.minutes).filter((value): value is number => value !== null)),
    minutesSeasonAverage: average(ordered.map((value) => value.minutes).filter((value): value is number => value !== null)),
    minutesStandardDeviation: standardDeviation(recent.map((value) => value.minutes).filter((value): value is number => value !== null)),
    startsLast10: recent.slice(0, 10).filter((value) => value.started).length,
    gamesLast10: recent.slice(0, 10).length,
  };
}

export async function loadTrendData(): Promise<TrendData> {
  const supabase = await createClient();

  const [players, teams, games, gameStats, seasonStats, injuries] =
    await Promise.all([
      fetchPagedRows<PlayerRow>(async (from, to) => {
        const result = await supabase
          .from("players")
          .select("id,external_id,full_name,position,team_id")
          .eq("is_active", true)
          .order("id")
          .range(from, to);
        return {
          data: result.data as PlayerRow[] | null,
          error: result.error,
        };
      }),
      fetchPagedRows<TeamRow>(async (from, to) => {
        const result = await supabase
          .from("teams")
          .select("id,external_id,name,abbreviation")
          .order("id")
          .range(from, to);
        return {
          data: result.data as TeamRow[] | null,
          error: result.error,
        };
      }),
      fetchPagedRows<GameRow>(async (from, to) => {
        const result = await supabase
          .from("games")
          .select("id,game_date,status,season")
          .eq("status", "finished")
          .order("id")
          .range(from, to);
        return {
          data: result.data as GameRow[] | null,
          error: result.error,
        };
      }),
      fetchPagedRows<PlayerGameStatRow>(async (from, to) => {
        const result = await supabase
          .from("player_game_stats")
          .select(
            "game_id,player_id,team_id,season,points,rebounds,assists,steals,blocks,minutes,started,did_not_play",
          )
          .order("id")
          .range(from, to);
        return {
          data: result.data as PlayerGameStatRow[] | null,
          error: result.error,
        };
      }),
      fetchPagedRows<SeasonStatRow>(async (from, to) => {
        const result = await supabase
          .from("player_season_stats")
          .select(
            "player_id,team_id,season,season_type,points_per_game,rebounds_per_game,assists_per_game,steals_per_game,blocks_per_game",
          )
          .eq("season_type", "Regular Season")
          .order("id")
          .range(from, to);
        return {
          data: result.data as SeasonStatRow[] | null,
          error: result.error,
        };
      }),
      fetchPagedRows<InjurySnapshotRow>(async (from, to) => {
        const result = await supabase
          .from("injury_snapshots")
          .select(
            "player_id,team_id,snapshot_at,status,designation,reason,source,source_url",
          )
          .order("snapshot_at", { ascending: false })
          .range(from, to);
        return {
          data: result.data as InjurySnapshotRow[] | null,
          error: result.error,
        };
      }),
    ]);

  const playersById = new Map(players.map((player) => [player.id, player]));
  const teamsById = new Map(teams.map((team) => [team.id, team]));
  const injuriesByPlayer = new Map<string, InjurySnapshotRow[]>();
  for (const row of injuries) {
    const rows = injuriesByPlayer.get(row.player_id) ?? [];
    rows.push(row);
    injuriesByPlayer.set(row.player_id, rows);
  }
  const gamesById = new Map(games.map((game) => [game.id, game]));
  const gameValuesByPlayerSeason = new Map<
    string,
    GameValue[]
  >();
  const seasonRowsByPlayerSeason = new Map<
    string,
    SeasonStatRow[]
  >();

  for (const row of gameStats) {
    const game = gamesById.get(row.game_id);
    if (!game || game.status !== "finished" || game.season !== row.season || row.did_not_play) {
      continue;
    }
    const key = `${row.player_id}:${row.season}`;
    const values = gameValuesByPlayerSeason.get(key) ?? [];
    values.push({
      gameId: row.game_id,
      gameDate: game.game_date,
      teamId: row.team_id,
      minutes: row.minutes,
      started: row.started,
      values: marketValues(row),
    });
    gameValuesByPlayerSeason.set(key, values);
  }

  for (const row of seasonStats) {
    const key = `${row.player_id}:${row.season}`;
    const rows = seasonRowsByPlayerSeason.get(key) ?? [];
    rows.push(row);
    seasonRowsByPlayerSeason.set(key, rows);
  }

  const trendPlayers: TrendPlayer[] = [];
  for (const [key, values] of gameValuesByPlayerSeason) {
    const separator = key.lastIndexOf(":");
    const playerId = key.slice(0, separator);
    const season = key.slice(separator + 1);
    const player = playersById.get(playerId);
    if (!player) {
      continue;
    }
    trendPlayers.push(
      buildTrendPlayer(
        player,
        season,
        values,
        seasonRowsByPlayerSeason.get(key) ?? [],
        teamsById,
        (() => {
          const rows = injuriesByPlayer.get(player.id) ?? [];
          const latest = rows[0];
          if (!latest) return null;
          return {
            status: latest.status,
            designation: latest.designation,
            reason: latest.reason,
            snapshotAt: latest.snapshot_at,
            source: latest.source,
            sourceUrl: latest.source_url,
            previousStatus: rows[1]?.status ?? null,
          };
        })(),
      ),
    );
  }

  trendPlayers.sort((left, right) => left.name.localeCompare(right.name));

  return {
    players: trendPlayers,
    seasons: [...new Set(trendPlayers.map((player) => player.season))].sort(),
    teams: teams
      .map((team) => ({
        id: team.id,
        externalId: team.external_id,
        name: team.name,
        abbreviation: team.abbreviation,
      }))
      .sort((left, right) => left.name.localeCompare(right.name)),
    positions: [
      ...new Set(
        trendPlayers
          .map((player) => player.position)
          .filter((position): position is string => position !== null),
      ),
    ].sort(),
  };
}
