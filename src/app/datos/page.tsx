import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { connection } from "next/server";
import { CopySummary } from "@/components/copy-summary";
import { buildClaudeSummary, loadClaudeFeed, type ClaudeFeed } from "@/lib/claude-feed";

export const instant = false;

function readPublicText(fileName: string) {
  try {
    return readFileSync(resolve(process.cwd(), "public", fileName), "utf8");
  } catch {
    return null;
  }
}

function formatNumber(value: unknown, digits = 1) {
  return typeof value === "number" ? value.toFixed(digits) : "—";
}

type PlayerEntry = {
  name: string;
  position?: string | null;
  team: { name: string; abbreviation: string } | null;
  opponent: { name: string; abbreviation: string } | null;
  home: boolean | null;
  plays_today?: boolean;
  availability: { detail?: string; updated_at?: string | null; reason?: string | null };
  season: Record<string, unknown> | null;
  last_5: Record<string, unknown> | null;
  last_10: Record<string, unknown> | null;
  last_15: Record<string, unknown> | null;
  dnp_last_15?: number;
  last_15_games: Array<{
    date: string | null;
    opponent: string | null;
    home: boolean | null;
    result: string | null;
    minutes: number | null;
    points: number | null;
    rebounds: number | null;
    assists: number | null;
    steals: number | null;
    blocks: number | null;
    turnovers: number | null;
    PRA: number | null;
    did_not_play?: boolean;
  }>;
};

function triple(summary: Record<string, unknown> | null | undefined) {
  if (!summary) return "—";
  return [summary.points, summary.rebounds, summary.assists]
    .map((value) => formatNumber(value))
    .join(" / ");
}

