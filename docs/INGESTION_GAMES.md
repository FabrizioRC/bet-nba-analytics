# Ingesta real de partidos NBA

Este proceso descarga partidos desde el endpoint oficial `scheduleleaguev2`
de NBA Stats, mediante `NBAStatsHTTP` incluido en `nba_api`, y sincroniza
`public.games` mediante UPSERT por `external_id`.

## Fuente utilizada

La fuente es `nba_api.stats.library.http.NBAStatsHTTP` con el endpoint
`scheduleleaguev2`.

Para una temporada, el endpoint devuelve:

- calendario completo;
- partidos históricos/finalizados;
- partidos programados;
- partidos en curso cuando el endpoint los reporta;
- identificador externo `gameId`;
- fecha y hora UTC;
- equipos local y visitante;
- puntuaciones disponibles;
- estado `gameStatus`.

La temporada predeterminada es la temporada actual calculada por el
proyecto. La temporada 2026-27 puede especificarse explícitamente.

## Estados

El proceso convierte el estado de NBA Stats al esquema de Supabase:

- `gameStatus = 1` → `scheduled`;
- `gameStatus = 2` → `in_progress`;
- `gameStatus = 3` → `finished`;
- texto de aplazamiento → `postponed`;
- texto de cancelación → `cancelled`.

Los partidos programados no reciben puntuaciones ficticias. Las puntuaciones
se almacenan únicamente cuando la fuente las proporciona para partidos en
curso o finalizados.

## Configuración de seguridad

El archivo `.env.local` está ignorado por Git. Para la ingesta real agrega:

```dotenv
SUPABASE_SERVICE_ROLE_KEY=tu-clave-service-role
```

No uses `NEXT_PUBLIC_SUPABASE_SERVICE_ROLE_KEY`. La clave privada solo debe
existir en el proceso backend de Python.

## Instalar

Desde PowerShell, en la raíz del proyecto:

```powershell
& "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe" -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Comandos

Comprobación de conexión y fuente, sin escribir:

```powershell
.\.venv\Scripts\python.exe scripts\ingest_games.py --check-only --season 2026-27
```

Validación completa y correspondencia de equipos, sin escribir:

```powershell
.\.venv\Scripts\python.exe scripts\ingest_games.py --dry-run --season 2026-27
```

Ingesta real:

```powershell
.\.venv\Scripts\python.exe scripts\ingest_games.py --season 2026-27
```

Si se omite `--season`, se usa la temporada actual calculada por el sistema.

## Esquema esperado

El proceso utiliza:

- `games.external_id`: identificador único `gameId`;
- `games.season`;
- `games.game_date`;
- `games.start_time_utc`;
- `games.status`;
- `games.away_team_id` y `games.home_team_id`;
- `games.away_score` y `games.home_score`;
- `games.source_updated_at` y `games.updated_at`.

Los UUID internos se obtienen relacionando `teamId` de NBA Stats con
`teams.external_id`.

## Resultado

Cada ejecución registra en `ingestion_logs`:

- fuente `nba_api`;
- dataset `games`;
- trabajo `games`;
- temporada;
- jugadores no aplica;
- cantidad procesada;
- cantidad insertada o actualizada;
- errores;
- estado `success`, `partial` o `failed`;
- conteos por estado;
- partidos omitidos por no pertenecer a las 30 franquicias NBA.

## Resultado real para 2026-27

La verificación realizada produjo:

- 1.298 partidos reportados por la fuente;
- 1.297 partidos almacenados;
- 504 partidos finalizados;
- 793 partidos programados;
- 0 partidos en curso;
- 1 partido exhibición omitido porque usa el equipo no NBA London Lions;
- 0 duplicados por `external_id`;
- 0 relaciones de equipo inválidas;
- última ejecución registrada con estado `success`.
