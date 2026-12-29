/**
 * Filtro puro de la sección Estadísticas (ranking de temporada).
 *
 * Reglas:
 * - Temporada: `row.season === season` y `row.season_type === "Regular Season"`.
 * - Equipo: se filtra por el equipo DE LA FILA de estadísticas (`row.team_id`),
 *   no por el equipo actual del jugador (`players.team_id`). Un jugador
 *   traspasado tiene dos filas (una por equipo) y solo debe aparecer en el
 *   equipo cuya estadística se está mirando.
 * - Jugador: búsqueda por nombre (sin distinguir mayúsculas).
 * - Un solo registro por jugador y temporada/equipo: si hubiera filas
 *   repetidas idénticas se conserva la de más partidos jugados.
 */

export type StatsPlayerRef = {
  id: string;
  full_name: string;
  team_id: string | null;
};

export type StatsTeamRef = {
  id: string;
  name: string;
  abbreviation: string;
};

export type StatsSeasonRow = {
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

export type StatsMetricKey =
  | "points_per_game"
  | "rebounds_per_game"
  | "assists_per_game"
  | "steals_per_game"
  | "blocks_per_game"
  | "minutes_per_game";

export type StatsRankingRow<T extends StatsSeasonRow> = {
  row: T;
  player: StatsPlayerRef;
  team: StatsTeamRef | undefined;
};

export function buildStatsRanking<T extends StatsSeasonRow>(
  seasonStats: T[],
  players: StatsPlayerRef[],
  teams: StatsTeamRef[],
  options: {
    season: string;
    team: string;
    search: string;
    metric: StatsMetricKey;
  },
): Array<StatsRankingRow<T>> {
  const playersById = new Map(players.map((player) => [player.id, player]));
  const teamsById = new Map(teams.map((team) => [team.id, team]));
  const search = options.search.trim().toLowerCase();

  const byPlayer = new Map<string, StatsRankingRow<T>>();
  for (const row of seasonStats) {
    if (row.season !== options.season) continue;
    if (row.season_type !== "Regular Season") continue;
    if (options.team !== "all" && row.team_id !== options.team) continue;
    const player = playersById.get(row.player_id);
    if (!player) continue;
    if (search && !player.full_name.toLowerCase().includes(search)) continue;

    const candidate: StatsRankingRow<T> = {
      row,
      player,
      team: row.team_id ? teamsById.get(row.team_id) : undefined,
    };
    const existing = byPlayer.get(player.id);
    if (!existing) {
      byPlayer.set(player.id, candidate);
      continue;
    }
    // Si el jugador tiene varias filas (traspasado), en "Todos" se prefiere la
    // del equipo actual del jugador; si no, la de más partidos jugados.
    const existingIsCurrentTeam =
      existing.row.team_id !== null && existing.row.team_id === player.team_id;
    const candidateIsCurrentTeam =
      row.team_id !== null && row.team_id === player.team_id;
    if (candidateIsCurrentTeam && !existingIsCurrentTeam) {
      byPlayer.set(player.id, candidate);
    } else if (
      candidateIsCurrentTeam === existingIsCurrentTeam &&
      (row.games_played ?? 0) > (existing.row.games_played ?? 0)
    ) {
      byPlayer.set(player.id, candidate);
    }
  }

  return [...byPlayer.values()].sort(
    (left, right) =>
      (right.row[options.metric] ?? -Infinity) -
      (left.row[options.metric] ?? -Infinity),
  );
}