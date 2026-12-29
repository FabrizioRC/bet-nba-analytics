"use client";

import { useMemo, useState } from "react";
import { PlayerHeadshot, TeamLogo } from "@/components/nba-media";
import {
  MARKET_OPTIONS,
  calculateHitRate,
  formatMetric,
  trendLabel,
  type HitRate,
  type MarketKey,
  type TrendDirection,
} from "@/lib/trend-metrics";
import type { TrendData, TrendPlayer } from "@/lib/trends";

type RecentCount = 5 | 10 | 15;
type SortMode = "consistency" | "average" | "hitRate" | "name";

const INITIAL_LINES: Record<MarketKey, string> = {
  PTS: "",
  REB: "",
  AST: "",
  STL: "",
  BLK: "",
  PRA: "",
  PR: "",
  PA: "",
  RA: "",
};

function marketLabel(market: MarketKey): string {
  return MARKET_OPTIONS.find((option) => option.key === market)?.label ?? market;
}

function averageForCount(player: TrendPlayer, market: MarketKey, count: RecentCount): number | null {
  const metric = player.metrics[market];
  return count === 5 ? metric.average5 : count === 10 ? metric.average10 : metric.average15;
}

function hitRateForCount(player: TrendPlayer, market: MarketKey, count: RecentCount, line: number): HitRate | null {
  return calculateHitRate(player.seasonSeries[market].slice(0, count), line);
}

function trendClass(trend: TrendDirection): string {
  if (trend === "up") return "text-emerald-400";
  if (trend === "down") return "text-red-400";
  return "text-slate-300";
}

function EvolutionChart({ values, market }: { values: number[]; market: MarketKey }) {
  const chronological = [...values].reverse();
  const width = 760;
  const height = 220;
  const padding = 28;
  const min = chronological.length ? Math.min(...chronological) : 0;
  const max = chronological.length ? Math.max(...chronological) : 1;
  const range = max - min || 1;
  const points = chronological.map((value, index) => {
    const x = chronological.length === 1 ? width / 2 : padding + (index / (chronological.length - 1)) * (width - padding * 2);
    const y = padding + ((max - value) / range) * (height - padding * 2);
    return `${x},${y}`;
  });

  return (
    <div className="chart-panel">
      <div className="flex items-center justify-between">
        <div>
          <p className="section-eyebrow">Rendimiento</p>
          <h3 className="mt-1 text-sm font-black">Evolución · {marketLabel(market)}</h3>
        </div>
        <span className="chart-badge">{chronological.length} partidos</span>
      </div>
      {chronological.length < 2 ? (
        <p className="py-12 text-center text-sm text-slate-500">Se necesitan al menos 2 partidos.</p>
      ) : (
        <svg viewBox={`0 0 ${width} ${height}`} className="mt-4 h-auto w-full" role="img" aria-label={`Evolución de ${marketLabel(market)}`}>
          <defs>
            <linearGradient id="chart-area" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="#ff7a18" stopOpacity=".26" />
              <stop offset="100%" stopColor="#ff7a18" stopOpacity="0" />
            </linearGradient>
          </defs>
          {[0, 1, 2, 3].map((line) => {
            const y = padding + (line / 3) * (height - padding * 2);
            return <line key={line} x1={padding} x2={width - padding} y1={y} y2={y} stroke="rgba(255,255,255,.07)" />;
          })}
          <polygon points={`${padding},${height - padding} ${points.join(" ")} ${width - padding},${height - padding}`} fill="url(#chart-area)" />
          <polyline points={points.join(" ")} fill="none" stroke="#ff7a18" strokeWidth="4" strokeLinecap="round" strokeLinejoin="round" />
          {chronological.map((value, index) => {
            const [x, y] = points[index].split(",").map(Number);
            return (
              <g key={`${value}-${index}`}>
                <circle cx={x} cy={y} r="8" fill="#ff7a18" fillOpacity=".12" />
                <circle cx={x} cy={y} r="3.5" fill="#ffb06b" />
              </g>
            );
          })}
        </svg>
      )}
    </div>
  );
}

