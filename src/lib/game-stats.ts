/**
 * Integridad de la relación partido ↔ jugador ↔ equipo en `player_game_stats`.
 *
 * Reglas de negocio que se aplican al leer los datos (y que también se
 * verifican en la ingesta):
 *
 * 1. Cada fila de `player_game_stats` debe pertenecer a un partido existente
 *    (`game_id`) y su `team_id` debe ser uno de los dos equipos de ese partido
 *    (local o visitante). Nunca el equipo actual del jugador (`players.team_id`).
 * 2. El equipo histórico del jugador en un partido es SIEMPRE `team_id` de la
 *    fila de `player_game_stats`, que es el equipo con el que jugó ese partido.
 *    `players.team_id` solo es la plantilla actual y no se usa como sustituto.
 * 3. No puede haber dos filas para el mismo `(game_id, player_id)`.
 * 4. El nombre del jugador se resuelve con TODOS los jugadores (activos e
 *    inactivos), nunca dejando caer un partido porque el jugador ya no esté
 *    activo.
 *
 * Archivo puro: sin red, sin Supabase y sin dependencias para poder probarlo
 * con `node --test` (`npm run test:ts`).
 */

export type GameTeamPair = {
  id: string;
  away_team_id: string;
  home_team_id: string;
};

export type StatTeamRow = {
  game_id: string;
  player_id: string;
  team_id: string;
};

export type PlayerIdentity = {
  id: string;
  full_name: string;
  team_id: string | null;
};

export type TeamIdentity = {
  id: string;
  name: string;
  abbreviation: string;
};

export type GamePlayerStatInput = StatTeamRow & {
  points: number | null;
  rebounds: number | null;
  assists: number | null;
  steals: number | null;
  blocks: number | null;
  turnovers: number | null;
  minutes: number | null;
  did_not_play: boolean;
  season?: string;
};

export type GamePlayerStatOutput<T extends GamePlayerStatInput> = T & {
  playerName: string;
  teamName: string;
  teamAbbreviation: string;
  isHomeTeam: boolean;
};

export type GamePlayerStatsResult<T extends GamePlayerStatInput> = {
  rows: Array<GamePlayerStatOutput<T>>;
  /** Filas descartadas porque su team_id no es local ni visitante del partido. */
  rejectedTeamMismatch: number;
  /** Filas descartadas porque el game_id no existe. */
  rejectedUnknownGame: number;
  /** Filas descartadas por duplicado (game_id, player_id). */
  rejectedDuplicates: number;
};

const UNKNOWN_PLAYER_NAME = "Jugador no disponible";
const UNKNOWN_TEAM_NAME = "Equipo no disponible";
const UNKNOWN_TEAM_ABBREVIATION = "—";

export function isResultTeamOfGame(
  teamId: string,
  game: Pick<GameTeamPair, "away_team_id" | "home_team_id">,
): boolean {
  return teamId === game.away_team_id || teamId === game.home_team_id;
}

/**
 * Construye las filas que se muestran para un partido seleccionado.
 *
 * - Filtra por `game_id === game.id` (nunca por nombres ni por equipo actual).
 * - Descarta filas cuyo `team_id` no sea uno de los dos equipos del partido.
 * - Deduplica por `(game_id, player_id)` conservando la primera aparición.
 * - Resuelve nombre de jugador con el mapa de identidades y equipo con
 *   `teamsById` a partir del `team_id` del propio stat.
 */
export function selectGamePlayerStats<T extends GamePlayerStatInput>(
  game: GameTeamPair,
  stats: T[],
  playersById: Map<string, PlayerIdentity>,
  teamsById: Map<string, TeamIdentity>,
): GamePlayerStatsResult<T> {
  const rows: Array<GamePlayerStatOutput<T>> = [];
  const seenPlayers = new Set<string>();
  let rejectedTeamMismatch = 0;
  let rejectedUnknownGame = 0;
  let rejectedDuplicates = 0;

  for (const stat of stats) {
    if (stat.game_id !== game.id) {
      rejectedUnknownGame += 1;
      continue;
    }
    if (!isResultTeamOfGame(stat.team_id, game)) {
      rejectedTeamMismatch += 1;
      continue;
    }
    if (seenPlayers.has(stat.player_id)) {
      rejectedDuplicates += 1;
      continue;
    }
    seenPlayers.add(stat.player_id);

    const player = playersById.get(stat.player_id);
    const team = teamsById.get(stat.team_id);
    rows.push({
      ...stat,
      playerName: player?.full_name ?? UNKNOWN_PLAYER_NAME,
      teamName: team?.name ?? UNKNOWN_TEAM_NAME,
      teamAbbreviation: team?.abbreviation ?? UNKNOWN_TEAM_ABBREVIATION,
      isHomeTeam: stat.team_id === game.home_team_id,
    });
  }

  return { rows, rejectedTeamMismatch, rejectedUnknownGame, rejectedDuplicates };
}

