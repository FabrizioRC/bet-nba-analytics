import { createClient } from "@/lib/server";
import {
  buildGamePlayerStats,
} from "@/lib/game-stats";

type PageResult<T> = {
  data: T[] | null;
  error: { message: string } | null;
};

type TeamRow = {
  id: string;
  external_id: number;
  name: string;
  abbreviation: string;
  city: string;
  conference: string;
  division: string;
};

type PlayerRow = {
  id: string;
  external_id: number;
  full_name: string;
  first_name: string | null;
  last_name: string | null;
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
  status: "scheduled" | "in_progress" | "finished" | "postponed" | "cancelled";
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
  points: number | null;
  rebounds: number | null;
  assists: number | null;
  steals: number | null;
  blocks: number | null;
  turnovers: number | null;
  minutes: number | null;
  did_not_play: boolean;
};

type SeasonStatRow = {
  player_id: string;
  team_id: string | null;
  season: string;
  season_type: string;
  games_played: number | null;
  points_per_game: number | null;
  rebounds_per_game: number | null;
  assists_per_game: number | null;
  steals_per_game: number | null;
  blocks_per_game: number | null;
  minutes_per_game: number | null;
};

type IngestionLogRow = {
  dataset: string;
  status: string;
  started_at: string;
  completed_at: string | null;
  records_processed: number;
  records_upserted: number;
  records_failed: number;
  error_message: string | null;
};

export type InjurySnapshotRow = {
  player_id: string;
  team_id: string | null;
  snapshot_at: string;
  status: string;
  designation: string | null;
  reason: string | null;
  source: string;
  source_url: string | null;
};

const PAGE_SIZE = 1000;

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
    if (page.length < PAGE_SIZE) {
      break;
    }
    start += PAGE_SIZE;
  }
  return rows;
}

function valueOrNull(value: number | null): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

export type PlatformTeam = TeamRow;
export type PlatformPlayer = PlayerRow;
export type PlatformGame = GameRow & {
  awayTeam: TeamRow | null;
  homeTeam: TeamRow | null;
};
export type PlatformGameStat = PlayerGameStatRow & {
  playerName: string;
  /** Equipo con el que jugó ese partido (de player_game_stats.team_id, nunca players.team_id). */
  teamName: string;
  teamAbbreviation: string;
  isHomeTeam: boolean;
  /** Día de juego oficial (ET) del partido. */
  gameDate?: string;
  /** Instante UTC de inicio del partido (fuente cronológica; fecha Perú se deriva de aquí). */
  gameStartTimeUtc?: string | null;
};

export type DashboardData = {
  counts: {
    teams: number;
    players: number;
    activePlayers: number;
    games: number;
    finishedGames: number;
    scheduledGames: number;
    liveGames: number;
    playerGameStats: number;
  };
  upcoming: PlatformGame[];
  recent: PlatformGame[];
  live: PlatformGame[];
  leaders: {
    points: Array<{ name: string; value: number; team: string; externalId: number }>;
    rebounds: Array<{ name: string; value: number; team: string; externalId: number }>;
    assists: Array<{ name: string; value: number; team: string; externalId: number }>;
  };
  featuredTeams: Array<{
    id: string;
    name: string;
    abbreviation: string;
    externalId: number;
    wins: number;
    losses: number;
    winPct: number | null;
  }>;
  trends: Array<{
    name: string;
    team: string;
    recentAverage: number;
    previousAverage: number;
    change: number;
    externalId: number;
  }>;
  ingestions: IngestionLogRow[];
  lastUpdated: string | null;
};

export type GamesData = {
  games: PlatformGame[];
  teams: TeamRow[];
  seasons: string[];
  playerStats: PlatformGameStat[];
};

export type PlayersData = {
  players: PlatformPlayer[];
  teams: TeamRow[];
  seasons: string[];
  seasonStats: SeasonStatRow[];
  gameStats: PlatformGameStat[];
  injurySnapshots: InjurySnapshotRow[];
};

export type StatisticsData = {
  players: PlatformPlayer[];
  teams: TeamRow[];
  seasonStats: SeasonStatRow[];
};

