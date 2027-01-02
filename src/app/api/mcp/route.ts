import { WebStandardStreamableHTTPServerTransport } from "@modelcontextprotocol/sdk/server/webStandardStreamableHttp";
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp";
import { z } from "zod";
import { createClient } from "@supabase/supabase-js";
import { isCountingGame } from "@/lib/trends-pure";
import { assessGameFreshness, LIVE_STALE_AFTER_MINUTES, presentGameDates } from "@/lib/game-freshness";
import { buildCombinedInjuryViews, type InjuryRawRow } from "@/lib/injury-availability";

const MCP_TOKEN = process.env.MCP_TOKEN;
const SUPABASE_URL = process.env.NEXT_PUBLIC_SUPABASE_URL;
const SUPABASE_SERVICE_ROLE_KEY = process.env.SUPABASE_SERVICE_ROLE_KEY;

function validateBearerToken(request: Request): { ok: true } | { ok: false; response: Response } {
  if (!MCP_TOKEN) {
    return {
      ok: false,
      response: new Response(JSON.stringify({ error: "MCP token not configured" }), {
        status: 500,
        headers: { "Content-Type": "application/json" },
      }),
    };
  }

  const authHeader = request.headers.get("authorization");
  if (!authHeader || !authHeader.startsWith("Bearer ")) {
    return {
      ok: false,
      response: new Response(JSON.stringify({ error: "Missing or invalid Authorization header" }), {
        status: 401,
        headers: { "Content-Type": "application/json" },
      }),
    };
  }

  const token = authHeader.slice("Bearer ".length);
  if (token !== MCP_TOKEN) {
    return {
      ok: false,
      response: new Response(JSON.stringify({ error: "Invalid token" }), {
        status: 401,
        headers: { "Content-Type": "application/json" },
      }),
    };
  }

  return { ok: true };
}

function buildSupabase() {
  if (!SUPABASE_URL || !SUPABASE_SERVICE_ROLE_KEY) {
    throw new Error("Supabase server configuration missing");
  }
  return createClient(SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY);
}

type TextContent = { type: "text"; text: string };

function textResult(value: unknown): { content: TextContent[] } {
  return { content: [{ type: "text", text: JSON.stringify(value, null, 2) }] };
}

function errorResult(message: string): { content: TextContent[]; isError: boolean } {
  return { content: [{ type: "text", text: message }], isError: true };
}

type PlayerRow = {
  external_id: string | number;
  full_name: string;
  position: string | null;
  team_id: string | null;
  is_active: boolean;
};

type TeamRow = {
  id: string;
  external_id: string | number;
  name: string;
  abbreviation: string;
  conference: string | null;
  division: string | null;
};

type GameRow = {
  id: string;
  external_id: string;
  game_date: string;
  start_time_utc: string | null;
  status: string;
  away_team_id: string;
  home_team_id: string;
  away_score: number | null;
  home_score: number | null;
};

// Fila de `games` para get_games_by_date: incluye marcas de frescura que
// `ingest_games.py` ya escribe en la tabla (no requiere migración).
type GameFreshnessRowData = GameRow & {
  updated_at?: string | null;
  source_updated_at?: string | null;
};

