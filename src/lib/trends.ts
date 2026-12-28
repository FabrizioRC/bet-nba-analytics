import { createClient } from "@/lib/server";
import {
  computeTrendDetails,
  isCountingGame,
  marketValues,
  type TrendGameValue,
  type TrendPlayerComputed,
} from "@/lib/trends-pure";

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
  external_id: string;
  game_date: string;
  start_time_utc: string | null;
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

export type TrendPlayer = TrendPlayerComputed & {
  season: string;
  injury: {
    status: string;
    designation: string | null;
    reason: string | null;
    snapshotAt: string;
    source: string;
    sourceUrl: string | null;
    previousStatus: string | null;
  } | null;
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
          .select("id,external_id,game_date,start_time_utc,status,season")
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
  const gameValuesByPlayerSeason = new Map<string, TrendGameValue[]>();
  const seasonRowsByPlayerSeason = new Map<string, SeasonStatRow[]>();

  for (const row of gameStats) {
    const game = gamesById.get(row.game_id);
    if (!game || game.status !== "finished" || game.season !== row.season) {
      continue;
    }
    // Pretemporada/All-Star fuera del analisis de temporada regular.
    if (!isCountingGame(game.external_id)) {
      continue;
    }
    // DNP (y filas sin minutos jugados) no cuentan como actuacion estadistica.
    if (row.did_not_play || row.minutes === null) {
      continue;
    }
    const key = `${row.player_id}:${row.season}`;
    const values = gameValuesByPlayerSeason.get(key) ?? [];
    values.push({
      gameId: row.game_id,
      gameDate: game.game_date,
      startTimeUtc: game.start_time_utc,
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
    const injuryRows = injuriesByPlayer.get(player.id) ?? [];
    const latest = injuryRows[0];
    const injury = latest
      ? {
          status: latest.status,
          designation: latest.designation,
          reason: latest.reason,
          snapshotAt: latest.snapshot_at,
          source: latest.source,
          sourceUrl: latest.source_url,
          previousStatus: injuryRows[1]?.status ?? null,
        }
      : null;
    trendPlayers.push({
      ...computeTrendDetails(
        player,
        season,
        values,
        seasonRowsByPlayerSeason.get(key) ?? [],
        teamsById,
      ),
      injury,
    });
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
