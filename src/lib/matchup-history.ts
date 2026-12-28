/**
 * Historial de partidos jugador-equipo-rival para Matchups.
 *
 * Regla: el equipo del jugador en cada partido histórico es `stat.team_id`
 * (el equipo con el que jugó ESE partido), nunca `player.team_id` actual.
 * El rival y el resultado se derivan de ese equipo de partido.
 *
 * Módulo puro para poder probarlo con `node --test`.
 */

export type MatchupGame = {
  id: string;
  status: string;
  home_team_id: string;
  away_team_id: string;
  home_score: number | null;
  away_score: number | null;
  game_date: string;
  start_time_utc?: string | null;
};

export type MatchupStat = {
  game_id: string;
  player_id: string;
  team_id: string;
  points: number | null;
  rebounds: number | null;
  assists: number | null;
  minutes?: number | null;
  did_not_play?: boolean;
};

export type MatchupHistoryEntry<G extends MatchupGame = MatchupGame, S extends MatchupStat = MatchupStat> = {
  game: G;
  stat: S;
  /** Equipo del jugador en ESE partido (stat.team_id). */
  teamId: string;
  /** Rival en ESE partido (el otro equipo del partido). */
  opponentId: string;
  isHome: boolean;
  teamScore: number | null;
  opponentScore: number | null;
  result: "W" | "L" | null;
};

/**
 * Devuelve los partidos históricos del jugador contra un rival, usando el
 * equipo con el que jugó cada partido (stat.team_id) en lugar del actual.
 *
 * - Solo partidos finalizados con stat del jugador no DNP.
 * - `opponentId` es un filtro por rival: se incluyen partidos donde el rival
 *   coincide con el equipo contrario al equipo del jugador en ese partido.
 * - Ordenados por instante de inicio (más reciente primero); si falta el inicio,
 *   por game_date.
 */
export function buildPlayerMatchupHistory<
  G extends MatchupGame,
  S extends MatchupStat,
>(
  games: G[],
  gameStats: S[],
  playerId: string,
  {
    opponentId,
    limit = 15,
  }: {
    opponentId?: string | null;
    limit?: number;
  } = {},
): Array<MatchupHistoryEntry<G, S>> {
  const gamesById = new Map(games.map((game) => [game.id, game]));
  const statsByGame = new Map<string, S>();
  for (const stat of gameStats) {
    if (stat.player_id !== playerId) continue;
    if (stat.did_not_play) continue;
    if (!statsByGame.has(stat.game_id)) statsByGame.set(stat.game_id, stat);
  }

  const entries: Array<MatchupHistoryEntry<G, S>> = [];
  for (const [gameId, stat] of statsByGame) {
    const game = gamesById.get(gameId);
    if (!game || game.status !== "finished") continue;
    const teamId = stat.team_id;
    const isHome = teamId === game.home_team_id;
    const isAway = teamId === game.away_team_id;
    // El equipo del stat debe pertenecer al partido; si no, no se infiere nada.
    if (!isHome && !isAway) continue;
    const rivalId = isHome ? game.away_team_id : game.home_team_id;
    entries.push({
      game,
      stat,
      teamId,
      opponentId: rivalId,
      isHome,
      teamScore: isHome ? game.home_score : game.away_score,
      opponentScore: isHome ? game.away_score : game.home_score,
      result: null,
    });
  }

  const filtered = opponentId
    ? entries.filter((entry) => entry.opponentId === opponentId)
    : entries;

  const withResult = filtered.map((entry) => {
    const teamScore = entry.teamScore;
    const opponentScore = entry.opponentScore;
    const result: "W" | "L" | null =
      teamScore === null || opponentScore === null
        ? null
        : teamScore > opponentScore
          ? "W"
          : teamScore < opponentScore
            ? "L"
            : null;
    return { ...entry, result };
  });

  withResult.sort((left, right) => {
    const leftInstant = left.game.start_time_utc ?? left.game.game_date;
    const rightInstant = right.game.start_time_utc ?? right.game.game_date;
    return rightInstant.localeCompare(leftInstant);
  });
  return withResult.slice(0, limit);
}
