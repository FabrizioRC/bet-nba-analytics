BET NBA Analytics es una aplicación Next.js con App Router.

## Fuente pública para Claude

El proyecto existe para alimentar a Claude con toda la información posible de la jornada. Hay dos
formas de leerla, con el **mismo esquema (schema_version 2.0)**:

- **En vivo** (recomendado): `GET /api/datos` (JSON) y `GET /api/resumen` (texto). Se generan en
  el momento desde Supabase y la página `/datos` los muestra.
- **Archivo público** (respaldo y para herramientas que solo leen GitHub):
  - https://raw.githubusercontent.com/FabrizioRC/bet-nba-analytics/main/public/datos.json
  - https://raw.githubusercontent.com/FabrizioRC/bet-nba-analytics/main/public/resumen.txt
  - https://raw.githubusercontent.com/FabrizioRC/bet-nba-analytics/main/public/jugadores_perfil.json
    (perfil de nba_api: posición, altura, peso, dorsal, college, país, draft)

Contenido de `datos.json`:

- `games`: partidos de la jornada con hora UTC, estado, marcador y `context` (spread con equipo favorito,
  total, moneyline, back-to-back y fuente de cuotas ESPN).
- `injuries`: último reporte público de lesiones/disponibilidad por jugador (ESPN), en español.
  Solo incluye jugadores con reporte real; los jugadores sin reporte no se presentan como disponibles.
- `players`: jugadores activos; los que juegan la jornada van primero. Cada uno con disponibilidad,
  temporada (promedios), últimos 5/10/15 y `last_15_games`: partido a partido con fecha, rival,
  localía, resultado, titularidad, minutos, PTS, REB, AST, STL, BLK, TOV y combinados PRA/PR/PA/RA.
  Los partidos sin jugar (DNP) salen marcados con `did_not_play: true`.
- `teams`: los 30 equipos con clasificación y últimos 15 resultados.
- `warnings`: avisos explícitos cuando algo no está disponible.

### Flujo diario (GitHub Actions)

El workflow `Actualizar datos NBA` (.github/workflows/actualizar-datos-nba.yml) corre dos veces al día
(10:00 UTC y 21:30 UTC) y se puede lanzar a mano:

1. ingesta en Supabase: partidos (`scheduleleaguev2`), jugadores, estadísticas por partido
   (`BoxScoreTraditionalV3`, con titularidad real), estadísticas de temporada y lesiones (ESPN);
2. genera `public/datos.json`, `public/resumen.txt` y `public/jugadores_perfil.json` con datos reales;
3. valida la salida y hace commit/push para que la fuente cruda de GitHub queda al día.

### Lesiones intradiarias (GitHub Actions)

El workflow `Actualizar lesiones intradiario` (.github/workflows/actualizar-lesiones-intradiario.yml)
refresca solo lesiones/disponibilidad (ESPN) en la ventana pre-partido: 18:00, 21:00, 00:00 y
02:30 UTC (4 ejecuciones/día). Comparte el grupo de concurrencia `actualizar-datos-nba` con el
workflow diario para no escribir a la vez en `injury_snapshots`. Detalles del mapeo de estados,
frescura y campos del MCP en [docs/INGESTION_INJURIES.md](docs/INGESTION_INJURIES.md).

Secretos necesarios en GitHub (Settings → Secrets and variables → Actions):

- `NEXT_PUBLIC_SUPABASE_URL`: URL del proyecto Supabase.
- `SUPABASE_SERVICE_ROLE_KEY`: clave de servicio (solo backend).

El workflow no necesita secretos para ESPN ni para `nba_api` (ambas APIs son públicas).

### Generación manual

```powershell
.\\.venv\\Scripts\\python.exe scripts\\generar_datos_nba.py --dry-run
.\\.venv\\Scripts\\python.exe scripts\\generar_datos_nba.py
.\\.venv\\Scripts\\python.exe scripts\\backfill_starters.py --season 2026-27   # rellena titularidad histórica
.\\.venv\\Scripts\\python.exe -m unittest discover -s tests
```

La jornada se calcula en hora del Este (un partido nocturno del 25 cae en UTC el 26). Si hoy ya no
quedan partidos por jugar, el generador toma automáticamente la próxima jornada y lo indica en
`warnings`.

## Getting Started

First, run the development server:

```bash
npm run dev
# or
yarn dev
# or
pnpm dev
# or
bun dev
```

Open [http://localhost:3000](http://localhost:3000) with your browser to see the result.

Para probar el generador localmente:

```bash
python -m pip install -r requirements.txt
python scripts/generar_datos_nba.py
```

## Ingesta real de jugadores

La ingesta de jugadores NBA utiliza `nba_api` (`CommonAllPlayers` + catálogo
estático) y Supabase mediante una clave `service_role` exclusiva del backend.
Si `stats.nba.com` no responde en GitHub Actions, usa los rosters públicos de
ESPN como respaldo conservando los ~5.200 jugadores históricos y sus IDs NBA.
Consulta [docs/INGESTION_PLAYERS.md](docs/INGESTION_PLAYERS.md) para instalar,
verificar y ejecutar el proceso.

## Ingesta real de partidos

La ingesta de partidos utiliza el endpoint oficial `scheduleleaguev2` de
NBA Stats, con `cdn.nba.com` como respaldo oficial y el scoreboard público de
ESPN como respaldo alternativo cuando ambas fuentes oficiales están bloqueadas
en GitHub Actions. Consulta [docs/INGESTION_GAMES.md](docs/INGESTION_GAMES.md).

## Ingesta de estadísticas individuales

La ingesta de estadísticas por jugador y partido utiliza
`BoxScoreTraditionalV3`. Consulta
[docs/INGESTION_PLAYER_GAME_STATS.md](docs/INGESTION_PLAYER_GAME_STATS.md).

## Ingesta de estadísticas de temporada

La ingesta de estadísticas acumuladas y promedios por jugador utiliza
`LeagueDashPlayerStats`. Consulta
[docs/INGESTION_PLAYER_SEASON_STATS.md](docs/INGESTION_PLAYER_SEASON_STATS.md).
