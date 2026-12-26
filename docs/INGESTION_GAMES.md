# Ingesta real de partidos NBA

Este proceso descarga partidos desde el endpoint oficial `scheduleleaguev2`
de NBA Stats, mediante `NBAStatsHTTP` incluido en `nba_api`, y sincroniza
`public.games` mediante UPSERT por `external_id`.

## Fuente utilizada

La fuente primaria es `nba_api.stats.library.http.NBAStatsHTTP` con el endpoint
`scheduleleaguev2`.

### Ingesta incremental y temporada vigente

El calendario se sincroniza de forma **incremental** por defecto (`--full`
realiza la carga completa):

- solo se procesan partidos de la **temporada vigente** de temporada regular,
  playoffs y Cup (`002`/`004`/`006`). Pretemporada (`001`) y All-Star (`003`)
  se excluyen;
- si la fuente primaria no responde y se usa ESPN, solo se descargan los días
  que pueden haber cambiado: la ventana reciente (`RECENT_WINDOW_DAYS`) y los
  días de partidos pasados no terminados; los partidos futuros ya programados y
  los días ya finalizados no se re-descargas.

### Reintentos y resiliencia

`stats.nba.com` puede quedar colgado en runners de GitHub Actions y provocar
`Read timed out`. Por eso la petición usa:

- timeouts explícitos de conexión (15 s) y lectura (30 s);
- hasta 5 intentos con backoff exponencial acotado (2, 4, 8 y 16 s);
- una sesión `requests` propia y limpia por ejecución, cerrada al finalizar;
- sin reintento ante errores 4xx de cliente; sí ante timeouts, cortes de
  conexión, 429 y 5xx.

### Fuente de respaldo: CDN oficial de NBA

Si `stats.nba.com` agota los reintentos, se descarga el calendario de
`cdn.nba.com` en formato `scheduleLeagueV2`:

- `https://cdn.nba.com/static/json/staticData/scheduleLeagueV2_1.json`
- `https://cdn.nba.com/static/json/staticData/scheduleLeagueV2.json`

Ambos son JSON oficiales de la NBA con la misma estructura `leagueSchedule`.
El respaldo se valida exactamente igual que la fuente primaria (temporada,
`gameId`, equipos NBA, fechas UTC, estados y puntuaciones) y pasa por el mismo
UPSERT por `external_id`, por lo que no genera duplicados.

Se comprobó que para la temporada 2026-27 ambas fuentes devuelven los mismos
1.298 partidos con los mismos `gameId`, fechas UTC, equipos, estados y
resultados.

### Fuente de respaldo alternativa: ESPN (scoreboard público)

En runners de GitHub Actions se observaron dos bloqueos simultáneos:
`stats.nba.com` responde `Read timed out` y `cdn.nba.com` devuelve
`403 Forbidden`. Por eso, si el CDN oficial también falla, el proceso usa el
scoreboard público de ESPN, que es accesible desde GitHub Actions y no requiere
claves:

- `https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard`

El endpoint acepta un solo día (`YYYYMMDD`): una petición por día. La respuesta
de cualquier día de la temporada incluye `leagues[0].calendar` con todos los
días del calendario, de modo que el proceso primero obtiene el calendario y
luego descarga en paralelo los días con partidos (hilo por día, con sesión de
`requests` propia, reintentos con backoff y timeout). El calendario cubre
pretemporada, fase regular y playoffs.

De cada evento se extraen `id`, `date`, los dos competidores (`homeAway`
`home`/`away`), su `team.abbreviation` y `score`, y el estado
(`competitions[0].status.type`: `state`/`name`). Los equipos se traducen de la
abreviatura de ESPN a la abreviatura NBA/Supabase (`GS`→`GSW`, `NY`→`NYK`,
`SA`→`SAS`, `NO`/`NOR`→`NOP`, `UTAH`→`UTA`, `PHO`→`PHX`, `WSH`→`WAS`,
`BKL`→`BKN`) y de ahí al `teamId` oficial de NBA. Un equipo que no sea una de
las 30 franquicias (por ejemplo `LON`, London Lions en un partido de
pretemporada) se omite con la misma regla `NON_NBA_TEAM` que las otras fuentes.

Estados ESPN → esquema de Supabase:

- `pre` / `STATUS_SCHEDULED` → `scheduled`;
- `in` / `STATUS_IN_PROGRESS` → `in_progress` (si aún no hay marcador se trata
  como `scheduled`, sin resultado inventado);
- `post` / `STATUS_FINAL` → `finished`;
- `STATUS_POSTPONED` → `postponed`;
- `STATUS_CANCELED` → `cancelled`.

Los eventos convertidos pasan exactamente por `validate_game` y
`build_game_rows`, por lo que se validan equipos, fecha, estado, puntuaciones y
unicidad de IDs igual que con `nba_api`.

#### IDs únicos sin duplicar partidos existentes

ESPN no publica el `gameId` oficial de NBA. Para no degradar el esquema ni
romper `player_game_stats` (que referencia `games.id` y usa el `external_id`
de NBA), antes de convertir se leen los partidos de la temporada ya guardados
en Supabase y se emparejan por pareja de equipos (visitante/local) y hora UTC:

- primero con hora exacta;
- si no hay coincidencia exacta, con la misma pareja de equipos y hasta 4 horas
de diferencia (inicios retrasados o pequeñas diferencias entre fuentes);
- si la coincidencia es ambigua (más de un partido posible) no se adivina.

Cuando hay coincidencia se conserva el `external_id` de NBA de la fila
existente y el UPSERT actualiza estado/marcador en lugar de insertar. Un evento
que no existe en Supabase recibe un `external_id` estable con prefijo propio
`ESPN-<eventId>`, único y sin colisión con los IDs numéricos de NBA. Si algún
día del calendario no se puede descargar ni siquiera tras reintentos, la fuente
ESPN falla con error (no devuelve un calendario parcial).

Si las tres fuentes (`stats.nba.com`, `cdn.nba.com` y ESPN) fallan, el proceso
termina con error y registra el `ingestion_logs` con estado `failed`; nunca
omite partidos en silencio.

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
- `metadata.source` con el origen real usado (`stats.nba.com`, `cdn.nba.com` o
  `espn`);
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
