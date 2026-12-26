# Ingesta de estadísticas individuales por partido

Este proceso descarga box scores reales desde `nba_api` y sincroniza
`public.player_game_stats` mediante UPSERT por `(game_id, player_id)`.

## Fuente

Se utiliza `BoxScoreTraditionalV3` de `nba_api` como fuente primaria. Si
`stats.nba.com` falla o se cuelga (típico en GitHub Actions), se usa como
respaldo el **boxscore público de ESPN** (`site.api.espn.com/.../summary`),
que expone MIN, PTS, REB, AST, STL, BLK, TOV, OREB, DREB, FG/3PT/FT, PF, +/–,
titularidad (`starter`) y DNP. Los atletas ESPN se emparejan por nombre
normalizado con `players` de Supabase y se convierten al mismo formato interno,
para pasar por la misma validación. Un atleta que no se pueda emparejar se
omite (nunca se inventa un `personId`).

### Ingesta incremental

Por defecto solo se procesan los **partidos finalizados de la temporada
vigente que aún no tienen filas** en `player_game_stats` (se detectan leyendo
los `game_id` existentes de la temporada). Los partidos ya almacenados no se
vuelven a descargar. `--game-id` fuerza el reproceso de un partido concreto.

Cuando la fuente primaria falla repetidamente en una ejecución, un *circuit
breaker* pasa el resto de partidos directamente a ESPN (evita perder un
timeout por partido). Los boxscores se procesan con un número moderado de
hilos (`ESPN_MAX_WORKERS`).

Los datos se relacionan con:

- `games.id` mediante `games.external_id`;
- `players.id` mediante `players.external_id`;
- `teams.id` mediante `teams.external_id`.

## Esquema real

El proceso usa exclusivamente las columnas reales de `player_game_stats`:

- `game_id`, `player_id`, `team_id`, `season`;
- `started`, `did_not_play`;
- `minutes`, `points`, `rebounds`, `assists`;
- `steals`, `blocks`, `turnovers`;
- `field_goals_made`, `field_goals_attempted`;
- `free_throws_made`, `free_throws_attempted`;
- `offensive_rebounds`, `defensive_rebounds`;
- `raw_payload`, `source_updated_at`, `updated_at`.

La tabla real no tiene columnas dedicadas para faltas personales,
porcentaje de tiro de campo ni porcentaje de tiros libres. Esos valores
se conservan dentro de `raw_payload` sin modificar el esquema.

El campo `started` no está disponible en `BoxScoreTraditionalV3`, por lo que
se conserva el valor predeterminado de la tabla. No se inventa titularidad.
En el respaldo ESPN sí se usa `starter` explícito cuando está presente.

## Estados y partidos

Solo se procesan partidos cuya fila en `games` tenga `status = finished`.
La fuente puede devolver estadísticas de partidos históricos; el proceso
permite seleccionar:

- una temporada concreta;
- todas las temporadas con `--season all`;
- un partido exacto con `--game-id`.

## Configuración

El archivo `.env.local` debe contener:

```dotenv
SUPABASE_SERVICE_ROLE_KEY=tu-clave-service-role
```

La clave privada debe permanecer fuera del frontend.

## Comandos

Comprobación de conexión y fuente:

```powershell
.\.venv\Scripts\python.exe scripts\ingest_player_game_stats.py --check-only --season 2026-27
```

Dry-run de un partido:

```powershell
.\.venv\Scripts\python.exe scripts\ingest_player_game_stats.py --dry-run --season 2026-27 --limit 1
```

Ingesta de la temporada actual:

```powershell
.\.venv\Scripts\python.exe scripts\ingest_player_game_stats.py --season 2026-27
```

Histórico completo:

```powershell
.\.venv\Scripts\python.exe scripts\ingest_player_game_stats.py --season all
```

Un partido específico:

```powershell
.\.venv\Scripts\python.exe scripts\ingest_player_game_stats.py --game-id 0022600001
```

## Resultado

Cada ejecución registra en `ingestion_logs`:

- fuente `nba_api`;
- dataset `player_game_stats`;
- trabajo `player_game_stats`;
- temporada o `all`;
- partidos seleccionados;
- filas fuente;
- registros upserted;
- errores;
- estado `success`, `partial` o `failed`.

Los jugadores que aparecen en un box score pero no existen en `players`
se omiten explícitamente, sin crear jugadores ficticios. Esa cantidad se
registra en `metadata.skipped_missing_players`.

## Resultado real para 2026-27

La ejecución completa verificada produjo:

- 504 partidos finalizados seleccionados;
- 14.188 filas fuente;
- 14.026 estadísticas guardadas;
- 162 filas omitidas porque el jugador no existe en `players`;
- 0 filas fallidas;
- 0 pares duplicados `(game_id, player_id)`;
- 0 partidos, jugadores o equipos inválidos;
- 0 estadísticas asociadas a partidos no finalizados;
- estado final `success`.

Las faltas personales, porcentajes de tiro de campo y porcentajes de tiros
libres se conservaron en `raw_payload`, porque la tabla real no tiene
columnas dedicadas para esos datos.
