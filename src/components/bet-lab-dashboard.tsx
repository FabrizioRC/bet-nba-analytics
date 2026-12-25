"use client";

import { useMemo, useState } from "react";
import {
  MARKET_OPTIONS,
  calculateHitRate,
  formatMetric,
  type MarketKey,
} from "@/lib/trend-metrics";
import type { TrendData, TrendPlayer } from "@/lib/trends";

type RecentCount = 5 | 10 | 15;

function marketLabel(market: MarketKey): string {
  return (
    MARKET_OPTIONS.find((option) => option.key === market)?.label ?? market
  );
}

function recentAverage(player: TrendPlayer, market: MarketKey, count: RecentCount) {
  const values = player.seasonSeries[market].slice(0, count);
  if (values.length < count) {
    return null;
  }
  return values.reduce((sum, value) => sum + value, 0) / values.length;
}

export function BetLabDashboard({ data }: { data: TrendData }) {
  const [playerId, setPlayerId] = useState(data.players[0]?.id ?? "");
  const [market, setMarket] = useState<MarketKey>("PTS");
  const [lineText, setLineText] = useState("");
  const [oddsText, setOddsText] = useState("");
  const [recentCount, setRecentCount] = useState<RecentCount>(5);

  const player =
    data.players.find((item) => item.id === playerId) ?? null;
  const line = lineText.trim() === "" ? null : Number(lineText);
  const odds = oddsText.trim() === "" ? null : Number(oddsText);
  const lineValid = line !== null && Number.isFinite(line);
  const oddsValid = odds !== null && Number.isFinite(odds) && odds > 1;
  const hitRate = useMemo(
    () =>
      player && lineValid && line !== null
        ? calculateHitRate(
            player.seasonSeries[market].slice(0, recentCount),
            line,
          )
        : null,
    [player, lineValid, line, market, recentCount],
  );
  const balanceProbability = oddsValid && odds !== null ? 1 / odds : null;
  const recentAverageValue =
    player ? recentAverage(player, market, recentCount) : null;
  const seasonAverageValue =
    player?.seasonAverage[market] ?? null;
  const recentValues =
    player?.seasonSeries[market].slice(0, recentCount) ?? [];
  const median =
    recentValues.length > 0
      ? [...recentValues].sort((left, right) => left - right)[
          Math.floor(recentValues.length / 2)
        ]
      : null;
  const hitRateRows = ([5, 10, 15] as const).map((count) => ({
    label: `Últimos ${count}`,
    value:
      player && lineValid && line !== null
        ? calculateHitRate(player.seasonSeries[market].slice(0, count), line)
        : null,
  }));
  const seasonHitRate =
    player && lineValid && line !== null
      ? calculateHitRate(player.seasonSeries[market], line)
      : null;
  const minutesEstimate =
    player?.minutesAverage5 ??
    player?.minutesAverage10 ??
    player?.minutesSeasonAverage ??
    null;
  const minutesConfidence =
    player?.minutesStandardDeviation === null || player?.minutesStandardDeviation === undefined
      ? "Datos insuficientes"
      : player.minutesStandardDeviation <= 3
        ? "Alta"
        : player.minutesStandardDeviation <= 6
          ? "Media"
          : "Baja";

  return (
    <div className="space-y-6 p-6 md:p-10">
      <section className="rounded-2xl border border-orange-500/20 bg-gradient-to-r from-orange-500/10 to-transparent p-6 md:p-8">
        <p className="text-sm font-semibold text-orange-400">
          BET / NBA / BET LAB
        </p>
        <h2 className="mt-3 text-3xl font-black">Laboratorio de líneas</h2>
        <p className="mt-3 max-w-3xl text-sm leading-6 text-gray-400">
          Evalúa una línea manual usando únicamente hit rate histórico. La
          herramienta no presenta probabilidades futuras ni recomendaciones
          automáticas como certezas.
        </p>
      </section>

      <section className="grid gap-3 rounded-2xl border border-white/10 bg-[#101521] p-5 md:grid-cols-2 xl:grid-cols-5">
        <label className="text-xs text-gray-400">
          Jugador
          <select
            value={playerId}
            onChange={(event) => setPlayerId(event.target.value)}
            className="mt-2 w-full rounded-xl border border-white/10 bg-[#0b0f18] px-3 py-3 text-sm text-white outline-none focus:border-orange-500"
          >
            {data.players.map((option) => (
              <option key={option.id} value={option.id}>
                {option.name}
              </option>
            ))}
          </select>
        </label>
        <label className="text-xs text-gray-400">
          Mercado
          <select
            value={market}
            onChange={(event) => setMarket(event.target.value as MarketKey)}
            className="mt-2 w-full rounded-xl border border-white/10 bg-[#0b0f18] px-3 py-3 text-sm text-white outline-none focus:border-orange-500"
          >
            {MARKET_OPTIONS.map((option) => (
              <option key={option.key} value={option.key}>
                {option.label}
              </option>
            ))}
          </select>
        </label>
        <label className="text-xs text-gray-400">
          Línea
          <input
            type="number"
            step="0.5"
            value={lineText}
            onChange={(event) => setLineText(event.target.value)}
            placeholder="Ej. 20.5"
            className="mt-2 w-full rounded-xl border border-white/10 bg-[#0b0f18] px-3 py-3 text-sm text-white outline-none focus:border-orange-500"
          />
        </label>
        <label className="text-xs text-gray-400">
          Cuota decimal
          <input
            type="number"
            step="0.01"
            value={oddsText}
            onChange={(event) => setOddsText(event.target.value)}
            placeholder="Ej. 1.90"
            className="mt-2 w-full rounded-xl border border-white/10 bg-[#0b0f18] px-3 py-3 text-sm text-white outline-none focus:border-orange-500"
          />
        </label>
        <label className="text-xs text-gray-400">
          Ventana
          <select
            value={recentCount}
            onChange={(event) =>
              setRecentCount(Number(event.target.value) as RecentCount)
            }
            className="mt-2 w-full rounded-xl border border-white/10 bg-[#0b0f18] px-3 py-3 text-sm text-white outline-none focus:border-orange-500"
          >
            <option value={5}>Últimos 5</option>
            <option value={10}>Últimos 10</option>
            <option value={15}>Últimos 15</option>
          </select>
        </label>
      </section>

      {!player ? (
        <p className="rounded-2xl border border-white/10 bg-[#101521] p-8 text-center text-sm text-gray-400">
          No hay jugadores disponibles.
        </p>
      ) : (
        <section className="grid gap-6 lg:grid-cols-2">
          <div className="rounded-2xl border border-orange-500/20 bg-[#101521] p-6">
            <p className="text-xs font-semibold uppercase tracking-widest text-orange-400">
              Resultado estadístico
            </p>
            <h2 className="mt-2 text-2xl font-black">{player.name}</h2>
            <p className="mt-1 text-sm text-gray-400">
              {marketLabel(market)} · línea{" "}
              {lineValid ? line?.toFixed(1) : "no ingresada"}
            </p>

            <div className="mt-5 grid gap-3 sm:grid-cols-2">
              {[
                ["Promedio reciente", recentAverageValue],
                ["Promedio temporada", seasonAverageValue],
                ["Mediana reciente", median],
                ["Consistencia", player.metrics[market].consistency],
              ].map(([label, value]) => (
                <div key={String(label)} className="rounded-xl bg-[#0b0f18] p-4">
                  <p className="text-xs text-gray-500">{label}</p>
                  <p className="mt-2 text-xl font-black">
                    {formatMetric(value as number | null)}
                    {label === "Consistencia" && value !== null ? "%" : ""}
                  </p>
                </div>
              ))}
            </div>

            <div className="mt-5 rounded-xl border border-white/10 bg-[#0b0f18] p-4">
              <p className="text-xs text-gray-500">Hit rate histórico</p>
              <p className="mt-2 text-3xl font-black text-orange-400">
                {hitRate ? `${hitRate.overPercent.toFixed(1)}%` : "—"}
              </p>
              <p className="mt-2 text-xs text-gray-500">
                {hitRate
                  ? `${hitRate.over} superó · ${hitRate.under} por debajo · ${hitRate.equal} igualó · ${hitRate.total} partidos válidos`
                  : "Ingresa una línea válida."}
              </p>
            </div>
            <div className="mt-5 overflow-x-auto rounded-xl border border-white/10">
              <table className="w-full min-w-[560px] text-left text-xs">
                <thead className="text-gray-500"><tr><th className="p-3">MUESTRA</th><th className="p-3">SUPERÓ</th><th className="p-3">DEBAJO</th><th className="p-3">IGUALÓ</th><th className="p-3">HIT RATE</th></tr></thead>
                <tbody>{[...hitRateRows, { label: "Temporada", value: seasonHitRate }].map((row) => <tr key={row.label} className="border-t border-white/10"><td className="p-3">{row.label}</td><td className="p-3">{row.value?.over ?? "—"}</td><td className="p-3">{row.value?.under ?? "—"}</td><td className="p-3">{row.value?.equal ?? "—"}</td><td className="p-3 text-orange-400">{row.value ? `${row.value.overPercent.toFixed(1)}% · n=${row.value.total}` : "—"}</td></tr>)}</tbody>
              </table>
            </div>
          </div>

          <div className="rounded-2xl border border-white/10 bg-[#101521] p-6">
            <h3 className="text-lg font-bold">Cuota y riesgos</h3>
            <div className="mt-4 space-y-3">
              <div className="rounded-xl bg-[#0b0f18] p-4">
                <p className="text-xs text-gray-500">
                  Probabilidad de equilibrio
                </p>
                <p className="mt-2 text-xl font-black">
                  {balanceProbability === null
                    ? "—"
                    : `${(balanceProbability * 100).toFixed(1)}%`}
                </p>
              </div>
              <div className="rounded-xl bg-[#0b0f18] p-4">
                <p className="text-xs text-gray-500">
                  Probabilidad estimada futura
                </p>
                <p className="mt-2 text-sm text-gray-300">
                  No disponible. El hit rate histórico no se presenta como
                  probabilidad futura garantizada.
                </p>
              </div>
              <div className="rounded-xl bg-[#0b0f18] p-4">
                <p className="text-xs text-gray-500">Valor esperado</p>
                <p className="mt-2 text-sm text-gray-300">
                  No calculable sin una probabilidad estimada justificable.
                </p>
              </div>
              <div className="rounded-xl border border-orange-500/20 bg-orange-500/10 p-4">
                <p className="text-xs text-orange-400">Veredicto</p>
                <p className="mt-2 text-sm text-gray-300">
                  Datos insuficientes para recomendar. Revisa muestra,
                  consistencia y contexto antes de tomar una decisión.
                </p>
              </div>
            </div>
          </div>
        </section>
      )}

      {player ? (
        <section className="grid gap-6 lg:grid-cols-2">
          <div className="rounded-2xl border border-white/10 bg-[#101521] p-6">
            <h3 className="text-lg font-bold">Minutos estimados</h3>
            <p className="mt-4 text-3xl font-black text-orange-400">{minutesEstimate !== null ? `${minutesEstimate.toFixed(1)} min` : "—"}</p>
            <p className="mt-2 text-sm text-gray-400">Confianza: {minutesConfidence}. Método: se prioriza el promedio de minutos de los últimos 5; si falta, últimos 10 y luego temporada registrada.</p>
            <p className="mt-2 text-xs text-gray-500">Minutos observados: {formatMetric(player.minutesAverage5)} / {formatMetric(player.minutesAverage10)} / {formatMetric(player.minutesSeasonAverage)}. Titularidades: {player.startsLast10}/{player.gamesLast10} en los últimos 10.</p>
          </div>
          <div className="rounded-2xl border border-white/10 bg-[#101521] p-6">
            <h3 className="text-lg font-bold">Disponibilidad y contexto</h3>
            <p className="mt-4 text-sm text-gray-400">Lesiones, disponibilidad actual, ritmo, defensa rival y ausencias de compañeros no están disponibles en las fuentes cargadas. Por eso no se generan factores ni proyecciones basados en esos datos.</p>
            <p className="mt-3 text-xs text-gray-500">El hit rate describe resultados históricos; no es una probabilidad futura ni una recomendación de apuesta.</p>
          </div>
        </section>
      ) : null}
    </div>
  );
}