export type GameBoxscoreTeam<T extends GamePlayerStatInput> = {
  teamId: string;
  /** "home" = local, "away" = visitante */
  side: "home" | "away";
  rows: Array<GamePlayerStatOutput<T>>;
};

/**
 * Separa el boxscore de un partido en dos bloques por equipo: local y
 * visitante, usando `player_game_stats.team_id` y los `home_team_id` /
 * `away_team_id` del partido.
 *
 * Reglas:
 * - cada jugador pertenece exclusivamente al bloque de su `team_id`;
 * - si un `team_id` no es el local ni el visitante, la fila se descarta (no
 *   se reasigna a otro equipo);
 * - sin duplicados de jugador dentro de un mismo partido (se conserva la
 *   primera fila válida);
 * - nunca usa `players.team_id` actual.
 */
export function splitGameStatsByTeam<T extends GamePlayerStatInput>(
  game: GameTeamPair,
  stats: T[],
  playersById: Map<string, PlayerIdentity>,
  teamsById: Map<string, TeamIdentity>,
): {
  home: GameBoxscoreTeam<T>;
  away: GameBoxscoreTeam<T>;
  rejectedTeamMismatch: number;
  rejectedUnknownGame: number;
  rejectedDuplicates: number;
} {
  const seen = new Set<string>();
  let rejectedTeamMismatch = 0;
  let rejectedUnknownGame = 0;
  let rejectedDuplicates = 0;

  const homeRows: Array<GamePlayerStatOutput<T>> = [];
  const awayRows: Array<GamePlayerStatOutput<T>> = [];

  for (const stat of stats) {
    if (stat.game_id !== game.id) {
      rejectedUnknownGame += 1;
      continue;
    }
    if (!isResultTeamOfGame(stat.team_id, game)) {
      rejectedTeamMismatch += 1;
      continue;
    }
    if (seen.has(stat.player_id)) {
      rejectedDuplicates += 1;
      continue;
    }
    seen.add(stat.player_id);

    const player = playersById.get(stat.player_id);
    const team = teamsById.get(stat.team_id);
    const row: GamePlayerStatOutput<T> = {
      ...stat,
      playerName: player?.full_name ?? UNKNOWN_PLAYER_NAME,
      teamName: team?.name ?? UNKNOWN_TEAM_NAME,
      teamAbbreviation: team?.abbreviation ?? UNKNOWN_TEAM_ABBREVIATION,
      isHomeTeam: stat.team_id === game.home_team_id,
    };
    if (row.isHomeTeam) {
      homeRows.push(row);
    } else {
      awayRows.push(row);
    }
  }

  return {
    home: { teamId: game.home_team_id, side: "home", rows: homeRows },
    away: { teamId: game.away_team_id, side: "away", rows: awayRows },
    rejectedTeamMismatch,
    rejectedUnknownGame,
    rejectedDuplicates,
  };
}

export type ResolvedGameStat = {
  game_id: string;
  player_id: string;
  team_id: string;
  playerName: string;
  teamName: string;
  teamAbbreviation: string;
};

export type ResolvedBoxscoreBlock<T extends ResolvedGameStat> = {
  teamId: string;
  side: "home" | "away";
  teamName: string;
  teamAbbreviation: string;
  rows: T[];
};

/**
 * Separa filas de estadísticas YA resueltas (con playerName/teamName
 * calculados) en dos bloques local/visitante para un partido concreto.
 *
 * Misma regla que `splitGameStatsByTeam`: dedupe por jugador y descarta filas
 * cuyo `team_id` no sea el local ni el visitante (sin reasignar).
 */
export function groupResolvedGameStatsByTeam<T extends ResolvedGameStat>(
  game: GameTeamPair & { homeTeam?: TeamIdentity | null; awayTeam?: TeamIdentity | null },
  stats: T[],
): {
  home: ResolvedBoxscoreBlock<T>;
  away: ResolvedBoxscoreBlock<T>;
} {
  const seen = new Set<string>();
  const homeRows: T[] = [];
  const awayRows: T[] = [];
  for (const row of stats) {
    if (row.game_id !== game.id) continue;
    if (!isResultTeamOfGame(row.team_id, game)) continue;
    if (seen.has(row.player_id)) continue;
    seen.add(row.player_id);
    if (row.team_id === game.home_team_id) {
      homeRows.push(row);
    } else {
      awayRows.push(row);
    }
  }
  return {
    home: {
      teamId: game.home_team_id,
      side: "home",
      teamName: game.homeTeam?.name ?? homeRows[0]?.teamName ?? "Equipo local",
      teamAbbreviation:
        game.homeTeam?.abbreviation ?? homeRows[0]?.teamAbbreviation ?? "—",
      rows: homeRows,
    },
    away: {
      teamId: game.away_team_id,
      side: "away",
      teamName: game.awayTeam?.name ?? awayRows[0]?.teamName ?? "Equipo visitante",
      teamAbbreviation:
        game.awayTeam?.abbreviation ?? awayRows[0]?.teamAbbreviation ?? "—",
      rows: awayRows,
    },
  };
}