type PlayerGameStatRow = {
  game_id: string;
  player_id: string;
  team_id: string;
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

async function handleMcpRequest(request: Request): Promise<Response> {
  const auth = validateBearerToken(request);
  if (!auth.ok) return auth.response;

  const supabase = buildSupabase();

  const transport = new WebStandardStreamableHTTPServerTransport({
    sessionIdGenerator: undefined,
  });

  const server = new McpServer(
    { name: "bet-nba-analytics", version: "1.0.0" },
    { capabilities: { tools: {} } }
  );

  // --- search_players ---
  server.registerTool(
    "search_players",
    {
      description: "Busca jugadores de NBA por nombre (búsqueda parcial, solo activos).",
      inputSchema: z.object({
        query: z.string().min(1).max(100).describe("Texto a buscar en el nombre del jugador"),
      }),
    },
    async ({ query }) => {
      const { data, error } = await supabase
        .from("players")
        .select("external_id, full_name, position, team_id, is_active")
        .eq("is_active", true)
        .ilike("full_name", `%${query}%`)
        .order("full_name")
        .limit(20);

      if (error) return errorResult(error.message);

      const rows = (data ?? []) as PlayerRow[];
      const teamIds = [...new Set(rows.map((p) => p.team_id).filter(Boolean))] as string[];
      const teamsMap = new Map<string, { name: string; abbreviation: string }>();
      if (teamIds.length > 0) {
        const { data: teamsData } = await supabase
          .from("teams")
          .select("id, name, abbreviation")
          .in("id", teamIds);
        for (const t of (teamsData ?? [])) {
          teamsMap.set(t.id, { name: t.name, abbreviation: t.abbreviation });
        }
      }

      return textResult(
        rows.map((p) => ({
          external_id: p.external_id,
          name: p.full_name,
          position: p.position,
          team: p.team_id ? teamsMap.get(p.team_id) ?? null : null,
          is_active: p.is_active,
        }))
      );
    }
  );

  // --- get_player ---
  server.registerTool(
    "get_player",
    {
      description: "Obtiene un jugador por su external_id.",
      inputSchema: z.object({
        external_id: z.string().describe("ID externo del jugador (ej. 2544 para LeBron James)"),
      }),
    },
    async ({ external_id }) => {
      const { data, error } = await supabase
        .from("players")
        .select("external_id, full_name, position, team_id, is_active")
        .eq("external_id", external_id)
        .maybeSingle();

      if (error) return errorResult(error.message);
      const row = data as PlayerRow | null;
      if (!row) return errorResult("Jugador no encontrado");

      let team = null;
      if (row.team_id) {
        const { data: teamData } = await supabase
          .from("teams")
          .select("name, abbreviation")
          .eq("id", row.team_id)
          .maybeSingle();
        team = teamData as { name: string; abbreviation: string } | null;
      }

      return textResult({
        external_id: row.external_id,
        name: row.full_name,
        position: row.position,
        team,
        is_active: row.is_active,
      });
    }
  );

  // --- get_player_game_log ---
  server.registerTool(
    "get_player_game_log",
    {
      description: "Obtiene el registro de partidos recientes de un jugador (últimos N, default 15).",
      inputSchema: z.object({
        external_id: z.string().describe("ID externo del jugador"),
        limit: z.number().min(1).max(50).optional().default(15).describe("Máximo número de partidos a devolver"),
      }),
    },
    async ({ external_id, limit }) => {
      const { data: playerData, error: playerError } = await supabase
        .from("players")
        .select("id, external_id")
        .eq("external_id", external_id)
        .maybeSingle();

      if (playerError) return errorResult(playerError.message);
      const playerRow = playerData as { id: string; external_id: string | number } | null;
      if (!playerRow) return errorResult("Jugador no encontrado");

      const { data: statsData, error } = await supabase
        .from("player_game_stats")
        .select(
          "game_id, team_id, started, did_not_play, minutes, points, rebounds, assists, steals, blocks, turnovers, offensive_rebounds, defensive_rebounds"
        )
        .eq("player_id", playerRow.id);

      if (error) return errorResult(error.message);

      const statRows = (statsData ?? []) as PlayerGameStatRow[];
      const gameIds = statRows.map((row) => row.game_id);
      const gamesMap = new Map<string, GameRow>();
      if (gameIds.length > 0) {
        const { data: gamesData } = await supabase
          .from("games")
          .select("id, external_id, game_date, start_time_utc, status, away_team_id, home_team_id, away_score, home_score, season")
          .in("id", gameIds);
        for (const g of (gamesData ?? [])) {
          gamesMap.set(g.id, g as GameRow);
        }
      }

      // Filtrar: solo juegos válidos (temporada regular/playoffs/Cup, no DNP, con minutos)
      const validStatRows = statRows.filter((row) => {
        const game = gamesMap.get(row.game_id);
        if (!game) return false;
        if (!isCountingGame(game.external_id)) return false;
        if (row.did_not_play || row.minutes === null) return false;
        return true;
      });

      // Orden cronológico real: más reciente primero por start_time_utc
      validStatRows.sort((a, b) => {
        const ga = gamesMap.get(a.game_id)!;
        const gb = gamesMap.get(b.game_id)!;
        return (gb.start_time_utc ?? gb.game_date).localeCompare(ga.start_time_utc ?? ga.game_date);
      });

      const limitedStats = validStatRows.slice(0, limit);

      const teamIds = new Set<string>();
      for (const g of gamesMap.values()) {
        teamIds.add(g.away_team_id);
        teamIds.add(g.home_team_id);
      }
      const teamsMap = new Map<string, { abbreviation: string; name: string }>();
      if (teamIds.size > 0) {
        const { data: teamsData } = await supabase
          .from("teams")
          .select("id, abbreviation, name")
          .in("id", Array.from(teamIds));
        for (const t of (teamsData ?? [])) {
          teamsMap.set(t.id, { abbreviation: t.abbreviation, name: t.name });
        }
      }

      return textResult(
        limitedStats.map((row) => {
          const game = gamesMap.get(row.game_id);
          let isHome: boolean | null = null;
          if (game) {
            if (row.team_id === game.home_team_id) isHome = true;
            else if (row.team_id === game.away_team_id) isHome = false;
          }
          const opponentId = isHome === null ? null : isHome ? game?.away_team_id ?? null : game?.home_team_id ?? null;
          let result: string | null = null;
          if (game && game.away_score !== null && game.home_score !== null) {
            if (isHome) {
              result = game.home_score > game.away_score ? "W" : game.home_score < game.away_score ? "L" : "T";
            } else {
              result = game.away_score > game.home_score ? "W" : game.away_score < game.home_score ? "L" : "T";
            }
          }
          return {
            game_id: game?.external_id ?? null,
            date: game?.game_date ?? null,
            start_time_utc: game?.start_time_utc ?? null,
            status: game?.status ?? null,
            team: row.team_id ? teamsMap.get(row.team_id)?.abbreviation ?? null : null,
            opponent: opponentId ? teamsMap.get(opponentId)?.abbreviation ?? null : null,
            home: isHome,
            result,
            started: row.started,
            did_not_play: row.did_not_play,
            minutes: row.minutes,
            points: row.points,
            rebounds: row.rebounds,
            assists: row.assists,
            steals: row.steals,
            blocks: row.blocks,
            turnovers: row.turnovers,
            offensive_rebounds: row.offensive_rebounds,
            defensive_rebounds: row.defensive_rebounds,
          };
        })
      );
    }
  );

  // --- get_games_by_date ---
  server.registerTool(
    "get_games_by_date",
    {
      description:
        "Obtiene los partidos de una fecha específica (YYYY-MM-DD, día oficial NBA en hora del Este). " +
        "Cada partido incluye game_date (fecha de calendario ET), start_time_utc (instante real de inicio en UTC), " +
        "status, marcador, updated_at/source_updated_at (cuándo se sincronizó), data_source y stale. " +
        "stale=true indica que el partido está scheduled o in_progress y su última sincronización tiene más de " +
        `${LIVE_STALE_AFTER_MINUTES} minutos: no usar estados/marcadores en vivo como dato confiable.`,
      inputSchema: z.object({
        date: z.string().regex(/^\d{4}-\d{2}-\d{2}$/).describe("Fecha en formato YYYY-MM-DD"),
      }),
    },
    async ({ date }) => {
      const { data, error } = await supabase
        .from("games")
        .select(
          "external_id, game_date, start_time_utc, status, away_team_id, home_team_id, away_score, home_score, updated_at, source_updated_at"
        )
        .eq("game_date", date)
        .order("start_time_utc", { ascending: true });

      if (error) return errorResult(error.message);

      const gameRows = (data ?? []) as GameFreshnessRowData[];
      const teamIds = new Set<string>();
      for (const g of gameRows) {
        teamIds.add(g.away_team_id);
        teamIds.add(g.home_team_id);
      }
      const teamsMap = new Map<string, { abbreviation: string; name: string }>();
      if (teamIds.size > 0) {
        const { data: teamsData } = await supabase
          .from("teams")
          .select("id, abbreviation, name")
          .in("id", Array.from(teamIds));
        for (const t of (teamsData ?? [])) {
          teamsMap.set(t.id, { abbreviation: t.abbreviation, name: t.name });
        }
      }

      const now = new Date();
      return textResult(
        gameRows.map((g) => {
          const freshness = assessGameFreshness(
            {
              status: g.status,
              start_time_utc: g.start_time_utc,
              updated_at: g.updated_at ?? null,
              source_updated_at: g.source_updated_at ?? null,
            },
            now,
          );
          const dates = presentGameDates(g.game_date, g.start_time_utc);
          return {
            game_id: g.external_id,
            // Fecha oficial del día de juego NBA (ET), YYYY-MM-DD. No es el instante de inicio.
            game_date: dates.game_date,
            // Instante UTC de inicio real (fuente cronológica). Puede caer en día UTC siguiente.
            start_time_utc: dates.start_time_utc,
            status: g.status,
            away: {
              abbreviation: teamsMap.get(g.away_team_id)?.abbreviation ?? null,
              name: teamsMap.get(g.away_team_id)?.name ?? null,
              score: g.away_score,
            },
            home: {
              abbreviation: teamsMap.get(g.home_team_id)?.abbreviation ?? null,
              name: teamsMap.get(g.home_team_id)?.name ?? null,
              score: g.home_score,
            },
            updated_at: g.updated_at ?? null,
            source_updated_at: g.source_updated_at ?? null,
            // Fuente que realizó la última sincronización (ESPN en producción).
            data_source: "espn",
            stale: freshness.stale,
            data_age_minutes: freshness.age_minutes,
            stale_after_minutes: freshness.stale_after_minutes,
            stale_reason: freshness.reason,
          };
        })
      );
    }
  );

  // --- get_game_boxscore ---
  server.registerTool(
    "get_game_boxscore",
    {
      description: "Obtiene el boxscore completo de un partido por su external_id.",
      inputSchema: z.object({
        external_id: z.string().describe("ID externo del partido (ej. 0022400123)"),
      }),
    },
    async ({ external_id }) => {
      const { data: gameData, error: gameError } = await supabase
        .from("games")
        .select("id, external_id, game_date, start_time_utc, status, away_team_id, home_team_id, away_score, home_score")
        .eq("external_id", external_id)
        .maybeSingle();

      if (gameError) return errorResult(gameError.message);
      const gameRow = gameData as GameRow | null;
      if (!gameRow) return errorResult("Partido no encontrado");

      const { data: statsData, error: statsError } = await supabase
        .from("player_game_stats")
        .select("player_id, team_id, started, did_not_play, minutes, points, rebounds, assists, steals, blocks, turnovers, offensive_rebounds, defensive_rebounds")
        .eq("game_id", gameRow.id);

      if (statsError) return errorResult(statsError.message);

      const statRows = (statsData ?? []) as PlayerGameStatRow[];
      const playerIds = [...new Set(statRows.map((s) => s.player_id))];
      const playersMap = new Map<string, { external_id: string | number; full_name: string }>();
      if (playerIds.length > 0) {
        const { data: playersData } = await supabase
          .from("players")
          .select("id, external_id, full_name")
          .in("id", playerIds);
        for (const p of (playersData ?? [])) {
          playersMap.set(p.id, { external_id: p.external_id, full_name: p.full_name });
        }
      }

      const teamsMap = new Map<string, { abbreviation: string }>();
      for (const tid of [gameRow.away_team_id, gameRow.home_team_id]) {
        const { data: teamData } = await supabase
          .from("teams")
          .select("abbreviation")
          .eq("id", tid)
          .maybeSingle();
        if (teamData) teamsMap.set(tid, { abbreviation: (teamData as { abbreviation: string }).abbreviation });
      }

      return textResult({
        game: {
          game_id: gameRow.external_id,
          date: gameRow.game_date,
          start_time_utc: gameRow.start_time_utc,
          status: gameRow.status,
          away_team: teamsMap.get(gameRow.away_team_id)?.abbreviation ?? null,
          home_team: teamsMap.get(gameRow.home_team_id)?.abbreviation ?? null,
          away_score: gameRow.away_score,
          home_score: gameRow.home_score,
        },
        players: statRows.map((s) => ({
          player_id: playersMap.get(s.player_id)?.external_id ?? null,
          player_name: playersMap.get(s.player_id)?.full_name ?? null,
          team: teamsMap.get(s.team_id)?.abbreviation ?? null,
          started: s.started,
          did_not_play: s.did_not_play,
          minutes: s.minutes,
          points: s.points,
          rebounds: s.rebounds,
          assists: s.assists,
          steals: s.steals,
          blocks: s.blocks,
          turnovers: s.turnovers,
          offensive_rebounds: s.offensive_rebounds,
          defensive_rebounds: s.defensive_rebounds,
        })),
      });
    }
  );

  // --- get_team_trends ---
  server.registerTool(
    "get_team_trends",
    {
      description: "Obtiene tendencias recientes de un equipo (últimos 15 partidos y posición en conferencia).",
      inputSchema: z.object({
        team_abbreviation: z.string().min(2).max(4).describe("Abreviatura del equipo (ej. LAL, GSW)"),
        season: z.string().optional().describe("Temporada (ej. 2024-25). Si no se indica, usa la actual."),
      }),
    },
    async ({ team_abbreviation, season }) => {
      const { data: teamData, error: teamError } = await supabase
        .from("teams")
        .select("id, external_id, name, abbreviation, conference, division")
        .eq("abbreviation", team_abbreviation.toUpperCase())
        .maybeSingle();

      if (teamError) return errorResult(teamError.message);
      const teamRow = teamData as TeamRow | null;
      if (!teamRow) return errorResult("Equipo no encontrado");

      const currentSeason = season ?? (() => {
        const now = new Date();
        const y = now.getUTCFullYear();
        return now.getUTCMonth() + 1 >= 10 ? `${y}-${String(y + 1).slice(-2)}` : `${y - 1}-${String(y).slice(-2)}`;
      })();

      const { data: gamesData, error: gamesError } = await supabase
        .from("games")
        .select("external_id, game_date, start_time_utc, status, away_team_id, home_team_id, away_score, home_score")
        .or(`away_team_id.eq.${teamRow.id},home_team_id.eq.${teamRow.id}`)
        .eq("season", currentSeason)
        .eq("status", "finished")
        .order("start_time_utc", { ascending: false })
        .limit(15);

      if (gamesError) return errorResult(gamesError.message);

      const gameRows = (gamesData ?? []) as GameRow[];

      // Resolver UUIDs de rivales a abreviaturas
      const rivalIds = new Set<string>();
      for (const g of gameRows) {
        rivalIds.add(g.home_team_id === teamRow.id ? g.away_team_id : g.home_team_id);
      }
      const teamsMap = new Map<string, string>();
      if (rivalIds.size > 0) {
        const { data: teamsData } = await supabase
          .from("teams")
          .select("id, abbreviation")
          .in("id", Array.from(rivalIds));
        for (const t of (teamsData ?? [])) {
          teamsMap.set(t.id, t.abbreviation);
        }
      }

      const { data: standingData, error: standingError } = await supabase
        .from("standings")
        .select("snapshot_date, conference_rank, division_rank, wins, losses, win_pct, current_streak, home_record, away_record, last_ten_record")
        .eq("team_id", teamRow.id)
        .eq("season", currentSeason)
        .order("snapshot_date", { ascending: false })
        .maybeSingle();

      if (standingError) return errorResult(standingError.message);

      return textResult({
        team: {
          abbreviation: teamRow.abbreviation,
          name: teamRow.name,
          conference: teamRow.conference,
          division: teamRow.division,
        },
        season: currentSeason,
        standing: standingData ?? null,
        recent_games: gameRows.map((g) => {
          const isHome = g.home_team_id === teamRow.id;
          const opponentId = isHome ? g.away_team_id : g.home_team_id;
          return {
            game_id: g.external_id,
            date: g.game_date,
            status: g.status,
            is_home: isHome,
            opponent: teamsMap.get(opponentId) ?? opponentId,
            score_for: isHome ? g.home_score : g.away_score,
            score_against: isHome ? g.away_score : g.home_score,
            result: g.home_score !== null && g.away_score !== null
              ? (isHome
                ? (g.home_score > g.away_score ? "W" : g.home_score < g.away_score ? "L" : "T")
                : (g.away_score > g.home_score ? "W" : g.away_score < g.home_score ? "L" : "T"))
              : null,
          };
        }),
      });
    }
  );

  // --- get_player_trends ---
  server.registerTool(
    "get_player_trends",
    {
      description: "Obtiene promedios de temporada y récents de un jugador.",
      inputSchema: z.object({
        external_id: z.string().describe("ID externo del jugador"),
        season: z.string().optional().describe("Temporada (ej. 2024-25). Si no se indica, usa la actual."),
      }),
    },
    async ({ external_id, season }) => {
      const { data: playerData, error: playerError } = await supabase
        .from("players")
        .select("id, external_id, full_name, position, team_id")
        .eq("external_id", external_id)
        .maybeSingle();

      if (playerError) return errorResult(playerError.message);
      const playerRow = playerData as { id: string; external_id: string | number; full_name: string; position: string | null; team_id: string | null } | null;
      if (!playerRow) return errorResult("Jugador no encontrado");

      const currentSeason = season ?? (() => {
        const now = new Date();
        const y = now.getUTCFullYear();
        return now.getUTCMonth() + 1 >= 10 ? `${y}-${String(y + 1).slice(-2)}` : `${y - 1}-${String(y).slice(-2)}`;
      })();

      const { data: seasonStatsData, error: seasonStatsError } = await supabase
        .from("player_season_stats")
        .select("games_played, minutes_per_game, points_per_game, rebounds_per_game, assists_per_game, steals_per_game, blocks_per_game, turnovers_per_game")
        .eq("player_id", playerRow.id)
        .eq("season", currentSeason)
        .eq("season_type", "Regular Season")
        .maybeSingle();

      if (seasonStatsError) return errorResult(seasonStatsError.message);

      const { data: gameLogsData, error: gameLogsError } = await supabase
        .from("player_game_stats")
        .select("game_id, minutes, points, rebounds, assists, steals, blocks, turnovers, did_not_play, started")
        .eq("player_id", playerRow.id)
        .eq("season", currentSeason);

      if (gameLogsError) return errorResult(gameLogsError.message);

      const statRows = (gameLogsData ?? []) as PlayerGameStatRow[];
      const gameIds = statRows.map((row) => row.game_id);
      const gamesMap = new Map<string, GameRow>();
      if (gameIds.length > 0) {
        const { data: gamesData } = await supabase
          .from("games")
          .select("id, external_id, game_date, start_time_utc")
          .in("id", gameIds);
        for (const g of (gamesData ?? [])) {
          gamesMap.set(g.id, g as GameRow);
        }
      }

      // Filtrar: solo juegos válidos (temporada regular/playoffs/Cup, no DNP, con minutos)
      const validGames = statRows.filter((g) => {
        const game = gamesMap.get(g.game_id);
        if (!game) return false;
        if (!isCountingGame(game.external_id)) return false;
        if (g.did_not_play || g.minutes === null) return false;
        return true;
      });

      // Orden cronológico real: más reciente primero por start_time_utc
      validGames.sort((a, b) => {
        const ga = gamesMap.get(a.game_id)!;
        const gb = gamesMap.get(b.game_id)!;
        return (gb.start_time_utc ?? gb.game_date).localeCompare(ga.start_time_utc ?? ga.game_date);
      });

      const recent15 = validGames.slice(0, 15);

      const avg = (field: string, rows: PlayerGameStatRow[]): number | null => {
        const vals = rows.map((r) => (r as unknown as Record<string, number | null>)[field]).filter((v): v is number => v !== null);
        return vals.length > 0 ? vals.reduce((a: number, b: number) => a + b, 0) / vals.length : null;
      };

      const round2 = (v: number | null): number | null => v === null ? null : Math.round(v * 100) / 100;

      return textResult({
        player: {
          external_id: playerRow.external_id,
          name: playerRow.full_name,
          position: playerRow.position,
        },
        season: currentSeason,
        season_averages: seasonStatsData
          ? {
              games_played: (seasonStatsData as Record<string, number | null>).games_played,
              minutes_per_game: round2((seasonStatsData as Record<string, number | null>).minutes_per_game),
              points_per_game: round2((seasonStatsData as Record<string, number | null>).points_per_game),
              rebounds_per_game: round2((seasonStatsData as Record<string, number | null>).rebounds_per_game),
              assists_per_game: round2((seasonStatsData as Record<string, number | null>).assists_per_game),
              steals_per_game: round2((seasonStatsData as Record<string, number | null>).steals_per_game),
              blocks_per_game: round2((seasonStatsData as Record<string, number | null>).blocks_per_game),
              turnovers_per_game: round2((seasonStatsData as Record<string, number | null>).turnovers_per_game),
            }
          : null,
        recent_15: {
          games: recent15.length,
          minutes: round2(avg("minutes", recent15)),
          points: round2(avg("points", recent15)),
          rebounds: round2(avg("rebounds", recent15)),
          assists: round2(avg("assists", recent15)),
          steals: round2(avg("steals", recent15)),
          blocks: round2(avg("blocks", recent15)),
          turnovers: round2(avg("turnovers", recent15)),
        },
      });
    }
  );

  // --- get_injuries ---
  server.registerTool(
    "get_injuries",
    {
      description:
        "Obtiene los reportes reales de lesión/disponibilidad de jugadores NBA (ESPN + NBA Official Injury Report). " +
        "Por defecto devuelve solo jugadores con reporte real (reported=true), sin el relleno de jugadores sin reporte. " +
        "Campos ESPN: status (estado original de ESPN, sin reescribir), designation (categoría derivada: Out, Questionable, Doubtful, Probable, Day-To-Day, Available o Unknown), " +
        "reason (texto de la nota), updated_at (hora de sincronización del snapshot, NO la fecha de la nota), " +
        "note_published_at (fecha de publicación de la nota en ESPN), note_age_hours, fantasy_status (OUT/GTD/OFS de ESPN), " +
        "injury_type, return_date, freshness (vigente/desactualizada/no_verificable), reliability (confirmado/incierto/desactualizado) y stale. " +
        "Campos combinados: availability_status (estado combinado conservador), available_confirmed, confidence, presence, conflict, conflict_reason, pick_eligible, sources (procedencia: ESPN y/o nba_official con url/fecha/frescura), official_status, official_matchup, official_game_date y validation_notes. " +
        "Reglas: solo un Available explícito, vigente y válido para el partido confirma disponibilidad; Not Yet Submitted y jugadores no listados nunca son Available; un reporte posterior al inicio del partido no valida; una discrepancia entre fuentes deja Unknown y excluye de picks oficiales. " +
        "Una nota antigua o de otro día se marca desactualizada/stale: no debe usarse como disponibilidad actual.",
      inputSchema: z.object({
        team_abbreviation: z.string().min(2).max(4).optional().describe("Filtrar por abreviatura de equipo (ej. LAL)"),
        include_unreported: z.boolean().optional().describe("Si es true, incluye también jugadores activos sin reporte (Unknown, reported=false). Por defecto false."),
      }),
    },
    async ({ team_abbreviation, include_unreported }) => {
      const cutoff = new Date(Date.now() - 96 * 3600 * 1000).toISOString();
      const includeUnreported = include_unreported === true;

      let teamIdFilter: string | null = null;
      if (team_abbreviation) {
        const { data: teamData } = await supabase
          .from("teams")
          .select("id")
          .eq("abbreviation", team_abbreviation.toUpperCase())
          .maybeSingle();
        if (teamData) {
          teamIdFilter = (teamData as { id: string }).id;
        }
      }

      let teamPlayerIds: Set<string> | null = null;
      if (teamIdFilter) {
        const { data: teamPlayers } = await supabase
          .from("players")
          .select("id")
          .eq("team_id", teamIdFilter);
        teamPlayerIds = new Set((teamPlayers ?? []).map((p: { id: string }) => p.id));
      }

      let query = supabase
        .from("injury_snapshots")
        .select("player_id, team_id, snapshot_at, status, designation, reason, source, source_url, raw_payload")
        .gte("snapshot_at", cutoff)
        .order("snapshot_at", { ascending: false });

      if (teamIdFilter) {
        query = query.eq("team_id", teamIdFilter);
      }

      const { data: injuriesData, error } = await query;
      if (error) return errorResult(error.message);

      const injuryRows = (injuriesData ?? []) as InjuryRawRow[];
      const candidateRows = teamPlayerIds
        ? injuryRows.filter((row) => teamPlayerIds!.has(row.player_id))
        : injuryRows;

      const playerIds = [...new Set(candidateRows.map((i) => i.player_id))];
      const playersMap = new Map<string, { full_name: string; external_id: string | number }>();
      if (playerIds.length > 0) {
        const { data: playersData } = await supabase
          .from("players")
          .select("id, external_id, full_name")
          .in("id", playerIds);
        for (const p of (playersData ?? [])) {
          playersMap.set(p.id, { full_name: p.full_name, external_id: p.external_id });
        }
      }

      const teamIds = [...new Set(candidateRows.map((i) => i.team_id).filter(Boolean))] as string[];
      const teamsMap = new Map<string, string>();
      if (teamIds.length > 0) {
        const { data: teamsData } = await supabase
          .from("teams")
          .select("id, abbreviation")
          .in("id", teamIds);
        for (const t of (teamsData ?? [])) {
          teamsMap.set(t.id, t.abbreviation);
        }
      }

      // Contexto de partido por jugador (jornada ET de hoy/mañana) para validar
      // la fuente oficial (fecha, equipos y hora de inicio).
      const etDay = (date: Date) =>
        new Intl.DateTimeFormat("en-CA", { timeZone: "America/New_York" }).format(date);
      const today = etDay(new Date());
      const tomorrow = etDay(new Date(Date.now() + 24 * 3600 * 1000));
      const { data: gameData } = await supabase
        .from("games")
        .select("external_id,start_time_utc,game_date,away_team_id,home_team_id")
        .in("game_date", [today, tomorrow]);
      type GameContext = {
        game_id: string | null;
        game_date: string | null;
        away: { abbreviation: string | null };
        home: { abbreviation: string | null };
        start_time_utc: string | null;
      };
      // Un equipo puede jugar dos días seguidos (hoy y mañana): se indexa por
      // equipo + fecha para no mezclar partidos.
      const gamesByTeamDate = new Map<string, GameContext>();
      const gamesByTeam = new Map<string, GameContext[]>();
      for (const game of (gameData ?? []) as Array<{ external_id: string; start_time_utc: string | null; game_date: string | null; away_team_id: string; home_team_id: string }>) {
        const context: GameContext = {
          game_id: game.external_id,
          game_date: game.game_date,
          away: { abbreviation: teamsMap.get(game.away_team_id) ?? null },
          home: { abbreviation: teamsMap.get(game.home_team_id) ?? null },
          start_time_utc: game.start_time_utc,
        };
        for (const teamId of [game.away_team_id, game.home_team_id]) {
          gamesByTeamDate.set(`${teamId}:${String(game.game_date ?? "").slice(0, 10)}`, context);
          const list = gamesByTeam.get(teamId) ?? [];
          list.push(context);
          gamesByTeam.set(teamId, list);
        }
      }
      const playerTeamByPlayer = new Map<string, string | null>();
      const officialDateByPlayer = new Map<string, string>();
      for (const row of candidateRows) {
        if (!playerTeamByPlayer.has(row.player_id)) playerTeamByPlayer.set(row.player_id, row.team_id ?? null);
        if (!officialDateByPlayer.has(row.player_id)) {
          const payload = (row.raw_payload ?? {}) as Record<string, unknown>;
          const inner = (payload.row ?? {}) as Record<string, unknown>;
          const gameDate = typeof inner.game_date === "string" ? inner.game_date.slice(0, 10) : null;
          if (gameDate) officialDateByPlayer.set(row.player_id, gameDate);
        }
      }
      const gameByPlayerId = new Map<string, GameContext>();
      for (const [playerId, teamId] of playerTeamByPlayer) {
        if (!teamId) continue;
        const wantedDate = officialDateByPlayer.get(playerId);
        if (wantedDate && gamesByTeamDate.has(`${teamId}:${wantedDate}`)) {
          gameByPlayerId.set(playerId, gamesByTeamDate.get(`${teamId}:${wantedDate}`)!);
          continue;
        }
        const list = gamesByTeam.get(teamId) ?? [];
        if (list.length) {
          // Próximo partido (hoy si existe, si no el siguiente).
          list.sort((a, b) => String(a.game_date ?? "").localeCompare(String(b.game_date ?? "")));
          gameByPlayerId.set(playerId, list[0]);
        }
      }

      const views = buildCombinedInjuryViews(candidateRows, {
        now: new Date(),
        playerById: playersMap,
        teamAbbreviationById: teamsMap,
        includeUnreported: includeUnreported === true,
        gameDay: today,
        gameByPlayerId,
      });
      return textResult(views);
    }
  );

  // --- get_player_prop_odds (PropLine) ---
  server.registerTool(
    "get_player_prop_odds",
    {
      description: "Obtiene cuotas de player props NBA desde PropLine (backend).",
      inputSchema: z.object({
        event_id: z.string().optional().describe("ID de evento PropLine"),
        date: z.string().optional().describe("Fecha YYYY-MM-DD para filtrar eventos"),
        player: z.string().optional().describe("Nombre parcial del jugador"),
        market: z.string().optional().describe("Mercado PropLine (player_points, etc.)"),
      }),
    },
    async ({ event_id, date, player, market }) => {
      try {
        const { fetchPropLineEvents, fetchPropLineOdds, normalizePropLineOdds } = await import("@/lib/propline");
        let events: unknown[] = [];
        if (event_id) {
          events = [{ id: event_id }];
        } else {
          const all = await fetchPropLineEvents();
          events = date ? all.filter((e) => String((e as Record<string,unknown>).commence_time ?? "").startsWith(date)) : all.slice(0, 3);
        }
        const rows: unknown[] = [];
        for (const ev of events.slice(0, 5)) {
          const payload = await fetchPropLineOdds(String((ev as Record<string,unknown>).id));
          const normalized = normalizePropLineOdds(payload);
          for (const r of normalized) {
            if (player && !String(r.player ?? "").toLowerCase().includes(player.toLowerCase())) continue;
            if (market && r.market !== market) continue;
            rows.push(r);
          }
        }
        return textResult(rows);
      } catch (e) {
        return errorResult(String(e));
      }
    }
  );

  await server.connect(transport);
  return transport.handleRequest(request);
}

export async function POST(request: Request): Promise<Response> {
  return handleMcpRequest(request);
}

export async function GET(request: Request): Promise<Response> {
  return handleMcpRequest(request);
}

export async function DELETE(request: Request): Promise<Response> {
  return handleMcpRequest(request);
}