function HitRateTable({ player, market, line }: { player: TrendPlayer; market: MarketKey; line: number }) {
  const rows = [
    { label: "Últimos 5", values: player.seasonSeries[market].slice(0, 5) },
    { label: "Últimos 10", values: player.seasonSeries[market].slice(0, 10) },
    { label: "Últimos 15", values: player.seasonSeries[market].slice(0, 15) },
    { label: "Temporada", values: player.seasonSeries[market] },
  ];

  return (
    <div className="chart-panel overflow-x-auto">
      <div className="flex items-center justify-between gap-3">
        <div>
          <p className="section-eyebrow">Línea {line}</p>
          <h3 className="mt-1 text-sm font-black">Hit rate por ventana</h3>
        </div>
        <span className="chart-badge">Superó la línea</span>
      </div>
      <table className="mt-4 w-full min-w-[620px] text-left text-sm">
        <thead className="text-[10px] uppercase tracking-wider text-slate-500">
          <tr>
            <th className="pb-3">Ventana</th>
            <th className="pb-3">N</th>
            <th className="pb-3">Superó</th>
            <th className="pb-3">Por debajo</th>
            <th className="pb-3">Igualó</th>
            <th className="pb-3 text-right">Hit rate</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => {
            const hit = calculateHitRate(row.values, line);
            return (
              <tr key={row.label} className="border-t border-white/[0.06]">
                <td className="py-3 font-bold">{row.label}</td>
                <td className="py-3 text-slate-300">{row.values.length}</td>
                <td className="py-3 text-emerald-400">{hit ? `${hit.over} · ${hit.overPercent.toFixed(1)}%` : "—"}</td>
                <td className="py-3 text-red-400">{hit ? `${hit.under} · ${hit.underPercent.toFixed(1)}%` : "—"}</td>
                <td className="py-3 text-slate-300">{hit ? `${hit.equal} · ${hit.equalPercent.toFixed(1)}%` : "—"}</td>
                <td className="py-3 text-right text-lg font-black text-orange-400">{hit ? `${hit.overPercent.toFixed(1)}%` : "—"}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function PlayerDetail({
  player,
  market,
  line,
  recentCount,
}: {
  player: TrendPlayer;
  market: MarketKey;
  line: number | null;
  recentCount: RecentCount;
}) {
  const metric = player.metrics[market];
  const statCards = [
    ["Últimos 5", metric.average5],
    ["Últimos 10", metric.average10],
    ["Últimos 15", metric.average15],
    ["Temporada", player.seasonAverage[market]],
    ["Máximo", metric.maxRecent],
    ["Mínimo", metric.minRecent],
    ["Mediana", metric.medianRecent],
    ["Desviación", metric.standardDeviation],
  ];
  const windowSamples: Record<RecentCount, number> = {
    5: metric.samples.w5,
    10: metric.samples.w10,
    15: metric.samples.w15,
  };
  const consistencyStateLabel: Record<string, string> = {
    suficiente: "",
    insuficiente: "Datos insuficientes (menos de 3 partidos)",
    sin_datos: "Sin estadísticas válidas",
  };
  const windowRows = ([5, 10, 15] as RecentCount[]).map((size) => {
    const w = size === 5 ? metric.windows.w5 : size === 10 ? metric.windows.w10 : metric.windows.w15;
    return { label: `Últimos ${size}`, w };
  });

  return (
    <section className="trend-detail surface-card p-5 md:p-6">
      <div className="flex items-center gap-4">
        <PlayerHeadshot playerId={player.externalId} name={player.name} size={92} />
        <div className="min-w-0 flex-1">
          <p className="section-eyebrow">Detalle individual</p>
          <h2 className="mt-1 truncate text-2xl font-black">{player.name}</h2>
          <p className="mt-1 text-sm text-slate-400">
            {player.teamName ?? "Equipo no asignado"} · {player.position ?? "Sin posición"} · {player.gameCount} partidos
          </p>
          {player.teamExternalId ? (
            <div className="mt-3 inline-flex items-center gap-2 rounded-full border border-white/10 bg-white/[0.03] px-3 py-1.5">
              <TeamLogo teamId={player.teamExternalId} abbreviation={player.teamAbbreviation ?? "NBA"} size={24} />
              <span className="text-xs font-bold">{player.teamAbbreviation}</span>
            </div>
          ) : null}
        </div>
        <span className={`trend-pill ${trendClass(metric.trend)}`}>{trendLabel(metric.trend)}</span>
      </div>

      <div className="mt-5 grid grid-cols-2 gap-3 lg:grid-cols-4">
        {statCards.map(([label, value]) => {
          const size = label === "Últimos 5" ? 5 : label === "Últimos 10" ? 10 : label === "Últimos 15" ? 15 : null;
          const sample = size !== null ? windowSamples[size as RecentCount] : null;
          return (
            <div key={String(label)} className="stat-card">
              <p className="text-[10px] uppercase tracking-wider text-slate-500">{label}</p>
              <p className="mt-2 text-xl font-black">{formatMetric(value as number | null)}</p>
              {sample !== null ? (
                <p className="mt-1 text-[10px] text-slate-500">
                  {sample === 0 ? "Sin partidos válidos" : `${sample} partido${sample === 1 ? "" : "s"}${sample < (size as number) ? ` (muestra parcial de ${size})` : ""}`}
                </p>
              ) : null}
            </div>
          );
        })}
      </div>

      <div className="mt-5 chart-panel overflow-x-auto">
        <p className="section-eyebrow">Ventanas recientes · {marketLabel(market)}</p>
        <h3 className="mt-1 text-sm font-black">Promedio, mediana, máximo, mínimo y desviación</h3>
        <table className="mt-3 w-full min-w-[560px] text-left text-xs">
          <thead className="text-[10px] uppercase tracking-wider text-slate-500">
            <tr>
              <th className="pb-2">Ventana</th>
              <th className="pb-2">N</th>
              <th className="pb-2">Promedio</th>
              <th className="pb-2">Mediana</th>
              <th className="pb-2">Máx.</th>
              <th className="pb-2">Mín.</th>
              <th className="pb-2 text-right">Desv.</th>
            </tr>
          </thead>
          <tbody>
            {windowRows.map(({ label, w }) => (
              <tr key={label} className="border-t border-white/[0.06]">
                <td className="py-2 font-bold">{label}</td>
                <td className="py-2 text-slate-300">{w.sample} / {w.limit}{w.complete ? "" : " (parcial)"}</td>
                <td className="py-2">{formatMetric(w.average)}</td>
                <td className="py-2">{formatMetric(w.median)}</td>
                <td className="py-2">{formatMetric(w.max)}</td>
                <td className="py-2">{formatMetric(w.min)}</td>
                <td className="py-2 text-right">{formatMetric(w.standardDeviation)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="mt-4 grid gap-3 sm:grid-cols-3">
        <div className="stat-card">
          <p className="text-[10px] uppercase tracking-wider text-slate-500">Consistencia</p>
          <p className="mt-2 text-xl font-black text-cyan-300">{metric.consistency === null ? "—" : `${metric.consistency.toFixed(1)}%`}</p>
          <p className="mt-1 text-[10px] text-slate-500">
            {consistencyStateLabel[metric.consistencyState] || "Datos suficientes"}
          </p>
        </div>
        <div className="stat-card">
          <p className="text-[10px] uppercase tracking-wider text-slate-500">Minutos · últimos 5</p>
          <p className="mt-2 text-xl font-black">{formatMetric(player.minutesAverage5)}</p>
        </div>
        <div className="stat-card">
          <p className="text-[10px] uppercase tracking-wider text-slate-500">Titularidades · 10</p>
          <p className="mt-2 text-xl font-black text-violet-300">{player.gamesLast10 ? `${((player.startsLast10 / player.gamesLast10) * 100).toFixed(0)}%` : "—"}</p>
        </div>
      </div>

      <div className="mt-5">
        <EvolutionChart values={player.seasonSeries[market].slice(0, recentCount)} market={market} />
      </div>
      <div className="mt-5">
        {line === null ? (
          <div className="empty-state">Ingresa una línea para consultar el hit rate.</div>
        ) : (
          <HitRateTable player={player} market={market} line={line} />
        )}
      </div>
    </section>
  );
}

export function TrendsDashboard({ data }: { data: TrendData }) {
  const [search, setSearch] = useState("");
  const [team, setTeam] = useState("all");
  const [position, setPosition] = useState("all");
  const [season, setSeason] = useState(data.seasons[0] ?? "");
  const [market, setMarket] = useState<MarketKey>("PTS");
  const [recentCount, setRecentCount] = useState<RecentCount>(5);
  const [minHitRate, setMinHitRate] = useState("");
  const [sortMode, setSortMode] = useState<SortMode>("consistency");
  const [lines, setLines] = useState<Record<MarketKey, string>>(INITIAL_LINES);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [page, setPage] = useState(1);

  const lineText = lines[market];
  const parsedLine = lineText.trim() === "" ? null : Number(lineText);
  const lineValid = parsedLine !== null && Number.isFinite(parsedLine);
  const threshold = minHitRate.trim() === "" ? null : Number(minHitRate);

  const filtered = useMemo(() => {
    const result = data.players.filter((player) => {
      if (player.season !== season) return false;
      if (search && !player.name.toLowerCase().includes(search.toLowerCase())) return false;
      if (team !== "all" && player.teamId !== team) return false;
      if (position !== "all" && (position === "Sin posición" ? player.position !== null : player.position !== position)) return false;
      if (threshold !== null && Number.isFinite(threshold) && lineValid && parsedLine !== null) {
        const hit = hitRateForCount(player, market, recentCount, parsedLine);
        if (!hit || hit.overPercent < threshold) return false;
      }
      return true;
    });

    return result.sort((left, right) => {
      if (sortMode === "name") return left.name.localeCompare(right.name);
      if (sortMode === "average") return (averageForCount(right, market, recentCount) ?? -Infinity) - (averageForCount(left, market, recentCount) ?? -Infinity);
      if (sortMode === "hitRate" && lineValid && parsedLine !== null) {
        const leftHit = hitRateForCount(left, market, recentCount, parsedLine);
        const rightHit = hitRateForCount(right, market, recentCount, parsedLine);
        return (rightHit?.overPercent ?? -Infinity) - (leftHit?.overPercent ?? -Infinity);
      }
      return (right.metrics[market].consistency ?? -Infinity) - (left.metrics[market].consistency ?? -Infinity);
    });
  }, [data.players, season, search, team, position, threshold, lineValid, parsedLine, market, recentCount, sortMode]);

  const pageSize = 20;
  const pageCount = Math.max(1, Math.ceil(filtered.length / pageSize));
  const safePage = Math.min(page, pageCount);
  const pageRows = filtered.slice((safePage - 1) * pageSize, safePage * pageSize);
  const selected = filtered.find((player) => player.id === selectedId) ?? filtered[0] ?? null;

  return (
    <div className="page-enter space-y-6 p-5 md:p-8 xl:p-10">
      <section className="page-hero">
        <div>
          <p className="section-eyebrow">BET / NBA / TENDENCIAS</p>
          <h2 className="mt-3 text-3xl font-black md:text-4xl">Motor de tendencias</h2>
          <p className="mt-3 max-w-3xl text-sm leading-6 text-slate-400">
            Descubre cambios de rendimiento, compara ventanas recientes y calcula hit rates con datos reales.
          </p>
        </div>
        <div className="hero-basketball" aria-hidden="true" />
      </section>

      <section className="filter-panel">
        <div className="filter-heading">
          <div>
            <p className="section-eyebrow">Controles</p>
            <h3 className="mt-1 text-lg font-black">Personaliza el análisis</h3>
          </div>
          <span className="result-count">{filtered.length} jugadores</span>
        </div>
        <div className="mt-5 grid gap-3 sm:grid-cols-2 xl:grid-cols-5">
          <label className="filter-field">
            <span>Buscar jugador</span>
            <input value={search} onChange={(event) => { setSearch(event.target.value); setPage(1); }} placeholder="Nombre..." />
          </label>
          <label className="filter-field">
            <span>Equipo</span>
            <select value={team} onChange={(event) => { setTeam(event.target.value); setPage(1); }}>
              <option value="all">Todos</option>
              {data.teams.map((option) => <option key={option.id} value={option.id}>{option.name}</option>)}
            </select>
          </label>
          <label className="filter-field">
            <span>Posición</span>
            <select value={position} onChange={(event) => { setPosition(event.target.value); setPage(1); }}>
              <option value="all">Todas</option>
              <option value="Sin posición">Sin posición</option>
              {data.positions.map((option) => <option key={option} value={option}>{option}</option>)}
            </select>
          </label>
          <label className="filter-field">
            <span>Temporada</span>
            <select value={season} onChange={(event) => { setSeason(event.target.value); setPage(1); }}>
              {data.seasons.map((option) => <option key={option} value={option}>{option}</option>)}
            </select>
          </label>
          <label className="filter-field">
            <span>Estadística</span>
            <select value={market} onChange={(event) => setMarket(event.target.value as MarketKey)}>
              {MARKET_OPTIONS.map((option) => <option key={option.key} value={option.key}>{option.label}</option>)}
            </select>
          </label>
          <label className="filter-field">
            <span>Ventana reciente</span>
            <select value={recentCount} onChange={(event) => setRecentCount(Number(event.target.value) as RecentCount)}>
              <option value={5}>Últimos 5</option>
              <option value={10}>Últimos 10</option>
              <option value={15}>Últimos 15</option>
            </select>
          </label>
          <label className="filter-field">
            <span>Línea de {marketLabel(market)}</span>
            <input type="number" step="0.5" value={lineText} onChange={(event) => setLines((current) => ({ ...current, [market]: event.target.value }))} placeholder="Ej. 20.5" />
          </label>
          <label className="filter-field">
            <span>Hit rate mínimo</span>
            <input type="number" min="0" max="100" value={minHitRate} onChange={(event) => setMinHitRate(event.target.value)} placeholder="Ej. 60" />
          </label>
          <label className="filter-field">
            <span>Ordenar por</span>
            <select value={sortMode} onChange={(event) => setSortMode(event.target.value as SortMode)}>
              <option value="consistency">Consistencia</option>
              <option value="average">Promedio reciente</option>
              <option value="hitRate">Hit rate</option>
              <option value="name">Nombre</option>
            </select>
          </label>
        </div>
      </section>

      {!lineValid && lineText.trim() !== "" ? (
        <p className="rounded-xl border border-red-500/30 bg-red-500/10 p-3 text-sm text-red-300">La línea ingresada no es válida.</p>
      ) : null}

      <section className="grid gap-6 xl:grid-cols-[minmax(0,1fr)_minmax(380px,.78fr)]">
        <div className="surface-card overflow-hidden">
          <div className="flex items-center justify-between border-b border-white/[0.07] px-5 py-4">
            <div>
              <p className="section-eyebrow">Ranking</p>
              <h3 className="mt-1 text-lg font-black">Jugadores por {marketLabel(market)}</h3>
            </div>
            <span className="chart-badge">Últimos {recentCount}</span>
          </div>
          <div className="divide-y divide-white/[0.06]">
            {pageRows.map((player, index) => {
              const metric = player.metrics[market];
              const hit = lineValid && parsedLine !== null ? hitRateForCount(player, market, recentCount, parsedLine) : null;
              const active = selected?.id === player.id;
              return (
                <button
                  key={`${player.id}:${player.season}`}
                  type="button"
                  onClick={() => setSelectedId(player.id)}
                  className={`trend-player-row ${active ? "is-active" : ""}`}
                >
                  <span className="rank-number">{String((safePage - 1) * pageSize + index + 1).padStart(2, "0")}</span>
                  <PlayerHeadshot playerId={player.externalId} name={player.name} size={54} />
                  <span className="min-w-0 flex-1 text-left">
                    <span className="block truncate text-sm font-black">{player.name}</span>
                    <span className="mt-1 flex items-center gap-2 text-[10px] text-slate-500">
                      {player.teamExternalId ? <TeamLogo teamId={player.teamExternalId} abbreviation={player.teamAbbreviation ?? "NBA"} size={18} /> : null}
                      {player.teamAbbreviation ?? "—"} · {player.position ?? "Sin posición"} · {player.gameCount} partidos
                    </span>
                  </span>
                  <span className="stat-column">
                    <span className="text-[10px] uppercase tracking-wider text-slate-500">Promedio</span>
                    <span className="text-lg font-black">{formatMetric(averageForCount(player, market, recentCount))}</span>
                    <span className="text-[10px] text-slate-500">
                      {metric.samples[`w${recentCount}` as "w5" | "w10" | "w15"]}/{recentCount}
                    </span>
                  </span>
                  <span className="stat-column hidden sm:flex">
                    <span className="text-[10px] uppercase tracking-wider text-slate-500">Consistencia</span>
                    <span className="text-sm font-black text-cyan-300">
                      {metric.consistency === null ? (metric.consistencyState === "sin_datos" ? "Sin datos" : "Insuficiente") : `${metric.consistency.toFixed(1)}%`}
                    </span>
                  </span>
                  <span className={`trend-pill ${trendClass(metric.trend)}`}>{trendLabel(metric.trend)}</span>
                  <span className="stat-column hidden md:flex">
                    <span className="text-[10px] uppercase tracking-wider text-slate-500">Hit rate</span>
                    <span className="text-sm font-black text-orange-400">{hit ? `${hit.overPercent.toFixed(1)}%` : "—"}</span>
                  </span>
                </button>
              );
            })}
          </div>
          {pageRows.length === 0 ? <p className="p-8 text-center text-sm text-slate-500">No hay jugadores con los filtros actuales.</p> : null}
          <div className="flex items-center justify-between border-t border-white/[0.07] p-4 text-xs text-slate-400">
            <span>{filtered.length} jugadores · página {safePage} de {pageCount}</span>
            <div className="flex gap-2">
              <button type="button" disabled={safePage <= 1} onClick={() => setPage((current) => Math.max(1, current - 1))} className="pagination-button">Anterior</button>
              <button type="button" disabled={safePage >= pageCount} onClick={() => setPage((current) => Math.min(pageCount, current + 1))} className="pagination-button">Siguiente</button>
            </div>
          </div>
        </div>

        {selected ? (
          <PlayerDetail player={selected} market={market} line={lineValid ? parsedLine : null} recentCount={recentCount} />
        ) : (
          <div className="surface-card p-8 text-center text-sm text-slate-500">Selecciona un jugador para ver el detalle.</div>
        )}
      </section>
    </div>
  );
}