export default async function DatosClaudePage() {
  await connection();

  let data: ClaudeFeed | null = null;
  let summary: string | null = null;
  let sourceLabel = "En vivo desde Supabase";
  let loadError: string | null = null;

  try {
    data = await loadClaudeFeed();
    summary = buildClaudeSummary(data);
  } catch (error) {
    loadError = error instanceof Error ? error.message : "No se pudo cargar la fuente viva";
    const raw = readPublicText("datos.json");
    if (raw) {
      try {
        data = JSON.parse(raw) as ClaudeFeed;
        summary = readPublicText("resumen.txt") ?? buildClaudeSummary(data);
        sourceLabel =
          data.schema_version === "2.0"
            ? "Archivo público generado por GitHub Actions (respaldo)"
            : "Archivo público antiguo (esquema 1.0)";
      } catch {
        data = null;
      }
    }
  }

  if (!data || !summary) {
    return (
      <div className="space-y-6 p-6 md:p-10">
        <section className="rounded-2xl border border-red-500/30 bg-[#101521] p-6">
          <h2 className="text-xl font-black">Fuente para Claude no disponible</h2>
          <p className="mt-2 text-sm text-gray-400">
            {loadError ?? "No se pudo cargar ni la fuente en vivo ni el archivo público."}
          </p>
        </section>
      </div>
    );
  }

  const players = data.players as unknown as PlayerEntry[];
  const playersToday = players.filter((player) => player.plays_today);

  return (
    <div className="space-y-8 p-6 md:p-10">
      <section className="rounded-2xl border border-orange-500/20 bg-gradient-to-r from-orange-500/10 to-transparent p-6 md:p-8">
        <p className="text-sm font-semibold text-orange-400">FUENTE PÚBLICA PARA CLAUDE</p>
        <h2 className="mt-3 text-3xl font-black">Datos de la jornada NBA</h2>
        <p className="mt-3 max-w-3xl text-sm leading-6 text-gray-400">
          Jornada <strong className="text-white">{data.date}</strong> · estado{" "}
          <strong className="text-white">{data.status}</strong> · temporada {data.season} ·{" "}
          {sourceLabel}. Generado {data.generated_at_utc}. Incluye partidos con cuotas
          (spread, total, moneyline) y back-to-back, lesiones/disponibilidad, jugadores
          con promedios de temporada y últimos 5/10/15, y el partido a partido de los
          últimos 15 de cada jugador.
        </p>
        <div className="mt-5">
          <CopySummary summary={summary} />
        </div>
      </section>

      <section className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <a
          href="/api/datos"
          target="_blank"
          rel="noreferrer"
          className="rounded-xl border border-orange-500/40 bg-[#101521] p-5 text-orange-400 hover:border-orange-500"
        >
          JSON en vivo · /api/datos
        </a>
        <a
          href="/api/resumen"
          target="_blank"
          rel="noreferrer"
          className="rounded-xl border border-orange-500/40 bg-[#101521] p-5 text-orange-400 hover:border-orange-500"
        >
          Resumen en vivo · /api/resumen
        </a>
        <a
          href="https://raw.githubusercontent.com/FabrizioRC/bet-nba-analytics/main/public/datos.json"
          target="_blank"
          rel="noreferrer"
          className="rounded-xl border border-white/10 bg-[#101521] p-5 text-gray-300 hover:border-orange-500/50"
        >
          datos.json en GitHub
        </a>
        <a
          href="https://raw.githubusercontent.com/FabrizioRC/bet-nba-analytics/main/public/resumen.txt"
          target="_blank"
          rel="noreferrer"
          className="rounded-xl border border-white/10 bg-[#101521] p-5 text-gray-300 hover:border-orange-500/50"
        >
          resumen.txt en GitHub
        </a>
      </section>

      <section className="rounded-2xl border border-white/10 bg-[#101521] p-6">
        <h2 className="text-lg font-bold">Estado de datos</h2>
        <p className="mt-2 text-sm text-gray-400">
          Fecha: {data.date} · Estado: {data.status} · Generado: {data.generated_at_utc}
        </p>
        <p className="mt-1 text-sm text-gray-400">
          Partidos: {data.games.length} · Jugadores: {data.players.length} · Lesiones:{" "}
          {data.injuries.length} · Equipos: {data.teams.length}
        </p>
        {data.warnings.map((warning) => (
          <p key={warning} className="mt-2 text-sm text-orange-400">
            {warning}
          </p>
        ))}
      </section>

      <section className="space-y-4">
        <h2 className="text-xl font-bold">Partidos ({data.games.length})</h2>
        {data.games.length === 0 ? (
          <p className="rounded-xl border border-white/10 bg-[#101521] p-6 text-gray-400">
            No hay partidos disponibles.
          </p>
        ) : (
          data.games.map((game) => (
            <article key={game.game_id} className="rounded-xl border border-white/10 bg-[#101521] p-5">
              <div className="flex flex-wrap items-center justify-between gap-3">
                <h3 className="font-bold">
                  {game.away.name} @ {game.home.name}
                </h3>
                <span className="text-xs text-gray-500">
                  {game.game_id} · {game.status}
                </span>
              </div>
              <p className="mt-2 text-sm text-gray-400">
                {game.date} · {game.start_time_utc ?? "hora no disponible"}
                {game.status === "finished" ? ` · ${game.score.away}–${game.score.home}` : ""}
              </p>
              <p className="mt-2 text-sm text-gray-400">
                Spread:{" "}
                {game.context.spread === null
                  ? "no disponible"
                  : `${game.context.spread_team} ${game.context.spread > 0 ? "+" : ""}${game.context.spread}`}{" "}
                · Total: {game.context.total ?? "no disponible"} · Moneyline:{" "}
                {game.context.moneyline.away ?? "—"} / {game.context.moneyline.home ?? "—"} ·
                Fuente cuotas: {game.context.odds_source}
              </p>
              <p className="mt-1 text-sm text-gray-400">
                Back-to-back — visitante: {game.context.back_to_back.away ? "sí" : "no"} · local:{" "}
                {game.context.back_to_back.home ? "sí" : "no"}
              </p>
            </article>
          ))
        )}
      </section>

      <section className="space-y-4">
        <h2 className="text-xl font-bold">Lesiones y disponibilidad ({data.injuries.length})</h2>
        {data.injuries.length === 0 ? (
          <p className="rounded-xl border border-white/10 bg-[#101521] p-6 text-gray-400">
            Sin lesiones reportadas en el último reporte.
          </p>
        ) : (
          <div className="overflow-x-auto rounded-xl border border-white/10">
            <table className="w-full min-w-[720px] text-left text-sm">
              <thead className="bg-[#101521] text-xs text-gray-500">
                <tr>
                  <th className="p-3">JUGADOR</th>
                  <th className="p-3">EQUIPO</th>
                  <th className="p-3">ESTADO</th>
                  <th className="p-3">MOTIVO</th>
                  <th className="p-3">ACTUALIZADO</th>
                </tr>
              </thead>
              <tbody>
                {data.injuries.map((injury) => (
                  <tr
                    key={`${injury.player_id ?? injury.name}-${injury.updated_at ?? ""}`}
                    className="border-t border-white/10 bg-[#0d121d]"
                  >
                    <td className="p-3 font-semibold">{injury.name}</td>
                    <td className="p-3 text-orange-400">{injury.team ?? "—"}</td>
                    <td className="p-3">{injury.detail}</td>
                    <td className="p-3 text-gray-400">{injury.reason ?? "—"}</td>
                    <td className="p-3 text-xs text-gray-500">{injury.updated_at ?? "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <section className="space-y-4">
        <h2 className="text-xl font-bold">
          Jugadores de la jornada ({playersToday.length})
        </h2>
        <div className="overflow-x-auto rounded-xl border border-white/10">
          <table className="w-full min-w-[1080px] text-left text-sm">
            <thead className="bg-[#101521] text-xs text-gray-500">
              <tr>
                <th className="p-4">JUGADOR / EQUIPO</th>
                <th className="p-4">RIVAL / LOCALÍA</th>
                <th className="p-4">DISPONIBILIDAD</th>
                <th className="p-4">TEMPORADA</th>
                <th className="p-4">ÚLTIMOS 5</th>
                <th className="p-4">ÚLTIMOS 10</th>
                <th className="p-4">ÚLTIMOS 15</th>
              </tr>
            </thead>
            <tbody>
              {playersToday.map((player) => (
                <tr
                  key={`${player.name}-${player.team?.abbreviation ?? ""}`}
                  className="border-t border-white/10 bg-[#0d121d]"
                >
                  <td className="p-4">
                    <p className="font-bold">
                      {player.name}
                      {player.position ? (
                        <span className="ml-2 text-xs font-normal text-gray-500">
                          {player.position}
                        </span>
                      ) : null}
                    </p>
                    <p className="text-xs text-orange-400">
                      {player.team?.name} ({player.team?.abbreviation})
                    </p>
                  </td>
                  <td className="p-4">
                    <p>{player.opponent?.name ?? "—"}</p>
                    <p className="text-xs text-gray-500">
                      {player.home ? "Local" : "Visitante"}
                    </p>
                  </td>
                  <td className="p-4 text-gray-400">
                    {player.availability.detail}
                    {player.availability.reason ? (
                      <span className="block text-xs text-gray-500">
                        {player.availability.reason}
                      </span>
                    ) : null}
                  </td>
                  <td className="p-4">{triple(player.season)}</td>
                  <td className="p-4">{triple(player.last_5)}</td>
                  <td className="p-4">{triple(player.last_10)}</td>
                  <td className="p-4">{triple(player.last_15)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="text-xs text-gray-500">
          Formato: PTS / REB / AST. El JSON incluye además el partido a partido de los últimos
          15 partidos de cada jugador (minutos, puntos, rebotes, asistencias, robos, tapones,
          pérdidas y combinados PRA/PR/PA/RA).
        </p>
      </section>

      <details className="rounded-xl border border-white/10 bg-[#101521] p-5">
        <summary className="cursor-pointer font-bold">Resumen completo para Claude</summary>
        <pre className="mt-5 overflow-x-auto whitespace-pre-wrap text-xs text-gray-300">
          {summary}
        </pre>
      </details>

      <details className="rounded-xl border border-white/10 bg-[#101521] p-5">
        <summary className="cursor-pointer font-bold">JSON completo incluido en la página</summary>
        <pre className="mt-5 overflow-x-auto whitespace-pre-wrap text-xs text-gray-300">
          {JSON.stringify(data, null, 2)}
        </pre>
      </details>
    </div>
  );
}
