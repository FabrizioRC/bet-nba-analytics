"use client";

import { useMemo, useState } from "react";
import type { TeamsData } from "@/lib/platform-data";
import { PlayerHeadshot, TeamLogo } from "@/components/nba-media";
import { formatPeruGameDate } from "@/lib/date-time";

function injuryLabel(status: string): string {
  const normalized = status.toLowerCase();
  if (normalized === "available") return "Disponible";
  if (normalized === "out") return "Fuera";
  if (normalized === "questionable") return "Duda";
  if (normalized === "probable") return "Probable";
  if (normalized.includes("day")) return "Día a día";
  return status;
}

export function TeamsDashboard({ data }: { data: TeamsData }) {
  const [search, setSearch] = useState("");
  const [conference, setConference] = useState("all");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const latestInjuryByPlayer = useMemo(() => {
    const map = new Map<string, (typeof data.injurySnapshots)[number]>();
    for (const row of data.injurySnapshots) {
      if (!map.has(row.player_id)) map.set(row.player_id, row);
    }
    return map;
  }, [data]);

  const filtered = useMemo(
    () =>
      data.teams.filter((team) => {
        if (
          search &&
          !`${team.name} ${team.city} ${team.abbreviation}`
            .toLowerCase()
            .includes(search.toLowerCase())
        ) {
          return false;
        }
        if (conference !== "all" && team.conference !== conference) {
          return false;
        }
        return true;
      }),
    [data.teams, search, conference],
  );

  const selected =
    filtered.find((team) => team.id === selectedId) ??
    filtered[0] ??
    null;
  const roster = selected
    ? data.players.filter(
        (player) => player.team_id === selected.id && player.is_active,
      )
    : [];
  const teamGames = selected
    ? data.games.filter(
        (game) =>
          game.home_team_id === selected.id ||
          game.away_team_id === selected.id,
      )
    : [];
  const finished = teamGames
    .filter((game) => game.status === "finished")
    .sort((left, right) =>
      (right.start_time_utc ?? right.game_date).localeCompare(
        left.start_time_utc ?? left.game_date,
      ),
    );
  const upcoming = teamGames
    .filter((game) => game.status === "scheduled")
    .sort((left, right) =>
      (left.start_time_utc ?? left.game_date).localeCompare(
        right.start_time_utc ?? right.game_date,
      ),
    );
  const wins = finished.filter((game) => {
    if (game.home_team_id === selected?.id) {
      return (game.home_score ?? 0) > (game.away_score ?? 0);
    }
    return (game.away_score ?? 0) > (game.home_score ?? 0);
  }).length;
  const losses = finished.length - wins;

  const teamStatRows = selected
    ? data.playerStats.filter((row) => row.team_id === selected.id)
    : [];
  const pointsAverage =
    teamStatRows.length > 0
      ? teamStatRows.reduce(
          (sum, row) => sum + (row.points ?? 0),
          0,
        ) / teamStatRows.length
      : null;
  const assistsAverage =
    teamStatRows.length > 0
      ? teamStatRows.reduce(
          (sum, row) => sum + (row.assists ?? 0),
          0,
        ) / teamStatRows.length
      : null;

  return (
    <div className="space-y-6 p-6 md:p-10">
      <section className="page-hero">
        <div>
          <p className="section-eyebrow">BET / NBA / EQUIPOS</p>
          <h2 className="mt-3 text-3xl font-black md:text-4xl">Equipos NBA</h2>
          <p className="mt-3 max-w-3xl text-sm leading-6 text-slate-400">
            Perfiles reales de las 30 franquicias, plantilla activa, resultados
            recientes y próximos partidos.
          </p>
        </div>
        <div className="hero-basketball" aria-hidden="true" />
      </section>

      <section className="flex flex-col gap-3 rounded-2xl border border-white/10 bg-[#101521] p-5 md:flex-row">
        <input
          value={search}
          onChange={(event) => setSearch(event.target.value)}
          placeholder="Buscar equipo, ciudad o abreviatura..."
          className="flex-1 rounded-xl border border-white/10 bg-[#0b0f18] px-3 py-3 text-sm outline-none focus:border-orange-500"
        />
        <select
          value={conference}
          onChange={(event) => setConference(event.target.value)}
          className="rounded-xl border border-white/10 bg-[#0b0f18] px-3 py-3 text-sm outline-none focus:border-orange-500"
        >
          <option value="all">Todas las conferencias</option>
          <option value="Eastern">Este</option>
          <option value="Western">Oeste</option>
        </select>
      </section>

      <section className="grid gap-6 xl:grid-cols-[minmax(0,1fr)_minmax(380px,.9fr)]">
        <div className="grid gap-4 sm:grid-cols-2">
          {filtered.map((team) => (
            <button
              key={team.id}
              type="button"
              onClick={() => setSelectedId(team.id)}
              className={`team-card rounded-2xl border p-5 text-left ${
                selected?.id === team.id
                  ? "is-selected"
                  : ""
              }`}
            >
              <div className="flex items-center gap-4">
                <TeamLogo teamId={team.external_id} abbreviation={team.abbreviation} size={64} />
                <div className="min-w-0">
                  <p className="text-xs font-bold text-orange-400">{team.abbreviation}</p>
                  <h3 className="mt-1 truncate text-xl font-black">{team.name}</h3>
                  <p className="mt-1 text-sm text-slate-400">
                    {team.city} · {team.conference}
                  </p>
                </div>
              </div>
            </button>
          ))}
          {filtered.length === 0 ? (
            <p className="rounded-2xl border border-white/10 bg-[#101521] p-8 text-center text-sm text-gray-400 sm:col-span-2">
              No se encontraron equipos.
            </p>
          ) : null}
        </div>

        {selected ? (
          <section className="surface-card sticky top-6 p-5">
            <p className="text-xs font-semibold uppercase tracking-widest text-orange-400">
              Perfil del equipo
            </p>
            <div className="mt-3 flex items-center gap-4">
              <TeamLogo teamId={selected.external_id} abbreviation={selected.abbreviation} size={82} />
              <div>
                <h2 className="text-2xl font-black">{selected.name}</h2>
                <p className="mt-1 text-sm text-slate-400">
                  {selected.city} · {selected.conference} · {selected.division}
                </p>
              </div>
            </div>

            <div className="mt-5 grid gap-3 sm:grid-cols-3">
              <div className="rounded-xl bg-[#0b0f18] p-4">
                <p className="text-xs text-gray-500">Registro observado</p>
                <p className="mt-2 text-xl font-black">
                  {wins}-{losses}
                </p>
              </div>
              <div className="rounded-xl bg-[#0b0f18] p-4">
                <p className="text-xs text-gray-500">PTS por fila</p>
                <p className="mt-2 text-xl font-black">
                  {pointsAverage?.toFixed(1) ?? "—"}
                </p>
              </div>
              <div className="rounded-xl bg-[#0b0f18] p-4">
                <p className="text-xs text-gray-500">AST por fila</p>
                <p className="mt-2 text-xl font-black">
                  {assistsAverage?.toFixed(1) ?? "—"}
                </p>
              </div>
            </div>

            <h3 className="mt-6 text-sm font-bold">Plantilla activa</h3>
            {roster.length > 0 ? (
              <div className="mt-3 grid grid-cols-2 gap-2">
                {roster.slice(0, 8).map((player) => {
                  const injury = latestInjuryByPlayer.get(player.id);
                  return (
                    <div key={player.id} className="roster-chip">
                      <PlayerHeadshot playerId={player.external_id} name={player.full_name} size={38} />
                      <span className="min-w-0">
                        <span className="block truncate text-xs font-bold">{player.full_name}</span>
                        <span className={`text-[10px] ${injury?.status.toLowerCase() === "available" ? "text-emerald-400" : injury ? "text-orange-400" : "text-slate-500"}`}>
                          {injury ? injuryLabel(injury.status) : "Sin reporte"}
                        </span>
                      </span>
                    </div>
                  );
                })}
              </div>
            ) : (
              <p className="mt-2 text-sm text-slate-500">No hay jugadores activos relacionados.</p>
            )}

            <h3 className="mt-6 text-sm font-bold">Próximo partido</h3>
            {upcoming[0] ? (
              <p className="mt-2 text-sm text-gray-400">
                {upcoming[0].awayTeam?.abbreviation ?? "—"} @{" "}
                {upcoming[0].homeTeam?.abbreviation ?? "—"} ·{" "}
                {formatPeruGameDate(upcoming[0].start_time_utc, upcoming[0].game_date)}
              </p>
            ) : (
              <p className="mt-2 text-sm text-gray-500">
                No hay partido programado.
              </p>
            )}

            <h3 className="mt-6 text-sm font-bold">Resultado reciente</h3>
            {finished[0] ? (
              <p className="mt-2 text-sm text-gray-400">
                {finished[0].awayTeam?.abbreviation ?? "—"}{" "}
                {finished[0].away_score ?? "—"} - {finished[0].home_score ?? "—"}{" "}
                {finished[0].homeTeam?.abbreviation ?? "—"} ·{" "}
                {formatPeruGameDate(finished[0].start_time_utc, finished[0].game_date)}
              </p>
            ) : (
              <p className="mt-2 text-sm text-gray-500">
                No hay resultados disponibles.
              </p>
            )}
            <p className="mt-5 text-xs text-gray-500">
              Estadísticas defensivas y clasificación no están disponibles en
              las tablas actuales.
            </p>
          </section>
        ) : null}
      </section>
    </div>
  );
}