export type TeamsData = {
  teams: TeamRow[];
  players: PlatformPlayer[];
  games: PlatformGame[];
  playerStats: PlatformGameStat[];
  injurySnapshots: InjurySnapshotRow[];
};

export async function loadDashboardData(): Promise<DashboardData> {
  const supabase = await createClient();
  const [teams, players, games, gameStats, seasonStats, ingestions] =
    await Promise.all([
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
          .select(
            "id,external_id,full_name,first_name,last_name,team_id,position,is_active",
          )
          .eq("is_active", true)
          .order("id")
          .range(from, to);
        return { data: result.data as PlayerRow[] | null, error: result.error };
      }),
      fetchPagedRows<GameRow>(async (from, to) => {
        const result = await supabase
          .from("games")
          .select(
            "id,external_id,season,game_date,start_time_utc,status,away_team_id,home_team_id,away_score,home_score",
          )
          .order("game_date")
          .range(from, to);
        return { data: result.data as GameRow[] | null, error: result.error };
      }),
      fetchPagedRows<PlayerGameStatRow>(async (from, to) => {
        const result = await supabase
          .from("player_game_stats")
          .select(
            "game_id,player_id,team_id,season,points,rebounds,assists,steals,blocks,turnovers,minutes,did_not_play",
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
            "player_id,team_id,season,season_type,games_played,points_per_game,rebounds_per_game,assists_per_game,steals_per_game,blocks_per_game,minutes_per_game",
          )
          .eq("season_type", "Regular Season")
          .order("id")
          .range(from, to);
        return {
          data: result.data as SeasonStatRow[] | null,
          error: result.error,
        };
      }),
      fetchPagedRows<IngestionLogRow>(async (from, to) => {
        const result = await supabase
          .from("ingestion_logs")
          .select(
            "dataset,status,started_at,completed_at,records_processed,records_upserted,records_failed,error_message",
          )
          .order("started_at", { ascending: false })
          .range(from, to);
        return {
          data: result.data as IngestionLogRow[] | null,
          error: result.error,
        };
      }),
    ]);

  const teamsById = new Map(teams.map((team) => [team.id, team]));
  const playersById = new Map(players.map((player) => [player.id, player]));
  const withTeams = games.map((game) => ({
    ...game,
    awayTeam: teamsById.get(game.away_team_id) ?? null,
    homeTeam: teamsById.get(game.home_team_id) ?? null,
  }));
  const scheduled = withTeams
    .filter((game) => game.status === "scheduled")
    .sort((left, right) => left.game_date.localeCompare(right.game_date));
  const finished = withTeams
    .filter((game) => game.status === "finished")
    .sort((left, right) => right.game_date.localeCompare(left.game_date));
  const live = withTeams.filter((game) => game.status === "in_progress");

  const currentSeason = [...new Set(games.map((game) => game.season))]
    .sort()
    .at(-1);
  const seasonRows = seasonStats.filter(
    (row) => row.season === currentSeason,
  );
  const leadersFor = (
    field: "points_per_game" | "rebounds_per_game" | "assists_per_game",
  ) =>
    seasonRows
      .map((row) => {
        const player = playersById.get(row.player_id);
        const team = row.team_id ? teamsById.get(row.team_id) : undefined;
        const value = valueOrNull(row[field]);
        return player && value !== null
          ? {
              name: player.full_name,
              value,
              team: team?.abbreviation ?? "—",
              externalId: player.external_id,
            }
          : null;
      })
      .filter(
        (
          row,
        ): row is {
          name: string;
          value: number;
          team: string;
          externalId: number;
        } =>
          row !== null,
      )
      .sort((left, right) => right.value - left.value)
      .slice(0, 5);

  const latest = ingestions.slice(0, 8);
  const lastUpdated = latest[0]?.completed_at ?? latest[0]?.started_at ?? null;

  const featuredTeams = teams
    .map((team) => {
      const finishedGames = games.filter(
        (game) =>
          game.season === currentSeason &&
          game.status === "finished" &&
          (game.home_team_id === team.id || game.away_team_id === team.id),
      );
      const wins = finishedGames.filter((game) =>
        game.home_team_id === team.id
          ? (game.home_score ?? -1) > (game.away_score ?? -1)
          : (game.away_score ?? -1) > (game.home_score ?? -1),
      ).length;
      return {
        id: team.id,
        name: team.name,
        abbreviation: team.abbreviation,
        externalId: team.external_id,
        wins,
        losses: finishedGames.length - wins,
        winPct: finishedGames.length ? wins / finishedGames.length : null,
      };
    })
    .filter((team) => team.winPct !== null)
    .sort((left, right) => (right.winPct ?? 0) - (left.winPct ?? 0))
    .slice(0, 5);

  const gamesById = new Map(games.map((game) => [game.id, game]));
  const pointsByPlayer = new Map<string, Array<{ date: string; points: number }>>();
  for (const stat of gameStats) {
    const game = gamesById.get(stat.game_id);
    if (!game || game.season !== currentSeason || game.status !== "finished" || stat.did_not_play || stat.points === null) continue;
    const rows = pointsByPlayer.get(stat.player_id) ?? [];
    rows.push({ date: game.game_date, points: stat.points });
    pointsByPlayer.set(stat.player_id, rows);
  }
  const trends = [...pointsByPlayer.entries()]
    .map(([playerId, rows]) => {
      const ordered = rows.sort((left, right) => right.date.localeCompare(left.date));
      if (ordered.length < 10) return null;
      const recentAverage = ordered.slice(0, 5).reduce((sum, row) => sum + row.points, 0) / 5;
      const previousAverage = ordered.slice(5, 10).reduce((sum, row) => sum + row.points, 0) / 5;
      const player = playersById.get(playerId);
      if (!player) return null;
      return {
        name: player.full_name,
        team: player.team_id ? teamsById.get(player.team_id)?.abbreviation ?? "—" : "—",
        recentAverage,
        previousAverage,
        change: recentAverage - previousAverage,
        externalId: player.external_id,
      };
    })
    .filter((trend): trend is NonNullable<typeof trend> => trend !== null)
    .sort((left, right) => right.change - left.change)
    .slice(0, 5);

  return {
    counts: {
      teams: teams.length,
      players: players.length,
      activePlayers: players.filter((player) => player.is_active).length,
      games: games.length,
      finishedGames: finished.length,
      scheduledGames: scheduled.length,
      liveGames: live.length,
      playerGameStats: gameStats.length,
    },
    upcoming: scheduled.slice(0, 8),
    recent: finished.slice(0, 8),
    live,
    leaders: {
      points: leadersFor("points_per_game"),
      rebounds: leadersFor("rebounds_per_game"),
      assists: leadersFor("assists_per_game"),
    },
    featuredTeams,
    trends,
    ingestions: latest,
    lastUpdated,
  };
}