/**
 * Construye el índice de todos los stats cruzados con los dos equipos del
 * partido, para no depender de `players.team_id` (equipo actual) en ninguna
 * parte del renderizado.
 */
export function buildGamePlayerStats<T extends GamePlayerStatInput>(
  games: GameTeamPair[],
  stats: T[],
  playersById: Map<string, PlayerIdentity>,
  teamsById: Map<string, TeamIdentity>,
): {
  statsByGame: Map<string, Array<GamePlayerStatOutput<T>>>;
  rejectedTeamMismatch: number;
  rejectedUnknownGame: number;
  rejectedDuplicates: number;
} {
  const statsByGame = new Map<string, Array<GamePlayerStatOutput<T>>>();
  const gameById = new Map(games.map((game) => [game.id, game]));
  let rejectedTeamMismatch = 0;
  let rejectedUnknownGame = 0;
  let rejectedDuplicates = 0;

  for (const stat of stats) {
    const game = gameById.get(stat.game_id);
    if (!game) {
      rejectedUnknownGame += 1;
      continue;
    }
    const result = selectGamePlayerStats(game, [stat], playersById, teamsById);
    rejectedTeamMismatch += result.rejectedTeamMismatch;
    rejectedUnknownGame += result.rejectedUnknownGame;
    rejectedDuplicates += result.rejectedDuplicates;
    if (result.rows.length === 0) {
      continue;
    }
    const list = statsByGame.get(game.id) ?? [];
    list.push(result.rows[0]);
    statsByGame.set(game.id, list);
  }

  return { statsByGame, rejectedTeamMismatch, rejectedUnknownGame, rejectedDuplicates };
}

/**
 * Verifica las invariantes de un partido ya resueltas: cada fila con team_id
 * permitido, sin jugadores duplicados y con el nombre resuelto.
 */
export function verifyGameIntegrity<T extends GamePlayerStatInput>(
  game: GameTeamPair,
  rows: Array<GamePlayerStatOutput<T>>,
): { ok: boolean; problems: string[] } {
  const problems: string[] = [];
  const seen = new Set<string>();
  for (const row of rows) {
    if (row.game_id !== game.id) {
      problems.push(`game_id ${row.game_id} no corresponde al partido ${game.id}`);
    }
    if (!isResultTeamOfGame(row.team_id, game)) {
      problems.push(
        `player ${row.player_id}: team_id ${row.team_id} no es local ni visitante`,
      );
    }
    if (seen.has(row.player_id)) {
      problems.push(`jugador duplicado en el partido: ${row.player_id}`);
    }
    seen.add(row.player_id);
    if (!row.playerName || row.playerName === UNKNOWN_PLAYER_NAME) {
      problems.push(`jugador sin nombre: ${row.player_id}`);
    }
  }
  return { ok: problems.length === 0, problems };
}
export type TeamBoxscoreTotals = {
  points: number;
  rebounds: number;
  assists: number;
  steals: number;
  blocks: number;
};

/**
 * Totales de un bloque de boxscore (un solo equipo).
 * Los DNP (did_not_play) o filas sin minutos no suman (sus campos suelen
 * venir a 0 o null; se cuentan solo filas con valores reales).
 */
export function teamBoxscoreTotals(
  rows: Array<
    Pick<GamePlayerStatInput, "points" | "rebounds" | "assists" | "steals" | "blocks" | "did_not_play"> & {
      minutes?: number | null;
    }
  >,
): TeamBoxscoreTotals {
  const totals: TeamBoxscoreTotals = { points: 0, rebounds: 0, assists: 0, steals: 0, blocks: 0 };
  for (const row of rows) {
    if (row.did_not_play) continue;
    totals.points += row.points ?? 0;
    totals.rebounds += row.rebounds ?? 0;
    totals.assists += row.assists ?? 0;
    totals.steals += row.steals ?? 0;
    totals.blocks += row.blocks ?? 0;
  }
  return totals;
}