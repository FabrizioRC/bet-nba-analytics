"use client";

import { useMemo, useState, useSyncExternalStore } from "react";
import type { TrendData } from "@/lib/trends";
import { formatPeruDateTime } from "@/lib/date-time";

type PickResult = "pending" | "won" | "lost" | "void";

type StoredPick = {
  id: string;
  createdAt: string;
  player: string;
  market: string;
  line: number;
  odds: number;
  stake: number;
  result: PickResult;
  note: string;
};

const STORAGE_KEY = "bet-nba-picks";

function readPicks(): StoredPick[] {
  try {
    const value = localStorage.getItem(STORAGE_KEY);
    return value ? (JSON.parse(value) as StoredPick[]) : [];
  } catch {
    return [];
  }
}

function subscribePicks(callback: () => void): () => void {
  window.addEventListener("bet-nba-picks", callback);
  return () => window.removeEventListener("bet-nba-picks", callback);
}

function getPicksSnapshot(): string {
  return localStorage.getItem(STORAGE_KEY) ?? "[]";
}

function getServerPicksSnapshot(): string {
  return "[]";
}

function resultLabel(result: PickResult): string {
  if (result === "won") {
    return "Ganado";
  }
  if (result === "lost") {
    return "Perdido";
  }
  if (result === "void") {
    return "Anulado";
  }
  return "Pendiente";
}

function resultClass(result: PickResult): string {
  if (result === "won") {
    return "text-emerald-400";
  }
  if (result === "lost") {
    return "text-red-400";
  }
  return "text-gray-400";
}

