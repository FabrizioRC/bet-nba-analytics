"use client";

import { useMemo, useState } from "react";
import type { StatisticsData } from "@/lib/platform-data";

type MetricKey =
  | "points_per_game"
  | "rebounds_per_game"
  | "assists_per_game"
  | "steals_per_game"
  | "blocks_per_game"
  | "minutes_per_game";

const METRICS: Array<{ key: MetricKey; label: string }> = [
  { key: "points_per_game", label: "Puntos" },
  { key: "rebounds_per_game", label: "Rebotes" },
  { key: "assists_per_game", label: "Asistencias" },
  { key: "steals_per_game", label: "Robos" },
  { key: "blocks_per_game", label: "Bloqueos" },
  { key: "minutes_per_game", label: "Minutos" },
];

export function StatisticsDashboard({ data }: { data: StatisticsData }) {
  const [metric, setMetric] = useState<MetricKey>("points_per_game");
  const [season, setSeason] = useState(
    [...new Set(data.seasonStats.map((row) => row.season))]
      .sort()
      .reverse()[0] ?? "",
  );
  const [search, setSearch] = useState("");
  const [team, setTeam] = useState("all");

  const playersById = useMemo(
    () => new Map(data.players.map((player) => [player.id, player])),
    [data.players],
  );
  const teamsById = useMemo(
    () => new Map(data.teams.map((item) => [item.id, item])),
    [data.teams],
  );
  const rows = useMemo(
    () =>
      data.seasonStats
        .filter(
          (row) =>
            row.season === season &&
            row.season_type === "Regular Season",
        )
        .map((row) => {
          const player = playersById.get(row.player_id);
          const teamRow = row.team_id
            ? teamsById.get(row.team_id)
            : undefined;
          return {
            row,
            player,
            team: teamRow,
          };
        })
        .filter(
          (
            item,
          ): item is {
            row: StatisticsData["seasonStats"][number];
            player: StatisticsData["players"][number];
            team: StatisticsData["teams"][number] | undefined;
          } => item.player !== undefined,
        )
        .filter((item) => {
          if (
            search &&
            !item.player.full_name
              .toLowerCase()
              .includes(search.toLowerCase())
          ) {
            return false;
          }
          if (team !== "all" && item.player.team_id !== team) {
            return false;
          }
          return true;
        })
        .sort(
          (left, right) =>
            (right.row[metric] ?? -Infinity) -
            (left.row[metric] ?? -Infinity),
        ),
    [data.seasonStats, season, playersById, teamsById, search, team, metric],
  );

  const metricLabel =
    METRICS.find((option) => option.key === metric)?.label ?? metric;

  return (
    <div className="space-y-6 p-6 md:p-10">
      <section className="rounded-2xl border border-orange-500/20 bg-gradient-to-r from-orange-500/10 to-transparent p-6 md:p-8">
        <p className="text-sm font-semibold text-orange-400">
          BET / NBA / ESTADÍSTICAS
        </p>
        <h2 className="mt-3 text-3xl font-black">Líderes de temporada</h2>
        <p className="mt-3 max-w-3xl text-sm leading-6 text-gray-400">
          Ranking real construido desde `player_season_stats`, sin datos
          simulados ni estadísticas defensivas de equipos.
        </p>
      </section>

      <section className="grid gap-3 rounded-2xl border border-white/10 bg-[#101521] p-5 md:grid-cols-4">
        <label className="text-xs text-gray-400">
          Estadística
          <select
            value={metric}
            onChange={(event) => setMetric(event.target.value as MetricKey)}
            className="mt-2 w-full rounded-xl border border-white/10 bg-[#0b0f18] px-3 py-3 text-sm text-white outline-none focus:border-orange-500"
          >
            {METRICS.map((option) => (
              <option key={option.key} value={option.key}>
                {option.label}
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
            {[...new Set(data.seasonStats.map((row) => row.season))]
              .sort()
              .reverse()
              .map((option) => (
                <option key={option} value={option}>
                  {option}
                </option>
              ))}
          </select>
        </label>
        <label className="text-xs text-gray-400">
          Jugador
          <input
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            placeholder="Buscar..."
            className="mt-2 w-full rounded-xl border border-white/10 bg-[#0b0f18] px-3 py-3 text-sm text-white outline-none focus:border-orange-500"
          />
        </label>
        <label className="text-xs text-gray-400">
          Equipo
          <select
            value={team}
            onChange={(event) => setTeam(event.target.value)}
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
      </section>

      <section className="overflow-x-auto rounded-2xl border border-white/10 bg-[#101521]">
        <table className="w-full min-w-[760px] text-left text-sm">
          <thead className="bg-[#111622] text-xs text-gray-500">
            <tr>
              <th className="p-4">RANK</th>
              <th className="p-4">JUGADOR</th>
              <th className="p-4">EQUIPO</th>
              <th className="p-4">{metricLabel.toUpperCase()}</th>
              <th className="p-4">GP</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((item, index) => (
              <tr key={item.row.player_id} className="border-t border-white/10">
                <td className="p-4 text-gray-500">{index + 1}</td>
                <td className="p-4 font-bold">{item.player.full_name}</td>
                <td className="p-4 text-gray-300">
                  {item.team?.abbreviation ?? "—"}
                </td>
                <td className="p-4 text-lg font-black text-orange-400">
                  {item.row[metric]?.toFixed(1) ?? "—"}
                </td>
                <td className="p-4 text-gray-300">
                  {item.row.games_played ?? "—"}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {rows.length === 0 ? (
          <p className="p-8 text-center text-sm text-gray-400">
            No hay estadísticas con los filtros actuales.
          </p>
        ) : null}
      </section>
    </div>
  );
}
