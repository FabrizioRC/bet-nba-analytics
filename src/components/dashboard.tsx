import Link from "next/link";
import type { DashboardData, PlatformGame } from "@/lib/platform-data";
import { PlayerHeadshot, TeamLogo } from "@/components/nba-media";
import { formatPeruDateTime, formatPeruGameDate, formatPeruGameTime } from "@/lib/date-time";

function GameCard({ game, live = false }: { game: PlatformGame; live?: boolean }) {
  const away = game.awayTeam;
  const home = game.homeTeam;
  const finished = game.status === "finished";

  return (
    <Link
      href="/partidos"
      className="matchup-card group block rounded-2xl border border-white/10 bg-[#0b111d]/80 p-4"
    >
      <div className="flex items-center justify-between gap-3">
        <div className="flex min-w-0 items-center gap-3">
          {away ? (
            <TeamLogo teamId={away.external_id} abbreviation={away.abbreviation} size={42} />
          ) : (
            <span className="team-logo-fallback size-10">—</span>
          )}
          <div>
            <p className="font-bold">{away?.abbreviation ?? "—"}</p>
            <p className="truncate text-xs text-gray-500">{away?.city}</p>
          </div>
        </div>

        <div className="text-center">
          {finished || live ? (
            <p className="text-lg font-black">
              {game.away_score ?? "—"} <span className="text-gray-600">–</span>{" "}
              {game.home_score ?? "—"}
            </p>
          ) : (
            <p className="text-sm font-bold text-gray-400">VS</p>
          )}
          <p className={`mt-1 text-[10px] font-bold uppercase tracking-wider ${live ? "text-red-400" : "text-gray-500"}`}>
            {live ? "En vivo" : finished ? "Final" : `${formatPeruGameDate(game.start_time_utc, game.game_date)} · ${formatPeruGameTime(game.start_time_utc)}`}
          </p>
        </div>

        <div className="flex min-w-0 items-center gap-3 text-right">
          <div>
            <p className="font-bold">{home?.abbreviation ?? "—"}</p>
            <p className="truncate text-xs text-gray-500">{home?.city}</p>
          </div>
          {home ? (
            <TeamLogo teamId={home.external_id} abbreviation={home.abbreviation} size={42} />
          ) : (
            <span className="team-logo-fallback size-10">—</span>
          )}
        </div>
      </div>
    </Link>
  );
}

function SectionHeading({
  eyebrow,
  title,
  href,
}: {
  eyebrow: string;
  title: string;
  href?: string;
}) {
  return (
    <div className="flex items-end justify-between gap-4">
      <div>
        <p className="section-eyebrow">{eyebrow}</p>
        <h2 className="mt-1 text-xl font-black">{title}</h2>
      </div>
      {href ? (
        <Link href={href} className="section-link">
          Ver todo <span aria-hidden="true">→</span>
        </Link>
      ) : null}
    </div>
  );
}