export async function loadGamesData(): Promise<GamesData> {
  const supabase = await createClient();
  const [teams, games, players, gameStats] = await Promise.all([
    fetchPagedRows<TeamRow>(async (from, to) => {
      const result = await supabase
        .from("teams")
        .select("id,external_id,name,abbreviation,city,conference,division")
        .order("name")
        .range(from, to);
      return { data: result.data as TeamRow[] | null, error: result.error };
    }),
    fetchPagedRows<GameRow>(async (from, to) => {
      const result = await supabase
        .from("games")
        .select(
          "id,external_id,season,game_date,start_time_utc,status,away_team_id,home_team_id,away_score,home_score",
        )
        .order("game_date", { ascending: false })
        .range(from, to);
      return { data: result.data as GameRow[] | null, error: result.error };
    }),
    fetchPagedRows<PlayerRow>(async (from, to) => {
      const result = await supabase
        .from("players")
        .select("id,external_id,full_name,first_name,last_name,team_id,position,is_active")
        .order("id")
        .range(from, to);
      return { data: result.data as PlayerRow[] | null, error: result.error };
    }),
    fetchPagedRows<PlayerGameStatRow>(async (from, to) => {
      const result = await supabase
        .from("player_game_stats")
        .select(
          "game_id,player_id,team_id,season,points,rebounds,assists,steals,blocks,turnovers,minutes,did_not_play",
        )
        .order("id")
        .range(from, to);
      return {
        data: result.data as PlayerGameStatRow[] | null,
        error: result.error,
      };
    }),
  ]);

  const teamsById = new Map(teams.map((team) => [team.id, team]));
  const playersById = new Map(players.map((player) => [player.id, player]));

  // IMPORTANTE: el cruce partido↔jugador↔equipo se hace por ids
  // (game_id / player_id / team_id). El equipo del jugador en un partido es
  // SIEMPRE player_game_stats.team_id; players.team_id (plantilla actual) no
  // se usa como equipo histórico.
  const { statsByGame } = buildGamePlayerStats(games, gameStats, playersById, teamsById);
  const playerStats: PlatformGameStat[] = [...statsByGame.values()].flat();

  return {
    games: games.map((game) => ({
      ...game,
      awayTeam: teamsById.get(game.away_team_id) ?? null,
      homeTeam: teamsById.get(game.home_team_id) ?? null,
    })),
    teams,
    seasons: [...new Set(games.map((game) => game.season))].sort().reverse(),
    playerStats,
  };
}

