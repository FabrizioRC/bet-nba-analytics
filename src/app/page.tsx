
"use client";

import { useState } from "react";

const games = [
  { away: "LAL", home: "GSW", time: "22:00", status: "PROGRAMADO" },
  { away: "BOS", home: "NYK", time: "22:30", status: "PROGRAMADO" },
  { away: "DEN", home: "PHX", time: "23:00", status: "PROGRAMADO" },
];

const players = [
  { name: "Stephen Curry", team: "GSW", points: 27.4, rebounds: 4.5, assists: 5.8 },
  { name: "Jayson Tatum", team: "BOS", points: 26.1, rebounds: 8.2, assists: 4.7 },
  { name: "Nikola Jokic", team: "DEN", points: 29.2, rebounds: 12.4, assists: 9.1 },
  { name: "Tyrese Maxey", team: "PHI", points: 25.8, rebounds: 3.6, assists: 6.2 },
];

export default function Home() {
  const [section, setSection] = useState("Dashboard");

  const menu = [
    "Dashboard",
    "Partidos NBA",
    "Jugadores",
    "Equipos",
    "Estadísticas",
    "Tendencias",
    "BET Lab",
    "Historial",
  ];

  return (
    <main className="min-h-screen bg-[#080b12] text-white">
      <div className="flex min-h-screen">
        <aside className="hidden w-64 border-r border-white/10 bg-[#0c1019] p-5 md:flex md:flex-col">
          <div className="mb-10">
            <h1 className="text-2xl font-black tracking-tight">
              BET <span className="text-orange-500">NBA</span>
            </h1>
            <p className="mt-1 text-xs tracking-widest text-gray-500">
              ANALYTICS PLATFORM
            </p>
          </div>

          <p className="mb-3 text-xs font-bold uppercase tracking-widest text-gray-500">
            Menú principal
          </p>

          <nav className="space-y-2">
            {menu.map((item) => (
              <button
                key={item}
                onClick={() => setSection(item)}
                className={`w-full rounded-xl px-4 py-3 text-left text-sm transition ${
                  section === item
                    ? "bg-orange-500 font-bold text-white"
                    : "text-gray-400 hover:bg-white/5 hover:text-white"
                }`}
              >
                {item}
              </button>
            ))}
          </nav>

          <div className="mt-auto rounded-xl border border-white/10 bg-white/[0.03] p-4">
            <p className="text-xs text-gray-500">SISTEMA</p>
            <p className="mt-2 text-sm font-semibold text-orange-400">
              BET Analytics v1.0
            </p>
            <p className="mt-1 text-xs text-gray-500">
              Modo demostración
            </p>
          </div>
        </aside>

        <section className="flex-1 overflow-hidden">
          <header className="flex flex-wrap items-center justify-between gap-4 border-b border-white/10 px-6 py-5 md:px-10">
            <div>
              <p className="text-xs uppercase tracking-widest text-gray-500">
                BET / NBA / Analytics
              </p>
              <h2 className="mt-2 text-2xl font-bold">{section}</h2>
            </div>

            <div className="flex items-center gap-3">
              <span className="rounded-full border border-orange-500/30 bg-orange-500/10 px-3 py-2 text-xs text-orange-400">
                DEMO
              </span>
              <div className="rounded-full bg-orange-500 px-3 py-2 text-sm font-black">
                BET
              </div>
            </div>
          </header>

          <div className="space-y-8 p-6 md:p-10">
            <div className="rounded-2xl border border-orange-500/20 bg-gradient-to-r from-orange-500/10 to-transparent p-6 md:p-8">
              <p className="text-sm font-semibold text-orange-400">
                BIENVENIDO A BET NBA ANALYTICS
              </p>
              <h3 className="mt-3 text-3xl font-black md:text-4xl">
                Analiza. Compara.
                <span className="text-orange-500"> Decide.</span>
              </h3>
              <p className="mt-3 max-w-2xl text-sm leading-6 text-gray-400">
                Plataforma de análisis estadístico NBA para evaluar el
                rendimiento de jugadores, equipos, partidos y tendencias.
              </p>
            </div>

            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
              {[
                { label: "Partidos analizados", value: "—", detail: "Esperando datos reales" },
                { label: "Jugadores registrados", value: "—", detail: "Base NBA pendiente" },
                { label: "Picks evaluados", value: "—", detail: "BET Lab pendiente" },
                { label: "Precisión histórica", value: "—", detail: "Sin resultados registrados" },
              ].map((stat) => (
                <div
                  key={stat.label}
                  className="rounded-2xl border border-white/10 bg-[#101521] p-5"
                >
                  <p className="text-sm text-gray-400">{stat.label}</p>
                  <p className="mt-4 text-3xl font-black">{stat.value}</p>
                  <p className="mt-2 text-xs text-gray-500">{stat.detail}</p>
                </div>
              ))}
            </div>

            <div className="grid grid-cols-1 gap-8 xl:grid-cols-2">
              <div className="rounded-2xl border border-white/10 bg-[#101521] p-5">
                <div className="mb-6 flex items-center justify-between">
                  <div>
                    <h3 className="text-lg font-bold">Partidos NBA</h3>
                    <p className="mt-1 text-xs text-gray-500">
                      Calendario de demostración
                    </p>
                  </div>
                  <span className="text-xs text-orange-400">AGENDA</span>
                </div>

                <div className="space-y-3">
                  {games.map((game) => (
                    <div
                      key={game.away + game.home}
                      className="flex items-center justify-between rounded-xl border border-white/5 bg-white/[0.02] p-4"
                    >
                      <div className="flex items-center gap-4">
                        <div className="text-center">
                          <p className="text-lg font-black">{game.away}</p>
                          <p className="text-xs text-gray-500">VISITANTE</p>
                        </div>
                        <span className="text-xs text-gray-600">VS</span>
                        <div className="text-center">
                          <p className="text-lg font-black">{game.home}</p>
                          <p className="text-xs text-gray-500">LOCAL</p>
                        </div>
                      </div>

                      <div className="text-right">
                        <p className="text-sm font-bold">{game.time}</p>
                        <p className="mt-1 text-[10px] text-orange-400">
                          {game.status}
                        </p>
                      </div>
                    </div>
                  ))}
                </div>
              </div>

              <div className="rounded-2xl border border-white/10 bg-[#101521] p-5">
                <div className="mb-6">
                  <h3 className="text-lg font-bold">Jugadores destacados</h3>
                  <p className="mt-1 text-xs text-gray-500">
                    Valores ilustrativos por partido
                  </p>
                </div>

                <div className="overflow-x-auto">
                  <table className="w-full text-left text-sm">
                    <thead>
                      <tr className="border-b border-white/10 text-xs text-gray-500">
                        <th className="pb-3">JUGADOR</th>
                        <th className="pb-3">PTS</th>
                        <th className="pb-3">REB</th>
                        <th className="pb-3">AST</th>
                      </tr>
                    </thead>
                    <tbody>
                      {players.map((player) => (
                        <tr
                          key={player.name}
                          className="border-b border-white/5"
                        >
                          <td className="py-4">
                            <p className="font-semibold">{player.name}</p>
                            <p className="text-xs text-orange-400">
                              {player.team}
                            </p>
                          </td>
                          <td className="font-bold">{player.points}</td>
                          <td>{player.rebounds}</td>
                          <td>{player.assists}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            </div>

            <div className="rounded-2xl border border-white/10 bg-[#101521] p-6">
              <h3 className="text-lg font-bold">BET Lab</h3>
              <p className="mt-2 text-sm leading-6 text-gray-400">
                El laboratorio estadístico permitirá evaluar líneas de puntos,
                rebotes, asistencias y combinaciones. El análisis utilizará
                tendencias recientes, minutos, rol, matchup, probabilidad
                estimada y valor esperado. El mercado de triples queda excluido.
              </p>

              <div className="mt-5 flex flex-wrap gap-3">
                {["Puntos", "Rebotes", "Asistencias", "P+R", "P+A", "R+A"].map(
                  (market) => (
                    <span
                      key={market}
                      className="rounded-lg border border-white/10 bg-white/5 px-4 py-2 text-sm text-gray-300"
                    >
                      {market}
                    </span>
                  )
                )}
              </div>
            </div>

            <footer className="border-t border-white/10 pt-5 text-xs text-gray-600">
              BET NBA Analytics · Plataforma estadística · Datos de demostración
            </footer>
          </div>
        </section>
      </div>
    </main>
  );
}
