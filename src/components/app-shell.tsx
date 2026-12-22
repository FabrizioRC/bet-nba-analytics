"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import type { ReactNode } from "react";

const menu = [
  { label: "Dashboard", href: "/" },
  { label: "Partidos NBA", href: "/partidos" },
  { label: "Jugadores", href: "/jugadores" },
  { label: "Equipos", href: "/equipos" },
  { label: "Estadísticas", href: "/estadisticas" },
  { label: "Tendencias", href: "/tendencias" },
  { label: "BET Lab", href: "/bet-lab" },
  { label: "Historial", href: "/historial" },
  { label: "Datos Claude", href: "/datos" },
] as const;

const titles: Record<string, string> = {
  "/": "Dashboard",
  "/partidos": "Partidos NBA",
  "/jugadores": "Jugadores",
  "/equipos": "Equipos",
  "/estadisticas": "Estadísticas",
  "/tendencias": "Tendencias",
  "/bet-lab": "BET Lab",
  "/historial": "Historial",
  "/datos": "Datos Claude",
};

export function AppShell({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const title = titles[pathname] ?? "BET NBA Analytics";

  return (
    <main className="min-h-screen bg-[#080b12] text-white">
      <div className="flex min-h-screen">
        <aside className="hidden w-64 border-r border-white/10 bg-[#0c1019] p-5 md:flex md:flex-col">
          <div className="mb-10">
            <Link href="/" className="text-2xl font-black tracking-tight">
              BET <span className="text-orange-500">NBA</span>
            </Link>
            <p className="mt-1 text-xs tracking-widest text-gray-500">
              ANALYTICS PLATFORM
            </p>
          </div>

          <p className="mb-3 text-xs font-bold uppercase tracking-widest text-gray-500">
            Menú principal
          </p>

          <nav className="space-y-2" aria-label="Navegación principal">
            {menu.map((item) => {
              const active = pathname === item.href;

              return (
                <Link
                  key={item.href}
                  href={item.href}
                  aria-current={active ? "page" : undefined}
                  className={`block w-full rounded-xl px-4 py-3 text-left text-sm transition ${
                    active
                      ? "bg-orange-500 font-bold text-white"
                      : "text-gray-400 hover:bg-white/5 hover:text-white"
                  }`}
                >
                  {item.label}
                </Link>
              );
            })}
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

        <section className="min-w-0 flex-1 overflow-hidden">
          <header className="flex flex-wrap items-center justify-between gap-4 border-b border-white/10 px-6 py-5 md:px-10">
            <div>
              <p className="text-xs uppercase tracking-widest text-gray-500">
                BET / NBA / Analytics
              </p>
              <h1 className="mt-2 text-2xl font-bold">{title}</h1>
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

          <nav
            className="flex gap-2 overflow-x-auto border-b border-white/10 px-6 py-3 md:hidden"
            aria-label="Navegación móvil"
          >
            {menu.map((item) => {
              const active = pathname === item.href;

              return (
                <Link
                  key={item.href}
                  href={item.href}
                  aria-current={active ? "page" : undefined}
                  className={`whitespace-nowrap rounded-lg px-3 py-2 text-xs ${
                    active
                      ? "bg-orange-500 font-bold text-white"
                      : "bg-white/5 text-gray-400"
                  }`}
                >
                  {item.label}
                </Link>
              );
            })}
          </nav>

          {children}
        </section>
      </div>
    </main>
  );
}
