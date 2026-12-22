import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { CopySummary } from "@/components/copy-summary";
import type { NbaData } from "@/lib/nba-data";

function readPublicText(fileName: string) {
  return readFileSync(resolve(process.cwd(), "public", fileName), "utf8");
}

function formatValue(value: number | null | undefined) {
  return value === null || value === undefined ? "—" : String(value);
}

export default function DatosClaudePage() {
  const data = JSON.parse(readPublicText("datos.json")) as NbaData;
  const summary = readPublicText("resumen.txt");

  return (
    <div className="space-y-8 p-6 md:p-10">
      <section className="rounded-2xl border border-orange-500/20 bg-gradient-to-r from-orange-500/10 to-transparent p-6 md:p-8">
        <p className="text-sm font-semibold text-orange-400">
          FUENTE PÚBLICA PARA CLAUDE
        </p>
        <h2 className="mt-3 text-3xl font-black">
          Datos diarios de NBA
        </h2>
        <p className="mt-3 max-w-3xl text-sm leading-6 text-gray-400">
          Esta página incluye el HTML completo de todos los partidos y
          jugadores disponibles. Los archivos públicos se actualizan cada día
          mediante GitHub Actions.
        </p>
        <div className="mt-5">
          <CopySummary summary={summary} />
        </div>
      </section>

      <section className="grid gap-4 sm:grid-cols-2">
        <a
          href="https://raw.githubusercontent.com/FabrizioRC/bet-nba-analytics/main/public/datos.json"
          target="_blank"
          rel="noreferrer"
          className="rounded-xl border border-white/10 bg-[#101521] p-5 text-orange-400 hover:border-orange-500/50"
        >
          Abrir datos.json en GitHub
        </a>
        <a
          href="https://raw.githubusercontent.com/FabrizioRC/bet-nba-analytics/main/public/resumen.txt"
          target="_blank"
          rel="noreferrer"
          className="rounded-xl border border-white/10 bg-[#101521] p-5 text-orange-400 hover:border-orange-500/50"
        >
          Abrir resumen.txt en GitHub
        </a>
      </section>

      <section className="rounded-2xl border border-white/10 bg-[#101521] p-6">
        <h2 className="text-lg font-bold">Estado de datos</h2>
        <p className="mt-2 text-sm text-gray-400">
          Fecha: {data.date ?? "sin fecha"} · Estado: {data.status} ·
          Generado: {data.generated_at_utc ?? "sin generar"}
        </p>
        {data.warnings.map((warning) => (
          <p key={warning} className="mt-2 text-sm text-orange-400">
            {warning}
          </p>
        ))}
      </section>

      <section className="space-y-4">
        <h2 className="text-xl font-bold">
          Partidos ({data.games.length})
        </h2>
        {data.games.length === 0 ? (
          <p className="rounded-xl border border-white/10 bg-[#101521] p-6 text-gray-400">
            No hay partidos disponibles.
          </p>
        ) : (
          data.games.map((game) => (
            <article
              key={game.game_id}
              className="rounded-xl border border-white/10 bg-[#101521] p-5"
            >
              <h3 className="font-bold">
                {game.away.name} @ {game.home.name}
              </h3>
              <p className="mt-2 text-sm text-gray-400">
                {game.date} · {game.status} · {game.start_time || "hora no disponible"}
              </p>
              <p className="mt-2 text-sm text-gray-400">
                Spread: {formatValue(game.context.spread)} · Total:{" "}
                {formatValue(game.context.total)} · Back-to-back visitante:{" "}
                {game.context.back_to_back.away ? "sí" : "no"} ·
                Back-to-back local:{" "}
                {game.context.back_to_back.home ? "sí" : "no"}
              </p>
            </article>
          ))
        )}
      </section>

      <section className="space-y-4">
        <h2 className="text-xl font-bold">
          Jugadores ({data.players.length})
        </h2>
        {data.players.length === 0 ? (
          <p className="rounded-xl border border-white/10 bg-[#101521] p-6 text-gray-400">
            No hay jugadores disponibles.
          </p>
        ) : (
          <div className="overflow-x-auto rounded-xl border border-white/10">
            <table className="w-full min-w-[980px] text-left text-sm">
              <thead className="bg-[#101521] text-xs text-gray-500">
                <tr>
                  <th className="p-4">JUGADOR / EQUIPO</th>
                  <th className="p-4">RIVAL / LOCALÍA</th>
                  <th className="p-4">DISPONIBILIDAD</th>
                  <th className="p-4">ÚLTIMOS 5</th>
                  <th className="p-4">ÚLTIMOS 10</th>
                  <th className="p-4">TEMPORADA</th>
                </tr>
              </thead>
              <tbody>
                {data.players.map((player) => (
                  <tr
                    key={`${player.game_id}-${player.player_id}`}
                    className="border-t border-white/10 bg-[#0d121d]"
                  >
                    <td className="p-4">
                      <p className="font-bold">{player.name}</p>
                      <p className="text-xs text-orange-400">
                        {player.team.name} ({player.team.abbreviation})
                      </p>
                    </td>
                    <td className="p-4">
                      <p>{player.opponent.name}</p>
                      <p className="text-xs text-gray-500">
                        {player.home ? "Local" : "Visitante"}
                      </p>
                    </td>
                    <td className="p-4 text-gray-400">
                      {player.availability.status} · titular:{" "}
                      {player.availability.starter === null
                        ? "desconocido"
                        : player.availability.starter
                          ? "sí"
                          : "no"}
                    </td>
                    <td className="p-4">
                      PTS {formatValue(player.performance.last_5?.points)} ·
                      REB {formatValue(player.performance.last_5?.rebounds)} ·
                      AST {formatValue(player.performance.last_5?.assists)}
                    </td>
                    <td className="p-4">
                      PTS {formatValue(player.performance.last_10?.points)} ·
                      REB {formatValue(player.performance.last_10?.rebounds)} ·
                      AST {formatValue(player.performance.last_10?.assists)}
                    </td>
                    <td className="p-4">
                      PTS {formatValue(player.performance.season?.points)} ·
                      REB {formatValue(player.performance.season?.rebounds)} ·
                      AST {formatValue(player.performance.season?.assists)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <details className="rounded-xl border border-white/10 bg-[#101521] p-5">
        <summary className="cursor-pointer font-bold">
          JSON completo incluido en la página
        </summary>
        <pre className="mt-5 overflow-x-auto whitespace-pre-wrap text-xs text-gray-300">
          {JSON.stringify(data, null, 2)}
        </pre>
      </details>
    </div>
  );
}
