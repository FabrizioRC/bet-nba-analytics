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
  { label: "Matchups", href: "/matchups" },
  { label: "BET Lab", href: "/bet-lab" },
  { label: "Picks", href: "/picks" },
  { label: "Historial", href: "/historial" },
  { label: "Datos Claude", href: "/datos" },
  { label: "Conexión", href: "/conexion" },
] as const;

const titles: Record<string, string> = {
  "/": "Dashboard",
  "/partidos": "Partidos NBA",
  "/jugadores": "Jugadores",
  "/equipos": "Equipos",
  "/estadisticas": "Estadísticas",
  "/tendencias": "Tendencias",
  "/matchups": "Matchups",
  "/bet-lab": "BET Lab",
  "/picks": "Picks",
  "/historial": "Historial",
  "/datos": "Datos Claude",
  "/conexion": "Conexión",
};

export function AppShell({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const title = titles[pathname] ?? "BET NBA Analytics";

  return (
    <main className="app-shell min-h-screen text-white">
      <div className="flex min-h-screen">
        <aside className="app-sidebar hidden w-72 border-r border-white/10 p-5 md:flex md:flex-col">
          <div className="mb-10">
            <Link href="/" className="flex items-center gap-3 text-2xl font-black tracking-tight">
              <span className="brand-mark grid size-9 place-items-center rounded-xl bg-orange-500 text-sm text-white">B</span>
              <span>
              BET <span className="text-orange-500">NBA</span>
              </span>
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
                  className={`nav-item flex w-full items-center gap-3 rounded-xl px-4 py-3 text-left text-sm ${
                    active
                      ? "bg-orange-500 font-bold text-white"
                      : "text-gray-400 hover:bg-white/5 hover:text-white"
                  }`}
                >
                  <span className="nav-dot" />
                  <span>{item.label}</span>
                </Link>
              );
            })}
          </nav>

          <div className="system-card mt-auto rounded-xl border border-white/10 p-4">
            <p className="text-xs text-gray-500">SISTEMA</p>
            <p className="mt-2 text-sm font-semibold text-orange-400">
              BET Analytics v1.0
            </p>
            <p className="mt-1 text-xs text-gray-500">
              Datos reales disponibles
            </p>
          </div>
        </aside>

        <section className="min-w-0 flex-1 overflow-hidden">
          <header className="app-header flex flex-wrap items-center justify-between gap-4 border-b border-white/10 px-5 py-4 md:px-8">
            <div>
              <p className="text-xs uppercase tracking-widest text-gray-500">
                BET / NBA / Analytics
              </p>
              <h1 className="mt-2 text-2xl font-bold">{title}</h1>
            </div>

            <div className="flex items-center gap-3">
              <span className="header-status">
                <span className="live-dot" />
                Datos activos
              </span>
              <div className="brand-mark rounded-full bg-orange-500 px-3 py-2 text-sm font-black">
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
                  className={`nav-item whitespace-nowrap rounded-lg px-3 py-2 text-xs ${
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