export function Dashboard({ data }: { data: DashboardData }) {
  const counts = [
    { label: "Equipos NBA", value: data.counts.teams, accent: "orange" },
    { label: "Jugadores", value: data.counts.players, accent: "cyan" },
    { label: "Activos", value: data.counts.activePlayers, accent: "violet" },
    { label: "Partidos", value: data.counts.games, accent: "lime" },
  ];

  return (
    <div className="page-enter space-y-8 p-5 md:p-8 xl:p-10">
      <section className="hero-panel overflow-hidden rounded-[2rem] border border-orange-500/25 p-6 md:p-10">
        <div className="relative z-10 max-w-3xl">
          <div className="inline-flex items-center gap-2 rounded-full border border-orange-400/25 bg-orange-500/10 px-3 py-1.5 text-xs font-bold uppercase tracking-widest text-orange-300">
            <span className="live-dot" />
            Datos NBA reales
          </div>
          <h2 className="mt-5 text-4xl font-black leading-tight md:text-6xl">
            Tu ventaja empieza
            <span className="hero-gradient-text block">con mejores datos.</span>
          </h2>
          <p className="mt-5 max-w-2xl text-sm leading-7 text-slate-300 md:text-base">
            Analiza partidos, jugadores y tendencias con una experiencia rápida,
            clara y diseñada para tomar decisiones con confianza.
          </p>
          <div className="mt-7 flex flex-wrap gap-3">
            <Link href="/jugadores" className="primary-button">
              Explorar jugadores
            </Link>
            <Link href="/equipos" className="secondary-button">
              Ver equipos
            </Link>
          </div>
          <p className="mt-5 text-xs text-slate-500">
            Última actualización: {formatPeruDateTime(data.lastUpdated)}
          </p>
        </div>
        <div className="hero-court" aria-hidden="true" />
      </section>

      <section className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        {counts.map((item) => (
          <div key={item.label} className={`metric-card metric-${item.accent}`}>
            <p className="text-xs font-semibold uppercase tracking-wider text-slate-400">
              {item.label}
            </p>
            <p className="mt-3 text-3xl font-black md:text-4xl">{item.value.toLocaleString("es-PE")}</p>
            <div className="metric-line" />
          </div>
        ))}
      </section>

      <section className="grid gap-6 xl:grid-cols-[1.15fr_.85fr]">
        <div className="surface-card p-5 md:p-6">
          <SectionHeading eyebrow="Ahora" title="Partidos en vivo" href="/partidos" />
          <div className="mt-5 space-y-3">
            {data.live.length ? data.live.slice(0, 3).map((game) => (
              <GameCard key={game.id} game={game} live />
            )) : (
              <div className="empty-state">
                <span className="live-dot opacity-50" />
                No hay partidos en vivo ahora.
              </div>
            )}
          </div>
        </div>

        <div className="surface-card p-5 md:p-6">
          <SectionHeading eyebrow="Calendario" title="Próximos partidos" href="/partidos" />
          <div className="mt-5 space-y-3">
            {data.upcoming.slice(0, 5).map((game) => (
              <GameCard key={game.id} game={game} />
            ))}
          </div>
        </div>
      </section>

      <section className="grid gap-6 xl:grid-cols-[1.1fr_.9fr]">
        <div className="surface-card p-5 md:p-6">
          <SectionHeading eyebrow="Resultados" title="Últimos partidos" href="/partidos" />
          <div className="mt-5 grid gap-3 md:grid-cols-2">
            {data.recent.slice(0, 6).map((game) => (
              <GameCard key={game.id} game={game} />
            ))}
          </div>
        </div>

        <div className="surface-card p-5 md:p-6">
          <SectionHeading eyebrow="Ranking" title="Equipos destacados" href="/equipos" />
          <div className="mt-5 space-y-3">
            {data.featuredTeams.map((team, index) => (
              <Link key={team.id} href="/equipos" className="ranking-row group">
                <span className="rank-number">{String(index + 1).padStart(2, "0")}</span>
                <TeamLogo teamId={team.externalId} abbreviation={team.abbreviation} size={48} />
                <span className="min-w-0 flex-1">
                  <span className="block truncate font-bold group-hover:text-orange-300">{team.name}</span>
                  <span className="text-xs text-slate-500">{team.wins}-{team.losses} · temporada</span>
                </span>
                <span className="text-lg font-black text-orange-400">
                  {((team.winPct ?? 0) * 100).toFixed(1)}%
                </span>
              </Link>
            ))}
          </div>
        </div>
      </section>

      <section className="grid gap-6 xl:grid-cols-3">
        {([
          ["Líderes en puntos", data.leaders.points, "PTS"],
          ["Líderes en rebotes", data.leaders.rebounds, "REB"],
          ["Líderes en asistencias", data.leaders.assists, "AST"],
        ] as const).map(([title, rows, stat]) => (
          <div key={title} className="surface-card p-5 md:p-6">
            <SectionHeading eyebrow="Temporada" title={title} href="/estadisticas" />
            <div className="mt-5 space-y-3">
              {rows.map((row, index) => (
                <Link key={`${row.name}-${index}`} href="/jugadores" className="leader-row group">
                  <PlayerHeadshot playerId={row.externalId} name={row.name} size={52} />
                  <span className="min-w-0 flex-1">
                    <span className="block truncate font-bold group-hover:text-orange-300">{row.name}</span>
                    <span className="text-xs text-slate-500">{row.team}</span>
                  </span>
                  <span className="text-right">
                    <span className="block text-lg font-black">{row.value.toFixed(1)}</span>
                    <span className="text-[10px] font-bold tracking-wider text-slate-500">{stat}</span>
                  </span>
                </Link>
              ))}
            </div>
          </div>
        ))}
      </section>

      <section className="grid gap-6 xl:grid-cols-[1fr_1fr_.8fr]">
        <div className="surface-card p-5 md:p-6">
          <SectionHeading eyebrow="Tendencias" title="Mayor subida" href="/tendencias" />
          <div className="mt-5 space-y-3">
            {data.trends.slice(0, 5).map((trend) => (
              <Link key={`${trend.name}-${trend.team}`} href="/tendencias" className="trend-row group">
                <PlayerHeadshot playerId={trend.externalId} name={trend.name} size={48} />
                <span className="min-w-0 flex-1">
                  <span className="block truncate font-bold group-hover:text-orange-300">{trend.name}</span>
                  <span className="text-xs text-slate-500">{trend.previousAverage.toFixed(1)} → {trend.recentAverage.toFixed(1)} PTS</span>
                </span>
                <span className="font-black text-emerald-400">+{trend.change.toFixed(1)}</span>
              </Link>
            ))}
          </div>
        </div>

        <div className="surface-card p-5 md:p-6">
          <SectionHeading eyebrow="Sistema" title="Estado de ingestas" />
          <div className="mt-5 space-y-3">
            {data.ingestions.slice(0, 5).map((log) => (
              <div key={`${log.dataset}-${log.started_at}`} className="ingestion-row">
                <span className={`status-dot ${log.status === "success" ? "is-success" : "is-warning"}`} />
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-sm font-bold">{log.dataset}</span>
                  <span className="text-xs text-slate-500">{log.records_upserted}/{log.records_processed} registros</span>
                </span>
                <span className="text-xs font-bold uppercase text-slate-400">{log.status}</span>
              </div>
            ))}
          </div>
        </div>

        <div className="surface-card p-5 md:p-6">
          <SectionHeading eyebrow="Cobertura" title="Datos disponibles" />
          <div className="mt-5 grid grid-cols-2 gap-3">
            {[
              [data.counts.finishedGames, "Finalizados"],
              [data.counts.scheduledGames, "Programados"],
              [data.counts.liveGames, "En vivo"],
              [data.counts.playerGameStats, "Estadísticas"],
            ].map(([value, label]) => (
              <div key={String(label)} className="coverage-card">
                <p className="text-xl font-black">{Number(value).toLocaleString("es-PE")}</p>
                <p className="mt-1 text-[10px] uppercase tracking-wider text-slate-500">{label}</p>
              </div>
            ))}
          </div>
        </div>
      </section>

      <section className="surface-card p-5 md:p-6">
        <SectionHeading eyebrow="Accesos" title="Explora la plataforma" />
        <div className="mt-5 grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
          {[
            ["Partidos", "/partidos", "Calendario, resultados y marcadores"],
            ["Jugadores", "/jugadores", "Perfiles, filtros y rendimiento"],
            ["Equipos", "/equipos", "Plantillas y estadísticas"],
            ["Tendencias", "/tendencias", "Cambios recientes de rendimiento"],
          ].map(([label, href, description]) => (
            <Link key={href} href={href} className="explore-card">
              <span className="text-sm font-black">{label}</span>
              <span className="mt-1 block text-xs leading-5 text-slate-500">{description}</span>
              <span className="mt-3 inline-block text-xs font-bold text-orange-400">Abrir →</span>
            </Link>
          ))}
        </div>
      </section>
    </div>
  );
}
