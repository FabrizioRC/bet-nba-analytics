import Link from "next/link";

const quickLinks = [
  { label: "Partidos NBA", href: "/partidos" },
  { label: "Jugadores", href: "/jugadores" },
  { label: "Equipos", href: "/equipos" },
  { label: "Estadísticas", href: "/estadisticas" },
  { label: "Tendencias", href: "/tendencias" },
  { label: "BET Lab", href: "/bet-lab" },
  { label: "Historial", href: "/historial" },
  { label: "Datos Claude", href: "/datos" },
] as const;

export default function Home() {
  return (
    <div className="space-y-8 p-6 md:p-10">
      <div className="rounded-2xl border border-orange-500/20 bg-gradient-to-r from-orange-500/10 to-transparent p-6 md:p-8">
        <p className="text-sm font-semibold text-orange-400">
          BIENVENIDO A BET NBA ANALYTICS
        </p>
        <h2 className="mt-3 text-3xl font-black md:text-4xl">
          Analiza. Compara.
          <span className="text-orange-500"> Decide.</span>
        </h2>
        <p className="mt-3 max-w-2xl text-sm leading-6 text-gray-400">
          Plataforma de análisis estadístico NBA para evaluar el rendimiento
          de jugadores, equipos, partidos y tendencias.
        </p>
      </div>

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        {[
          "Partidos analizados",
          "Jugadores registrados",
          "Picks evaluados",
          "Precisión histórica",
        ].map((label) => (
          <div
            key={label}
            className="rounded-2xl border border-white/10 bg-[#101521] p-5"
          >
            <p className="text-sm text-gray-400">{label}</p>
            <p className="mt-4 text-3xl font-black">—</p>
            <p className="mt-2 text-xs text-gray-500">
              Esperando datos reales
            </p>
          </div>
        ))}
      </div>

      <div className="rounded-2xl border border-white/10 bg-[#101521] p-6">
        <h2 className="text-lg font-bold">Explorar secciones</h2>
        <p className="mt-2 text-sm text-gray-400">
          Accede a cada apartado desde la navegación.
        </p>
        <div className="mt-5 grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
          {quickLinks.map((item) => (
            <Link
              key={item.href}
              href={item.href}
              className="rounded-xl border border-white/10 bg-white/[0.03] px-4 py-3 text-sm text-gray-300 transition hover:border-orange-500/50 hover:text-orange-400"
            >
              {item.label}
            </Link>
          ))}
        </div>
      </div>

      <footer className="border-t border-white/10 pt-5 text-xs text-gray-600">
        BET NBA Analytics · Plataforma estadística · Sin datos reales cargados
      </footer>
    </div>
  );
}
