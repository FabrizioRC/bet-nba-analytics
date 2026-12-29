"use client";

import { useMemo, useState } from "react";
import { PlayerHeadshot, TeamLogo } from "@/components/nba-media";
import { formatPeruDateTime, formatPeruGameDate } from "@/lib/date-time";
import { buildPlayerMatchupHistory } from "@/lib/matchup-history";
import type { GamesData } from "@/lib/platform-data";
import type { TrendPlayer } from "@/lib/trends";

type MatchupsData = {
  players: TrendPlayer[];
  games: GamesData["games"];
  gameStats: GamesData["playerStats"];
};

function injuryLabel(status: string): string {
  const normalized = status.toLowerCase();
  if (normalized === "available") return "Disponible";
  if (normalized === "out") return "Fuera";
  if (normalized === "questionable") return "Duda";
  if (normalized === "probable") return "Probable";
  if (normalized.includes("day")) return "Día a día";
  return status;
}

function average(values: Array<number | null>): number | null {
  const valid = values.filter((value): value is number => value !== null);
  return valid.length ? valid.reduce((sum, value) => sum + value, 0) / valid.length : null;
}

function resultForGame(
  game: GamesData["games"][number],
  teamId: string,
): { teamScore: number; opponentScore: number; won: boolean } | null {
  const teamScore =
    game.home_team_id === teamId ? game.home_score : game.away_team_id === teamId ? game.away_score : null;
  const opponentScore =
    game.home_team_id === teamId ? game.away_score : game.away_team_id === teamId ? game.home_score : null;
  if (teamScore === null || opponentScore === null) return null;
  return { teamScore, opponentScore, won: teamScore > opponentScore };
}

