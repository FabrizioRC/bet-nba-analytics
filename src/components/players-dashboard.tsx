"use client";

import { useMemo, useState } from "react";
import {
  standardDeviation,
  summarizeMarket,
  type MarketKey,
} from "@/lib/trend-metrics";
import type {
  PlatformPlayer,
  PlayersData,
  PlatformGameStat,
} from "@/lib/platform-data";
import type { InjurySnapshotRow } from "@/lib/platform-data";
import { PlayerHeadshot, TeamLogo } from "@/components/nba-media";
import {
  currentPlayersCatalog,
} from "@/lib/players-catalog";
import {
  formatPeruDateFromInstant,
  formatPeruDateOnly,
  formatPeruDateTime,
} from "@/lib/date-time";

function injuryLabel(status: string): string {
  const normalized = status.toLowerCase();
  if (normalized === "available") return "Disponible";
  if (normalized === "out") return "Fuera";
  if (normalized === "questionable") return "Duda";
  if (normalized === "probable") return "Probable";
  if (normalized.includes("day")) return "Día a día";
  return status;
}

function injuryClass(status: string): string {
  const normalized = status.toLowerCase();
  if (normalized === "available") return "text-emerald-400";
  if (normalized === "out") return "text-red-400";
  return "text-orange-400";
}

function median(values: number[]): number | null {
  if (values.length === 0) {
    return null;
  }
  const sorted = [...values].sort((left, right) => left - right);
  const middle = Math.floor(sorted.length / 2);
  return sorted.length % 2 === 0
    ? (sorted[middle - 1] + sorted[middle]) / 2
    : sorted[middle];
}

function recentValues(
  rows: PlatformGameStat[],
  field: "points" | "rebounds" | "assists" | "steals" | "blocks",
): number[] {
  return [...rows]
    .sort((left, right) =>
      (right.gameStartTimeUtc ?? right.gameDate ?? "").localeCompare(
        left.gameStartTimeUtc ?? left.gameDate ?? "",
      ),
    )
    .map((row) => row[field])
    .filter((value): value is number => value !== null);
}