export async function loadPlayersData(): Promise<PlayersData> {
  const supabase = await createClient();
  // Catálogo de Jugadores: solo jugadores actuales y activos. Se sigue
  // consultando la tabla completa en `allPlayers` para resolver los nombres de
  // jugadores históricos que aparecen en boxscores/estadísticas sin perder el
  // historial (los históricos no se borran de Supabase).
  const [players, allPlayers, teams, seasonStats, gameStats, games, injurySnapshots] =
    await Promise.all([
    fetchPagedRows<PlayerRow>(async (from, to) => {
      const result = await supabase
        .from("players")
        .select(
          "id,external_id,full_name,first_name,last_name,team_id,position,is_active",
        )
        .eq("is_active", true)
        .order("full_name")
        .range(from, to);
      return { data: result.data as PlayerRow[] | null, error: result.error };
    }),
    fetchPagedRows<PlayerRow>(async (from, to) => {
      const result = await supabase
        .from("players")
        .select(
          "id,external_id,full_name,first_name,last_name,team_id,position,is_active",
        )
        .order("id")
        .range(from, to);
      return { data: result.data as PlayerRow[] | null, error: result.error };
    }),
    fetchPagedRows<TeamRow>(async (from, to) => {
      const result = await supabase
        .from("teams")
        .select("id,external_id,name,abbreviation,city,conference,division")
        .order("name")
        .range(from, to);
      return { data: result.data as TeamRow[] | null, error: result.error };
    }),
    fetchPagedRows<SeasonStatRow>(async (from, to) => {
      const result = await supabase
        .from("player_season_stats")
        .select(
          "player_id,team_id,season,season_type,games_played,points_per_game,rebounds_per_game,assists_per_game,steals_per_game,blocks_per_game,minutes_per_game",
        )
        .eq("season_type", "Regular Season")
        .order("id")
        .range(from, to);
      return {
        data: result.data as SeasonStatRow[] | null,
        error: result.error,
      };
    }),
    fetchPagedRows<PlayerGameStatRow>(async (from, to) => {
      const result = await supabase
        .from("player_game_stats")
        .select(
          "game_id,player_id,team_id,season,points,rebounds,assists,steals,blocks,turnovers,minutes,did_not_play",
        )
        .order("id")
        .range(from, to);
      return {
        data: result.data as PlayerGameStatRow[] | null,
        error: result.error,
      };
    }),
    fetchPagedRows<GameRow>(async (from, to) => {
      const result = await supabase
        .from("games")
        .select("id,external_id,season,game_date,start_time_utc,status,away_team_id,home_team_id,away_score,home_score")
        .order("game_date")
        .range(from, to);
      return { data: result.data as GameRow[] | null, error: result.error };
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

  const teamsById = new Map(teams.map((team) => [team.id, team]));
  // Nombres de todos los jugadores (activos e históricos) para no perder el
  // nombre en boxscores históricos; el catálogo visible sigue siendo `players`.
  const allPlayersById = new Map(allPlayers.map((player) => [player.id, player]));
  const gamesById = new Map(games.map((game) => [game.id, game]));
  const { statsByGame } = buildGamePlayerStats(games, gameStats, allPlayersById, teamsById);
  const activePlayerIds = new Set(players.map((player) => player.id));
  return {
    players,
    teams,
    seasons: [...new Set(seasonStats.map((row) => row.season))].sort().reverse(),
    // Ranking de temporada del catálogo actual: solo jugadores activos.
    seasonStats: seasonStats.filter((row) => activePlayerIds.has(row.player_id)),
    gameStats: [...statsByGame.values()].flat().map((row) => ({
      ...row,
      gameDate: gamesById.get(row.game_id)?.game_date,
      gameStartTimeUtc: gamesById.get(row.game_id)?.start_time_utc ?? null,
    })),
    injurySnapshots,
  };
}

export async function loadStatisticsData(): Promise<StatisticsData> {
  const supabase = await createClient();
  const [players, teams, seasonStats] = await Promise.all([
    fetchPagedRows<PlayerRow>(async (from, to) => {
      const result = await supabase
        .from("players")
        .select(
          "id,external_id,full_name,first_name,last_name,team_id,position,is_active",
        )
        .eq("is_active", true)
        .order("full_name")
        .range(from, to);
      return { data: result.data as PlayerRow[] | null, error: result.error };
    }),
    fetchPagedRows<TeamRow>(async (from, to) => {
      const result = await supabase
        .from("teams")
        .select("id,external_id,name,abbreviation,city,conference,division")
        .order("name")
        .range(from, to);
      return { data: result.data as TeamRow[] | null, error: result.error };
    }),
    fetchPagedRows<SeasonStatRow>(async (from, to) => {
      const result = await supabase
        .from("player_season_stats")
        .select(
          "player_id,team_id,season,season_type,games_played,points_per_game,rebounds_per_game,assists_per_game,steals_per_game,blocks_per_game,minutes_per_game",
        )
        .eq("season_type", "Regular Season")
        .order("id")
        .range(from, to);
      return {
        data: result.data as SeasonStatRow[] | null,
        error: result.error,
      };
    }),
  ]);
  return { players, teams, seasonStats };
}

export async function loadTeamsData(): Promise<TeamsData> {
  const supabase = await createClient();
  const [teams, players, games, playerStats, injurySnapshots] =
    await Promise.all([
    fetchPagedRows<TeamRow>(async (from, to) => {
      const result = await supabase
        .from("teams")
        .select("id,external_id,name,abbreviation,city,conference,division")
        .order("name")
        .range(from, to);
      return { data: result.data as TeamRow[] | null, error: result.error };
    }),
    fetchPagedRows<PlayerRow>(async (from, to) => {
      const result = await supabase
        .from("players")
        .select(
          "id,external_id,full_name,first_name,last_name,team_id,position,is_active",
        )
        .order("full_name")
        .range(from, to);
      return { data: result.data as PlayerRow[] | null, error: result.error };
    }),
    fetchPagedRows<GameRow>(async (from, to) => {
      const result = await supabase
        .from("games")
        .select(
          "id,external_id,season,game_date,start_time_utc,status,away_team_id,home_team_id,away_score,home_score",
        )
        .order("game_date")
        .range(from, to);
      return { data: result.data as GameRow[] | null, error: result.error };
    }),
    fetchPagedRows<PlayerGameStatRow>(async (from, to) => {
      const result = await supabase
        .from("player_game_stats")
        .select(
          "game_id,player_id,team_id,season,points,rebounds,assists,steals,blocks,turnovers,minutes,did_not_play",
        )
        .order("id")
        .range(from, to);
      return {
        data: result.data as PlayerGameStatRow[] | null,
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
  const teamsById = new Map(teams.map((team) => [team.id, team]));
  const playersById = new Map(players.map((player) => [player.id, player]));
  const { statsByGame } = buildGamePlayerStats(games, playerStats, playersById, teamsById);
  return {
    teams,
    players,
    games: games.map((game) => ({
      ...game,
      awayTeam: teamsById.get(game.away_team_id) ?? null,
      homeTeam: teamsById.get(game.home_team_id) ?? null,
    })),
    playerStats: [...statsByGame.values()].flat(),
    injurySnapshots,
  };
}
