"use client";

import { useMemo, useState } from "react";
import type { GamesData, PlatformGame } from "@/lib/platform-data";
import {
  formatPeruDateFromInstant,
  formatPeruTime,
  peruDateKeyFromInstant,
  peruTodayDate,
} from "@/lib/date-time";

function statusLabel(status: PlatformGame["status"]): string {
  const labels: Record<PlatformGame["status"], string> = {
    scheduled: "Programado",
    in_progress: "En vivo",
    finished: "Final",
    postponed: "Aplazado",
    cancelled: "Cancelado",
  };
  return labels[status];
}

function statusClass(status: PlatformGame["status"]): string {
  if (status === "finished") {
    return "text-emerald-400";
  }
  if (status === "in_progress") {
    return "text-orange-400";
  }
  if (status === "scheduled") {
    return "text-blue-300";
  }
  return "text-gray-400";
}

export function GamesDashboard({ data }: { data: GamesData }) {
  const [season, setSeason] = useState(data.seasons[0] ?? "");
  const [team, setTeam] = useState("all");
  const [status, setStatus] = useState("all");
  const [date, setDate] = useState(peruTodayDate);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [page, setPage] = useState(1);

  const filtered = useMemo(() => {
    return data.games.filter((game) => {
      if (season && game.season !== season) {
        return false;
      }
      if (
        team !== "all" &&
        game.home_team_id !== team &&
        game.away_team_id !== team
      ) {
        return false;
      }
      if (status !== "all" && game.status !== status) {
        return false;
      }
      if (
        date &&
        peruDateKeyFromInstant(game.start_time_utc) !== date
      ) {
        return false;
      }
      return true;
    });
  }, [data.games, season, team, status, date]);

  const pageSize = 20;
  const pageCount = Math.max(1, Math.ceil(filtered.length / pageSize));
  const safePage = Math.min(page, pageCount);
  const pageRows = filtered.slice(
    (safePage - 1) * pageSize,
    safePage * pageSize,
  );
  const selected =
    filtered.find((game) => game.id === selectedId) ??
    filtered[0] ??
    null;
  const selectedStats = selected
    ? (() => {
        // Solo jugadores de este partido, con team_id local/visitante y sin
        // duplicados por jugador. El equipo es el del partido (team_id del
        // stat), nunca el equipo actual del jugador.
        const seen = new Set<string>();
        return data.playerStats.filter((row) => {
          if (row.game_id !== selected.id) return false;
          if (row.team_id !== selected.away_team_id && row.team_id !== selected.home_team_id) {
            return false;
          }
          if (seen.has(row.player_id)) return false;
          seen.add(row.player_id);
          return true;
        });
      })()
    : [];

  return (
    <div className="space-y-6 p-6 md:p-10">
      <section className="rounded-2xl border border-orange-500/20 bg-gradient-to-r from-orange-500/10 to-transparent p-6 md:p-8">
        <p className="text-sm font-semibold text-orange-400">
          BET / NBA / PARTIDOS
        </p>
        <h2 className="mt-3 text-3xl font-black">Calendario NBA</h2>
        <p className="mt-3 max-w-3xl text-sm leading-6 text-gray-400">
          Consulta partidos programados, en curso y finalizados desde los datos
          reales almacenados en Supabase. Los horarios se muestran en Perú.
        </p>
      </section>

      <section className="grid gap-3 rounded-2xl border border-white/10 bg-[#101521] p-5 md:grid-cols-2 xl:grid-cols-4">
        <label className="text-xs text-gray-400">
          Temporada
          <select
            value={season}
            onChange={(event) => {
              setSeason(event.target.value);
              setPage(1);
            }}
            className="mt-2 w-full rounded-xl border border-white/10 bg-[#0b0f18] px-3 py-3 text-sm text-white outline-none focus:border-orange-500"
          >
            {data.seasons.map((option) => (
              <option key={option} value={option}>
                {option}
              </option>
            ))}
          </select>
        </label>
        <label className="text-xs text-gray-400">
          Equipo
          <select
            value={team}
            onChange={(event) => {
              setTeam(event.target.value);
              setPage(1);
            }}
            className="mt-2 w-full rounded-xl border border-white/10 bg-[#0b0f18] px-3 py-3 text-sm text-white outline-none focus:border-orange-500"
          >
            <option value="all">Todos</option>
            {data.teams.map((option) => (
              <option key={option.id} value={option.id}>
                {option.name}
              </option>
            ))}
          </select>
        </label>
        <label className="text-xs text-gray-400">
          Estado
          <select
            value={status}
            onChange={(event) => {
              setStatus(event.target.value);
              setPage(1);
            }}
            className="mt-2 w-full rounded-xl border border-white/10 bg-[#0b0f18] px-3 py-3 text-sm text-white outline-none focus:border-orange-500"
          >
            <option value="all">Todos</option>
            <option value="scheduled">Programados</option>
            <option value="in_progress">En vivo</option>
            <option value="finished">Finalizados</option>
            <option value="postponed">Aplazados</option>
            <option value="cancelled">Cancelados</option>
          </select>
        </label>
        <label className="text-xs text-gray-400">
          Fecha
          <input
            type="date"
            value={date}
            onChange={(event) => {
              setDate(event.target.value);
              setPage(1);
            }}
            className="mt-2 w-full rounded-xl border border-white/10 bg-[#0b0f18] px-3 py-3 text-sm text-white outline-none focus:border-orange-500"
          />
        </label>
      </section>

      <section className="grid gap-6 xl:grid-cols-[minmax(0,1fr)_minmax(360px,.8fr)]">
        <div className="space-y-3">
          {pageRows.map((game) => (
            <button
              key={game.id}
              type="button"
              onClick={() => setSelectedId(game.id)}
              className={`w-full rounded-2xl border p-5 text-left transition ${
                selected?.id === game.id
                  ? "border-orange-500/60 bg-orange-500/10"
                  : "border-white/10 bg-[#101521] hover:border-orange-500/40"
              }`}
            >
              <div className="flex flex-wrap items-center justify-between gap-3">
                <p className="text-sm font-bold">
                  {game.awayTeam?.name ?? "Visitante no disponible"} @{" "}
                  {game.homeTeam?.name ?? "Local no disponible"}
                </p>
                <p className={`text-xs font-bold ${statusClass(game.status)}`}>
                  {statusLabel(game.status)}
                </p>
              </div>
              <div className="mt-3 flex items-end justify-between gap-3">
                <p className="text-xs text-gray-500">
                  {formatPeruDateFromInstant(game.start_time_utc)} ·{" "}
                  {formatPeruTime(game.start_time_utc)}
                </p>
                {game.status === "finished" ? (
                  <p className="text-xl font-black">
                    {game.away_score ?? "—"} - {game.home_score ?? "—"}
                  </p>
                ) : null}
              </div>
            </button>
          ))}
          {pageRows.length === 0 ? (
            <p className="rounded-2xl border border-white/10 bg-[#101521] p-8 text-center text-sm text-gray-400">
              No hay partidos con los filtros actuales.
            </p>
          ) : null}
          <div className="flex items-center justify-between rounded-xl border border-white/10 p-4 text-xs text-gray-400">
            <span>
              {filtered.length} partidos · página {safePage} de {pageCount}
            </span>
            <div className="flex gap-2">
              <button
                type="button"
                disabled={safePage <= 1}
                onClick={() => setPage((current) => Math.max(1, current - 1))}
                className="rounded-lg border border-white/10 px-3 py-2 disabled:opacity-40"
              >
                Anterior
              </button>
              <button
                type="button"
                disabled={safePage >= pageCount}
                onClick={() => setPage((current) => Math.min(pageCount, current + 1))}
                className="rounded-lg border border-white/10 px-3 py-2 disabled:opacity-40"
              >
                Siguiente
              </button>
            </div>
          </div>
        </div>

        {selected ? (
          <section className="rounded-2xl border border-orange-500/20 bg-[#101521] p-5">
            <p className="text-xs font-semibold uppercase tracking-widest text-orange-400">
              Detalle del partido
            </p>
            <h2 className="mt-2 text-xl font-black">
              {selected.awayTeam?.name ?? "Visitante"} @{" "}
              {selected.homeTeam?.name ?? "Local"}
            </h2>
            <p className="mt-2 text-sm text-gray-400">
              {formatPeruDateFromInstant(selected.start_time_utc)} ·{" "}
              {formatPeruTime(selected.start_time_utc)} ·{" "}
              {statusLabel(selected.status)}
            </p>
            {selected.status === "finished" ? (
              <p className="mt-4 text-3xl font-black">
                {selected.away_score ?? "—"} - {selected.home_score ?? "—"}
              </p>
            ) : null}

            <h3 className="mt-6 text-sm font-bold">Estadísticas individuales</h3>
            {selectedStats.length === 0 ? (
              <p className="mt-3 text-sm text-gray-500">
                No hay estadísticas individuales para este partido.
              </p>
            ) : (
              <div className="mt-3 overflow-x-auto">
                <table className="w-full min-w-[620px] text-left text-xs">
                  <thead className="text-gray-500">
                    <tr>
                      <th className="p-2">JUGADOR</th>
                      <th className="p-2">EQUIPO</th>
                      <th className="p-2">MIN</th>
                      <th className="p-2">PTS</th>
                      <th className="p-2">REB</th>
                      <th className="p-2">AST</th>
                      <th className="p-2">STL</th>
                      <th className="p-2">BLK</th>
                    </tr>
                  </thead>
                  <tbody>
                    {selectedStats.map((row) => (
                      <tr key={`${row.game_id}-${row.player_id}`} className="border-t border-white/10">
                        <td className="p-2 font-semibold">{row.playerName}</td>
                        <td className="p-2">
                          <span
                            className={
                              row.team_id === selected.home_team_id
                                ? "text-orange-300"
                                : "text-sky-300"
                            }
                          >
                            {row.teamAbbreviation}
                          </span>
                          <span className="ml-1 text-[10px] text-gray-500">
                            {row.team_id === selected.home_team_id ? "Local" : "Visita"}
                          </span>
                        </td>
                        <td className="p-2">{row.minutes?.toFixed(1) ?? "—"}</td>
                        <td className="p-2">{row.points ?? "—"}</td>
                        <td className="p-2">{row.rebounds ?? "—"}</td>
                        <td className="p-2">{row.assists ?? "—"}</td>
                        <td className="p-2">{row.steals ?? "—"}</td>
                        <td className="p-2">{row.blocks ?? "—"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        ) : null}
      </section>
    </div>
  );
}