function PlayerDetail({
  player,
  teamName,
  teamExternalId,
  teamAbbreviation,
  season,
  rows,
  seasonRow,
  injury,
  previousInjury,
}: {
  player: PlatformPlayer;
  teamName: string;
  teamExternalId: number | null;
  teamAbbreviation: string;
  season: string;
  rows: PlatformGameStat[];
  seasonRow:
    | PlayersData["seasonStats"][number]
    | undefined;
  injury: InjurySnapshotRow | undefined;
  previousInjury: InjurySnapshotRow | undefined;
}) {
  const fields = [
    ["PTS", "points"],
    ["REB", "rebounds"],
    ["AST", "assists"],
    ["STL", "steals"],
    ["BLK", "blocks"],
  ] as const;
  const valuesByField = Object.fromEntries(
    fields.map(([label, field]) => [
      label,
      recentValues(rows, field),
    ]),
  ) as Record<(typeof fields)[number][0], number[]>;

  return (
    <section className="surface-card p-5">
      <p className="text-xs font-semibold uppercase tracking-widest text-orange-400">
        Perfil individual
      </p>
      <div className="mt-3 flex items-center gap-4">
        <PlayerHeadshot playerId={player.external_id} name={player.full_name} size={96} />
        <div className="min-w-0">
          <h2 className="truncate text-2xl font-black">{player.full_name}</h2>
          <p className="mt-2 text-sm text-slate-400">
            {teamName} · {player.position ?? "Posición no disponible"} ·{" "}
            {player.is_active ? "Activo" : "Histórico"}
          </p>
          {teamExternalId ? (
            <div className="mt-3 inline-flex items-center gap-2 rounded-full border border-white/10 bg-white/[0.03] px-3 py-1.5">
              <TeamLogo teamId={teamExternalId} abbreviation={teamAbbreviation} size={24} />
              <span className="text-xs font-bold">{teamAbbreviation}</span>
            </div>
          ) : null}
        </div>
      </div>
      <p className="mt-1 text-xs text-gray-500">
        Número de camiseta no disponible en la tabla actual.
      </p>

      <div className="mt-4 rounded-xl border border-white/10 bg-[#0b0f18] p-4">
        <div className="flex items-center justify-between gap-3">
          <div>
            <p className="text-xs text-gray-500">Estado de disponibilidad</p>
            <p className={`mt-1 text-sm font-black ${injury ? injuryClass(injury.status) : "text-slate-400"}`}>
              {injury ? injuryLabel(injury.status) : "Sin reporte"}
            </p>
          </div>
          {injury?.snapshot_at ? (
            <span className="text-[10px] text-slate-500">
              {formatPeruDateTime(injury.snapshot_at)}
            </span>
          ) : null}
        </div>
        {injury?.reason ? (
          <p className="mt-2 text-xs leading-5 text-slate-400">{injury.reason}</p>
        ) : null}
        {previousInjury &&
        injury?.status.toLowerCase() === "available" &&
        previousInjury.status.toLowerCase() !== "available" ? (
          <p className="mt-3 rounded-lg bg-emerald-500/10 px-3 py-2 text-xs font-bold text-emerald-300">
            Retorno detectado desde el reporte anterior ({injuryLabel(previousInjury.status)} → Disponible).
          </p>
        ) : null}
        <p className="mt-3 text-[10px] uppercase tracking-wider text-slate-600">
          Fuente: {injury?.source ?? "Sin reporte"}
        </p>
      </div>

      <div className="mt-5 grid gap-3 sm:grid-cols-2">
        {        fields.map(([label]) => {
          const values = valuesByField[label];
          const summary = summarizeMarket(values);
          const seasonValue =
            seasonRow &&
            ({
              PTS: seasonRow.points_per_game,
              REB: seasonRow.rebounds_per_game,
              AST: seasonRow.assists_per_game,
              STL: seasonRow.steals_per_game,
              BLK: seasonRow.blocks_per_game,
            } as Record<MarketKey, number | null>)[label];
          return (
            <div key={label} className="rounded-xl border border-white/10 bg-[#0b0f18] p-4">
              <p className="text-xs text-gray-500">{label}</p>
              <p className="mt-2 text-lg font-black">
                {summary.average5?.toFixed(1) ?? "—"} · últimos 5
              </p>
              <p className="mt-1 text-xs text-gray-500">
                Temporada: {seasonValue?.toFixed(1) ?? "—"} · Mediana:{" "}
                {median(values)?.toFixed(1) ?? "—"} · Desv.:{" "}
                {standardDeviation(values)?.toFixed(1) ?? "—"}
              </p>
            </div>
          );
        })}
      </div>

      <h3 className="mt-6 text-sm font-bold">Historial reciente</h3>
      {rows.length === 0 ? (
        <p className="mt-3 text-sm text-gray-500">
          No hay estadísticas individuales disponibles.
        </p>
      ) : (
        <div className="mt-3 overflow-x-auto">
          <table className="w-full min-w-[650px] text-left text-xs">
            <thead className="text-gray-500">
              <tr>
                <th className="p-2">FECHA</th>
                <th className="p-2">MIN</th>
                <th className="p-2">PTS</th>
                <th className="p-2">REB</th>
                <th className="p-2">AST</th>
                <th className="p-2">STL</th>
                <th className="p-2">BLK</th>
              </tr>
            </thead>
            <tbody>
              {[...rows]
                .sort((left, right) =>
                  (right.gameStartTimeUtc ?? right.gameDate ?? "").localeCompare(
                    left.gameStartTimeUtc ?? left.gameDate ?? "",
                  ),
                )
                .slice(0, 15)
                .map((row) => (
                  <tr key={row.game_id} className="border-t border-white/10">
                    <td className="p-2">
                      {row.gameStartTimeUtc
                        ? formatPeruDateFromInstant(row.gameStartTimeUtc)
                        : formatPeruDateOnly(row.gameDate ?? null)}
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
      <p className="mt-4 text-xs text-gray-500">
        Temporada seleccionada: {season}. Los datos se obtienen únicamente
        desde Supabase.
      </p>
    </section>
  );
}

export function PlayersDashboard({ data }: { data: PlayersData }) {
  const [search, setSearch] = useState("");
  const [team, setTeam] = useState("all");
  const [position, setPosition] = useState("all");
  const [season, setSeason] = useState(data.seasons[0] ?? "");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [page, setPage] = useState(1);

  const teamsById = useMemo(
    () => new Map(data.teams.map((item) => [item.id, item])),
    [data.teams],
  );
  // Catálogo principal: exclusivamente jugadores actuales y activos.
  // Criterio principal: players.is_active. Se priorizan los activos con
  // equipo asignado al ordenar.
  const activePlayers = useMemo(
    () => currentPlayersCatalog(data.players),
    [data.players],
  );
  const positions = useMemo(
    () =>
      [...new Set(activePlayers.map((player) => player.position))]
        .filter((value): value is string => value !== null)
        .sort(),
    [activePlayers],
  );

  const filtered = useMemo(
    () =>
      activePlayers.filter((player) => {
        if (
          search &&
          !player.full_name.toLowerCase().includes(search.toLowerCase())
        ) {
          return false;
        }
        if (team !== "all" && player.team_id !== team) {
          return false;
        }
        if (
          position !== "all" &&
          (position === "Sin posición"
            ? player.position !== null
            : player.position !== position)
        ) {
          return false;
        }
        return true;
      }),
    [activePlayers, search, team, position],
  );

  const pageSize = 25;
  const pageCount = Math.max(1, Math.ceil(filtered.length / pageSize));
  const safePage = Math.min(page, pageCount);
  const pageRows = filtered.slice(
    (safePage - 1) * pageSize,
    safePage * pageSize,
  );
  const selected =
    filtered.find((player) => player.id === selectedId) ??
    filtered[0] ??
    null;
  const selectedRows = selected
    ? data.gameStats.filter(
        (row) =>
          row.player_id === selected.id &&
          row.season === season,
      )
    : [];
  const selectedSeasonRow = selected
    ? data.seasonStats.find(
        (row) =>
          row.player_id === selected.id &&
          row.season === season &&
          row.season_type === "Regular Season",
      )
    : undefined;
  const injuryRows = useMemo(
    () =>
      [...data.injurySnapshots]
        .sort((left, right) =>
          right.snapshot_at.localeCompare(left.snapshot_at),
        ),
    [data.injurySnapshots],
  );
  const selectedInjuryRows = selected
    ? injuryRows.filter((row) => row.player_id === selected.id)
    : [];

  return (
    <div className="space-y-6 p-6 md:p-10">
      <section className="page-hero">
        <div>
          <p className="section-eyebrow">BET / NBA / JUGADORES</p>
          <h2 className="mt-3 text-3xl font-black md:text-4xl">Buscador de jugadores</h2>
          <p className="mt-3 max-w-3xl text-sm leading-6 text-slate-400">
            Busca perfiles, estados, equipos y estadísticas reales de temporada
            y partidos recientes.
          </p>
        </div>
        <div className="hero-basketball" aria-hidden="true" />
      </section>

      <section className="grid gap-3 rounded-2xl border border-white/10 bg-[#101521] p-5 md:grid-cols-2 xl:grid-cols-4">
        <label className="text-xs text-gray-400">
          Nombre
          <input
            value={search}
            onChange={(event) => {
              setSearch(event.target.value);
              setPage(1);
            }}
            placeholder="Buscar..."
            className="mt-2 w-full rounded-xl border border-white/10 bg-[#0b0f18] px-3 py-3 text-sm text-white outline-none focus:border-orange-500"
          />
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
          Posición
          <select
            value={position}
            onChange={(event) => {
              setPosition(event.target.value);
              setPage(1);
            }}
            className="mt-2 w-full rounded-xl border border-white/10 bg-[#0b0f18] px-3 py-3 text-sm text-white outline-none focus:border-orange-500"
          >
            <option value="all">Todas</option>
            <option value="Sin posición">Sin posición</option>
            {positions.map((option) => (
              <option key={option} value={option}>
                {option}
              </option>
            ))}
          </select>
        </label>
        <label className="text-xs text-gray-400">
          Temporada
          <select
            value={season}
            onChange={(event) => setSeason(event.target.value)}
            className="mt-2 w-full rounded-xl border border-white/10 bg-[#0b0f18] px-3 py-3 text-sm text-white outline-none focus:border-orange-500"
          >
            {data.seasons.map((option) => (
              <option key={option} value={option}>
                {option}
              </option>
            ))}
          </select>
        </label>
      </section>

      <section className="grid gap-6 xl:grid-cols-[minmax(0,1fr)_minmax(380px,.9fr)]">
        <div className="overflow-x-auto rounded-2xl border border-white/10 bg-[#101521]">
          <table className="w-full min-w-[760px] text-left text-sm">
            <thead className="bg-[#111622] text-xs text-gray-500">
              <tr>
                <th className="p-4">JUGADOR</th>
                <th className="p-4">EQUIPO</th>
                <th className="p-4">POSICIÓN</th>
                <th className="p-4">ESTADO</th>
                <th className="p-4">PTS TEMP.</th>
              </tr>
            </thead>
            <tbody>
              {pageRows.map((player) => {
                const team = player.team_id
                  ? teamsById.get(player.team_id)
                  : undefined;
                const teamName = team?.abbreviation ?? "—";
                const seasonRow = data.seasonStats.find(
                  (row) =>
                    row.player_id === player.id &&
                    row.season === season &&
                    row.season_type === "Regular Season",
                );
                const injury = injuryRows.find(
                  (row) => row.player_id === player.id,
                );
                return (
                  <tr
                    key={player.id}
                    className="border-t border-white/10 hover:bg-white/[0.02]"
                  >
                    <td className="p-3">
                      <button
                        type="button"
                        onClick={() => setSelectedId(player.id)}
                        className="flex items-center gap-3 text-left font-bold hover:text-orange-400"
                      >
                        <PlayerHeadshot playerId={player.external_id} name={player.full_name} size={44} />
                        <span>{player.full_name}</span>
                      </button>
                    </td>
                    <td className="p-4 text-gray-300">
                      {team ? (
                        <span className="inline-flex items-center gap-2">
                          <TeamLogo teamId={team.external_id} abbreviation={team.abbreviation} size={28} />
                          {teamName}
                        </span>
                      ) : teamName}
                    </td>
                    <td className="p-4 text-gray-300">
                      {player.position ?? "—"}
                    </td>
                    <td className={`p-4 ${injury ? injuryClass(injury.status) : "text-slate-500"}`}>
                      {injury ? injuryLabel(injury.status) : "Sin reporte"}
                    </td>
                    <td className="p-4 font-bold text-orange-400">
                      {seasonRow?.points_per_game?.toFixed(1) ?? "—"}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          {pageRows.length === 0 ? (
            <p className="p-8 text-center text-sm text-gray-400">
              No hay jugadores con los filtros actuales.
            </p>
          ) : null}
          <div className="flex items-center justify-between border-t border-white/10 p-4 text-xs text-gray-400">
            <span>
              {filtered.length} jugadores · página {safePage} de {pageCount}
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
          <PlayerDetail
            player={selected}
            teamName={
              selected.team_id
                ? teamsById.get(selected.team_id)?.name ?? "Equipo no disponible"
                : "Equipo no disponible"
            }
            teamExternalId={
              selected.team_id
                ? teamsById.get(selected.team_id)?.external_id ?? null
                : null
            }
            teamAbbreviation={
              selected.team_id
                ? teamsById.get(selected.team_id)?.abbreviation ?? "—"
                : "—"
            }
            season={season}
            rows={selectedRows}
            seasonRow={selectedSeasonRow}
            injury={selectedInjuryRows[0]}
            previousInjury={selectedInjuryRows[1]}
          />
        ) : null}
      </section>
    </div>
  );
}