export function MatchupsDashboard({
  data,
  initialPlayerId,
  initialGameId,
}: {
  data: MatchupsData;
  initialPlayerId: string;
  initialGameId: string;
}) {
  const [playerId, setPlayerId] = useState(initialPlayerId);
  const [gameId, setGameId] = useState(initialGameId);

  const player = data.players.find((item) => item.id === playerId) ?? null;
  const games = useMemo(
    () =>
      data.games
        .filter(
          (game) =>
            game.status === "scheduled" &&
            player &&
            (game.home_team_id === player.teamId ||
              game.away_team_id === player.teamId),
        )
        .sort((left, right) =>
          (left.start_time_utc ?? left.game_date).localeCompare(
            right.start_time_utc ?? right.game_date,
          ),
        ),
    [data.games, player],
  );
  const selectedGame =
    games.find((game) => game.id === gameId) ?? games[0] ?? null;
  const opponentId = selectedGame
    ? selectedGame.home_team_id === player?.teamId
      ? selectedGame.away_team_id
      : selectedGame.home_team_id
    : null;
  const opponentTeam = data.games
    .flatMap((game) => [game.awayTeam, game.homeTeam])
    .find((team) => team?.id === opponentId);
  const team = data.games
    .flatMap((game) => [game.awayTeam, game.homeTeam])
    .find((item) => item?.id === player?.teamId);

  const teamHistory = useMemo(() => {
    if (!player?.teamId || !opponentId) return [];
    return data.games
      .filter(
        (game) =>
          game.status === "finished" &&
          ((game.home_team_id === player.teamId &&
            game.away_team_id === opponentId) ||
            (game.away_team_id === player.teamId &&
              game.home_team_id === opponentId)),
      )
      .sort((left, right) =>
        (right.start_time_utc ?? right.game_date).localeCompare(
          left.start_time_utc ?? left.game_date,
        ),
      )
      .slice(0, 15);
  }, [data, player, opponentId]);

  const playerHistory = useMemo(() => {
    if (!player) return [];
    // Historial del jugador vs rival: usa el equipo con el que jugó cada
    // partido (stat.team_id), nunca su equipo actual para decidir el rival.
    return buildPlayerMatchupHistory(data.games, data.gameStats, player.id, {
      opponentId,
      limit: 15,
    });
  }, [data.gameStats, data.games, player, opponentId]);

  const teamResults = teamHistory
    .map((game) => resultForGame(game, player?.teamId ?? ""))
    .filter((item): item is NonNullable<typeof item> => item !== null);
  const teamWins = teamResults.filter((item) => item.won).length;
  const teamAvgPoints = average(teamResults.map((item) => item.teamScore));
  const teamAvgAllowed = average(teamResults.map((item) => item.opponentScore));
  const playerPts = average(playerHistory.map((item) => item.stat.points));
  const playerReb = average(playerHistory.map((item) => item.stat.rebounds));
  const playerAst = average(playerHistory.map((item) => item.stat.assists));
  const teamInjuries = data.players.filter(
    (item) =>
      item.teamId === player?.teamId &&
      item.injury &&
      item.injury.status.toLowerCase() !== "available",
  );

  return (
    <div className="page-enter space-y-6 p-5 md:p-8 xl:p-10">
      <section className="page-hero">
        <div>
          <p className="section-eyebrow">BET / NBA / MATCHUPS</p>
          <h2 className="mt-3 text-3xl font-black md:text-4xl">Matchups inteligentes</h2>
          <p className="mt-3 max-w-3xl text-sm leading-6 text-slate-400">
            Compara historial de jugador y equipo contra el rival, disponibilidad actual y estadísticas reales.
          </p>
        </div>
        <div className="hero-basketball" aria-hidden="true" />
      </section>

      <section className="filter-panel">
        <div className="filter-heading">
          <div>
            <p className="section-eyebrow">Contexto</p>
            <h3 className="mt-1 text-lg font-black">Jugador y próximo partido</h3>
          </div>
          <span className="result-count">{data.players.length} jugadores activos</span>
        </div>
        <div className="mt-5 grid gap-3 md:grid-cols-2">
          <label className="filter-field">
            <span>Jugador</span>
            <select
              value={playerId}
              onChange={(event) => {
                setPlayerId(event.target.value);
                setGameId("");
              }}
            >
              {data.players.map((option) => (
                <option key={option.id} value={option.id}>{option.name}</option>
              ))}
            </select>
          </label>
          <label className="filter-field">
            <span>Próximo partido</span>
            <select value={gameId} onChange={(event) => setGameId(event.target.value)}>
              {games.map((option) => (
                <option key={option.id} value={option.id}>
                  {option.awayTeam?.abbreviation ?? "—"} @ {option.homeTeam?.abbreviation ?? "—"} · {formatPeruGameDate(option.start_time_utc, option.game_date)}
                </option>
              ))}
            </select>
          </label>
        </div>
      </section>

      {!player || !selectedGame ? (
        <div className="surface-card p-8 text-center text-sm text-slate-500">
          Selecciona un jugador con un partido programado.
        </div>
      ) : (
        <>
          <section className="surface-card p-5 md:p-6">
            <div className="flex flex-wrap items-center justify-between gap-5">
              <div className="flex items-center gap-4">
                {team ? <TeamLogo teamId={team.external_id} abbreviation={team.abbreviation} size={74} /> : null}
                <div>
                  <p className="section-eyebrow">Próximo enfrentamiento</p>
                  <h2 className="mt-1 text-2xl font-black">
                    {team?.abbreviation ?? "—"} <span className="text-slate-600">vs</span>{" "}
                    {opponentTeam?.abbreviation ?? "—"}
                  </h2>
                  <p className="mt-1 text-sm text-slate-400">
                    {formatPeruGameDate(selectedGame.start_time_utc, selectedGame.game_date)} ·{" "}
                    {formatPeruDateTime(selectedGame.start_time_utc)}
                  </p>
                </div>
              </div>
              {opponentTeam ? (
                <TeamLogo teamId={opponentTeam.external_id} abbreviation={opponentTeam.abbreviation} size={74} />
              ) : null}
            </div>
          </section>

          <section className="grid gap-6 xl:grid-cols-[.85fr_1.15fr]">
            <div className="surface-card p-5 md:p-6">
              <p className="section-eyebrow">Jugador</p>
              <div className="mt-4 flex items-center gap-4">
                <PlayerHeadshot playerId={player.externalId} name={player.name} size={86} />
                <div className="min-w-0">
                  <h3 className="truncate text-xl font-black">{player.name}</h3>
                  <p className="mt-1 text-sm text-slate-400">
                    {player.teamName ?? "Equipo no disponible"} · {player.position ?? "Sin posición"}
                  </p>
                  {player.injury ? (
                    <div className="mt-3 rounded-xl border border-white/10 bg-[#0b0f18] p-3">
                      <p className={`text-sm font-black ${player.injury.status.toLowerCase() === "available" ? "text-emerald-400" : "text-orange-400"}`}>
                        {injuryLabel(player.injury.status)}
                      </p>
                      {player.injury.reason ? <p className="mt-1 text-xs leading-5 text-slate-400">{player.injury.reason}</p> : null}
                      {player.injury.previousStatus &&
                      player.injury.status.toLowerCase() === "available" &&
                      player.injury.previousStatus.toLowerCase() !== "available" ? (
                        <p className="mt-2 text-xs font-bold text-emerald-300">
                          Retorno detectado: {injuryLabel(player.injury.previousStatus)} → Disponible
                        </p>
                      ) : null}
                      <p className="mt-2 text-[10px] uppercase tracking-wider text-slate-600">
                        Fuente: {player.injury.source}
                      </p>
                    </div>
                  ) : (
                    <p className="mt-3 text-xs text-slate-500">Sin reporte de disponibilidad.</p>
                  )}
                </div>
              </div>
            </div>

            <div className="surface-card p-5 md:p-6">
              <p className="section-eyebrow">Equipo</p>
              <h3 className="mt-1 text-xl font-black">{team?.name ?? "Equipo no disponible"}</h3>
              <p className="mt-2 text-sm text-slate-400">
                {teamInjuries.length === 0
                  ? "Sin lesiones reportadas en la plantilla actual."
                  : `${teamInjuries.length} jugador(es) con reporte de disponibilidad.`}
              </p>
              <div className="mt-4 flex flex-wrap gap-2">
                {teamInjuries.slice(0, 8).map((item) => (
                  <span key={item.id} className="rounded-full border border-orange-500/20 bg-orange-500/10 px-3 py-1.5 text-xs text-orange-300">
                    {item.name} · {item.injury ? injuryLabel(item.injury.status) : ""}
                  </span>
                ))}
              </div>
            </div>
          </section>

          <section className="grid gap-6 xl:grid-cols-2">
            <div className="surface-card p-5 md:p-6">
              <p className="section-eyebrow">Historial jugador vs rival</p>
              <h3 className="mt-1 text-xl font-black">{player.name} vs {opponentTeam?.abbreviation ?? "rival"}</h3>
              <div className="mt-5 grid grid-cols-3 gap-3">
                {[
                  ["PTS", playerPts],
                  ["REB", playerReb],
                  ["AST", playerAst],
                ].map(([label, value]) => (
                  <div key={String(label)} className="stat-card">
                    <p className="text-[10px] uppercase tracking-wider text-slate-500">{label}</p>
                    <p className="mt-2 text-2xl font-black">{typeof value === "number" ? value.toFixed(1) : "—"}</p>
                  </div>
                ))}
              </div>
              <div className="mt-5 space-y-2">
                {playerHistory.slice(0, 8).map(({ game, stat }) => (
                  <div key={game.id} className="ranking-row">
                    <span className="min-w-0 flex-1">
                      <span className="block text-sm font-bold">{formatPeruGameDate(game.start_time_utc, game.game_date)}</span>
                      <span className="text-xs text-slate-500">{game.awayTeam?.abbreviation} @ {game.homeTeam?.abbreviation}</span>
                    </span>
                    <span className="text-xs font-bold text-orange-400">{stat.points ?? "—"} PTS</span>
                    <span className="text-xs text-slate-400">{stat.rebounds ?? "—"} REB</span>
                    <span className="text-xs text-slate-400">{stat.assists ?? "—"} AST</span>
                  </div>
                ))}
                {playerHistory.length === 0 ? <p className="empty-state">Sin partidos anteriores contra este rival.</p> : null}
              </div>
            </div>

            <div className="surface-card p-5 md:p-6">
              <p className="section-eyebrow">Historial equipo vs rival</p>
              <h3 className="mt-1 text-xl font-black">{team?.name ?? "Equipo"} vs {opponentTeam?.name ?? "rival"}</h3>
              <div className="mt-5 grid grid-cols-3 gap-3">
                {[
                  ["Registro", `${teamWins}-${teamResults.length - teamWins}`],
                  ["PTS", teamAvgPoints?.toFixed(1) ?? "—"],
                  ["REC.", teamAvgAllowed?.toFixed(1) ?? "—"],
                ].map(([label, value]) => (
                  <div key={String(label)} className="stat-card">
                    <p className="text-[10px] uppercase tracking-wider text-slate-500">{label}</p>
                    <p className="mt-2 text-2xl font-black">{value}</p>
                  </div>
                ))}
              </div>
              <div className="mt-5 space-y-2">
                {teamHistory.slice(0, 8).map((game) => {
                  const result = resultForGame(game, player?.teamId ?? "");
                  return (
                    <div key={game.id} className="ranking-row">
                      <span className={`status-dot ${result?.won ? "is-success" : "is-warning"}`} />
                      <span className="min-w-0 flex-1">
                        <span className="block text-sm font-bold">{formatPeruGameDate(game.start_time_utc, game.game_date)}</span>
                        <span className="text-xs text-slate-500">{game.awayTeam?.abbreviation} @ {game.homeTeam?.abbreviation}</span>
                      </span>
                      <span className="text-sm font-black">
                        {result ? `${result.teamScore}-${result.opponentScore}` : "—"}
                      </span>
                    </div>
                  );
                })}
                {teamHistory.length === 0 ? <p className="empty-state">Sin partidos anteriores contra este rival.</p> : null}
              </div>
            </div>
          </section>
        </>
      )}
    </div>
  );
}
