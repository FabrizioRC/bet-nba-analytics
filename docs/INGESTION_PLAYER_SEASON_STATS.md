# Ingesta de estadísticas de temporada por jugador

Este proceso descarga estadísticas reales de `nba_api` y sincroniza
`public.player_season_stats` mediante UPSERT por:

```text
(player_id, season, season_type, team_id)
```

## Fuente

Se utiliza `LeagueDashPlayerStats` de `nba_api` en dos modos:

- `Totals`: totales de temporada;
- `PerGame`: promedios por partido.

Si `stats.nba.com` no responde (típico en GitHub Actions) y el tipo es
`Regular Season`, se recalcula todo desde los datos reales ya almacenados en
`player_game_stats` de la temporada vigente: solo partidos finalizados de
temporada regular, solo jugadores activos y sin inventar valores. Los totales
son la suma de los partidos jugados y los promedios son total/GP. El campo
`metadata.source` del `ingestion_logs` indica `stats.nba.com` o
`player_game_stats`.

La fuente proporciona:

- partidos jugados;
- minutos totales y promedio;
- puntos totales y promedio;
- rebotes totales y promedio;
- rebotes ofensivos y defensivos;
- asistencias;
- robos;
- bloqueos;
- pérdidas;
- faltas personales;
- tiros de campo, triples y tiros libres;
- porcentajes de tiro;
- plus/minus.

La fuente no proporciona partidos como titular (`GS`) en este endpoint.
`games_started` se deja vacío en lugar de inventar el valor.

## Esquema

La tabla real ya contiene los campos principales. Esta migración añade
únicamente los campos faltantes necesarios para OREB, DREB, PF, plus/minus
y el payload fuente:

- `offensive_rebounds_total`;
- `offensive_rebounds_per_game`;
- `defensive_rebounds_total`;
- `defensive_rebounds_per_game`;
- `personal_fouls_total`;
- `personal_fouls_per_game`;
- `plus_minus_total`;
- `plus_minus_per_game`;
- `raw_payload`.

También crea un índice único exacto para permitir el UPSERT por
`player_id`, `season`, `season_type` y `team_id`.

Ejecuta primero:

```text
supabase/migrations/20261223180234_player_season_stats_extension.sql
```

en el SQL Editor de Supabase.

## Configuración

`.env.local` debe contener la clave privada backend:

```dotenv
SUPABASE_SERVICE_ROLE_KEY=tu-clave-service-role
```

No uses una variable `NEXT_PUBLIC` para la clave privada.

## Comandos

Comprobación de conexión y fuente:

```powershell
.\.venv\Scripts\python.exe scripts\ingest_player_season_stats.py --check-only --season 2026-27
```

Dry-run:

```powershell
.\.venv\Scripts\python.exe scripts\ingest_player_season_stats.py --dry-run --season 2026-27
```

Ingesta real:

```powershell
.\.venv\Scripts\python.exe scripts\ingest_player_season_stats.py --season 2026-27
```

Temporada histórica:

```powershell
.\.venv\Scripts\python.exe scripts\ingest_player_season_stats.py --season 2025-26
```

Tipo de temporada:

```powershell
.\.venv\Scripts\python.exe scripts\ingest_player_season_stats.py --season 2026-27 --season-type "Playoffs"
```

## Resultado

Cada ejecución registra en `ingestion_logs`:

- fuente `nba_api`;
- dataset `player_season_stats`;
- temporada;
- tipo de temporada;
- registros procesados;
- registros upserted;
- fallidos;
- estado;
- conteos de jugadores/equipos;
- filas omitidas sin equipo único.

## Resultado real 2026-27

La ejecución completa y la segunda ejecución idempotente verificaron:

- 501 jugadores/temporada procesados;
- 501 registros insertados o actualizados;
- 501 filas presentes en `player_season_stats`;
- 0 duplicados por `(player_id, season, season_type, team_id)`;
- 0 jugadores inválidos;
- 0 equipos inválidos;
- 501 filas para `2026-27`, tipo `Regular Season`;
- 501 registros con GP, MIN, PTS, REB, AST, STL, BLK, TOV;
- 501 registros con OREB, DREB, PF y plus/minus;
- último `ingestion_logs` con estado `success`.