export function PicksDashboard({
  data,
  historyOnly = false,
}: {
  data: TrendData;
  historyOnly?: boolean;
}) {
  const picksSnapshot = useSyncExternalStore<string>(
    subscribePicks,
    getPicksSnapshot,
    getServerPicksSnapshot,
  );
  const picks = useMemo(
    () => JSON.parse(picksSnapshot) as StoredPick[],
    [picksSnapshot],
  );
  const [player, setPlayer] = useState(data.players[0]?.name ?? "");
  const [market, setMarket] = useState("PTS");
  const [line, setLine] = useState("");
  const [odds, setOdds] = useState("");
  const [stake, setStake] = useState("");
  const [note, setNote] = useState("");
  const [result, setResult] = useState<PickResult>("pending");

  const stats = useMemo(() => {
    const resolved = picks.filter((pick) => pick.result !== "pending");
    const won = resolved.filter((pick) => pick.result === "won").length;
    const lost = resolved.filter((pick) => pick.result === "lost").length;
    const voided = resolved.filter((pick) => pick.result === "void").length;
    const profit = resolved.reduce((sum, pick) => {
      if (pick.result === "won") {
        return sum + pick.stake * (pick.odds - 1);
      }
      if (pick.result === "lost") {
        return sum - pick.stake;
      }
      return sum;
    }, 0);
    const staked = resolved
      .filter((pick) => pick.result === "won" || pick.result === "lost")
      .reduce((sum, pick) => sum + pick.stake, 0);
    return {
      resolved: resolved.length,
      won,
      lost,
      voided,
      profit,
      roi: staked > 0 ? (profit / staked) * 100 : 0,
    };
  }, [picks]);

  function savePick() {
    const parsedLine = Number(line);
    const parsedOdds = Number(odds);
    const parsedStake = Number(stake);
    if (
      !player ||
      !Number.isFinite(parsedLine) ||
      !Number.isFinite(parsedOdds) ||
      parsedOdds <= 1 ||
      !Number.isFinite(parsedStake) ||
      parsedStake <= 0
    ) {
      return;
    }
    const pick: StoredPick = {
      id: crypto.randomUUID(),
      createdAt: new Date().toISOString(),
      player,
      market,
      line: parsedLine,
      odds: parsedOdds,
      stake: parsedStake,
      result,
      note,
    };
    const next = [pick, ...readPicks()];
    localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
    window.dispatchEvent(new Event("bet-nba-picks"));
    setLine("");
    setOdds("");
    setStake("");
    setNote("");
    setResult("pending");
  }

  function updateResult(id: string, nextResult: PickResult) {
    const next = readPicks().map((pick) =>
      pick.id === id ? { ...pick, result: nextResult } : pick,
    );
    localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
    window.dispatchEvent(new Event("bet-nba-picks"));
  }

  return (
    <div className="space-y-6 p-6 md:p-10">
      <section className="rounded-2xl border border-orange-500/20 bg-gradient-to-r from-orange-500/10 to-transparent p-6 md:p-8">
        <p className="text-sm font-semibold text-orange-400">
          BET / NBA / {historyOnly ? "HISTORIAL" : "PICKS"}
        </p>
        <h2 className="mt-3 text-3xl font-black">
          {historyOnly ? "Historial y bankroll" : "Registro de picks"}
        </h2>
        <p className="mt-3 max-w-3xl text-sm leading-6 text-gray-400">
          Los registros se guardan únicamente en este navegador. No se crean
          picks automáticamente y no se sincronizan con Supabase.
        </p>
      </section>

      {!historyOnly ? (
        <section className="grid gap-3 rounded-2xl border border-white/10 bg-[#101521] p-5 md:grid-cols-2 xl:grid-cols-4">
          <label className="text-xs text-gray-400">
            Jugador
            <select
              value={player}
              onChange={(event) => setPlayer(event.target.value)}
              className="mt-2 w-full rounded-xl border border-white/10 bg-[#0b0f18] px-3 py-3 text-sm text-white outline-none focus:border-orange-500"
            >
              {data.players.map((option) => (
                <option key={option.id} value={option.name}>
                  {option.name}
                </option>
              ))}
            </select>
          </label>
          <label className="text-xs text-gray-400">
            Mercado
            <select
              value={market}
              onChange={(event) => setMarket(event.target.value)}
              className="mt-2 w-full rounded-xl border border-white/10 bg-[#0b0f18] px-3 py-3 text-sm text-white outline-none focus:border-orange-500"
            >
              {["PTS", "REB", "AST", "PRA", "PA", "RA"].map((option) => (
                <option key={option} value={option}>
                  {option}
                </option>
              ))}
            </select>
          </label>
          <label className="text-xs text-gray-400">
            Línea
            <input
              type="number"
              step="0.5"
              value={line}
              onChange={(event) => setLine(event.target.value)}
              className="mt-2 w-full rounded-xl border border-white/10 bg-[#0b0f18] px-3 py-3 text-sm text-white outline-none focus:border-orange-500"
            />
          </label>
          <label className="text-xs text-gray-400">
            Cuota decimal
            <input
              type="number"
              step="0.01"
              value={odds}
              onChange={(event) => setOdds(event.target.value)}
              className="mt-2 w-full rounded-xl border border-white/10 bg-[#0b0f18] px-3 py-3 text-sm text-white outline-none focus:border-orange-500"
            />
          </label>
          <label className="text-xs text-gray-400">
            Stake
            <input
              type="number"
              step="0.01"
              value={stake}
              onChange={(event) => setStake(event.target.value)}
              className="mt-2 w-full rounded-xl border border-white/10 bg-[#0b0f18] px-3 py-3 text-sm text-white outline-none focus:border-orange-500"
            />
          </label>
          <label className="text-xs text-gray-400">
            Resultado inicial
            <select
              value={result}
              onChange={(event) =>
                setResult(event.target.value as PickResult)
              }
              className="mt-2 w-full rounded-xl border border-white/10 bg-[#0b0f18] px-3 py-3 text-sm text-white outline-none focus:border-orange-500"
            >
              <option value="pending">Pendiente</option>
              <option value="won">Ganado</option>
              <option value="lost">Perdido</option>
              <option value="void">Anulado</option>
            </select>
          </label>
          <label className="text-xs text-gray-400 md:col-span-2">
            Análisis justificativo
            <textarea
              value={note}
              onChange={(event) => setNote(event.target.value)}
              rows={3}
              className="mt-2 w-full rounded-xl border border-white/10 bg-[#0b0f18] px-3 py-3 text-sm text-white outline-none focus:border-orange-500"
            />
          </label>
          <button
            type="button"
            onClick={savePick}
            className="rounded-xl bg-orange-500 px-4 py-3 text-sm font-bold text-white hover:bg-orange-400 md:col-span-2 xl:col-span-4"
          >
            Guardar pick
          </button>
        </section>
      ) : null}

      <section className="grid gap-3 sm:grid-cols-2 xl:grid-cols-5">
        {[
          ["Picks resueltos", stats.resolved],
          ["Ganados", stats.won],
          ["Perdidos", stats.lost],
          ["Ganancia neta", stats.profit.toFixed(2)],
          ["ROI", `${stats.roi.toFixed(1)}%`],
        ].map(([label, value]) => (
          <div key={String(label)} className="rounded-2xl border border-white/10 bg-[#101521] p-5">
            <p className="text-xs text-gray-500">{label}</p>
            <p className="mt-2 text-2xl font-black">{value}</p>
          </div>
        ))}
      </section>

      <section className="overflow-x-auto rounded-2xl border border-white/10 bg-[#101521]">
        <table className="w-full min-w-[900px] text-left text-sm">
          <thead className="bg-[#111622] text-xs text-gray-500">
            <tr>
              <th className="p-4">FECHA</th>
              <th className="p-4">JUGADOR</th>
              <th className="p-4">MERCADO</th>
              <th className="p-4">LÍNEA</th>
              <th className="p-4">CUOTA</th>
              <th className="p-4">STAKE</th>
              <th className="p-4">RESULTADO</th>
            </tr>
          </thead>
          <tbody>
            {picks.map((pick) => (
              <tr key={pick.id} className="border-t border-white/10">
                <td className="p-4 text-gray-400">
                  {formatPeruDateTime(pick.createdAt)}
                </td>
                <td className="p-4 font-bold">{pick.player}</td>
                <td className="p-4">{pick.market}</td>
                <td className="p-4">{pick.line}</td>
                <td className="p-4">{pick.odds}</td>
                <td className="p-4">{pick.stake}</td>
                <td className="p-4">
                  <select
                    value={pick.result}
                    onChange={(event) =>
                      updateResult(pick.id, event.target.value as PickResult)
                    }
                    className={`rounded-lg border border-white/10 bg-[#0b0f18] px-2 py-2 ${resultClass(pick.result)}`}
                  >
                    {["pending", "won", "lost", "void"].map((option) => (
                      <option key={option} value={option}>
                        {resultLabel(option as PickResult)}
                      </option>
                    ))}
                  </select>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {picks.length === 0 ? (
          <p className="p-8 text-center text-sm text-gray-400">
            No hay picks registrados en este navegador.
          </p>
        ) : null}
      </section>
    </div>
  );
}
