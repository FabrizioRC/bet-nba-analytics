# Ingesta real de jugadores NBA

Este proceso descarga jugadores desde `nba_api` y sincroniza `public.players`
en Supabase mediante UPSERT por `external_id`.

## Fuente utilizada

Se utiliza `nba_api.stats.static.players`:

- `get_players()` obtiene el catálogo histórico completo incluido por
  `nba_api`.

Para el equipo actual se consulta `CommonAllPlayers` de la temporada actual.
El catálogo estático aporta el historial completo y `CommonAllPlayers`
aporta los jugadores activos, su estado y su `TEAM_ID` externo.

### Reintentos y resiliencia

`stats.nba.com` puede quedar colgado en runners de GitHub Actions y provocar
`Read timed out`. La petición usa timeouts explícitos (conexión 15 s y lectura
45 s) y hasta 3 intentos con backoff exponencial mediante `retry`.

### Fuente de respaldo alternativa: rosters públicos de ESPN

Si `CommonAllPlayers` agota los reintentos (por ejemplo, `Read timed out`),
se usan los rosters públicos de ESPN, accesibles desde GitHub Actions sin
claves:

- `https://site.api.espn.com/apis/site/v2/sports/basketball/nba/teams`
- `https://site.api.espn.com/apis/site/v2/sports/basketball/nba/teams/{id}/roster`

ESPN publica un roster por cada uno de los 30 equipos (~530 jugadores) con
nombre, equipo, posición, altura y peso. La descarga de los 30 rosters se
hace en paralelo con una sesión `requests` por petición, timeout de 15 s de
conexión y 25 s de lectura, y hasta 4 intentos con backoff. Si un roster falla
tras los reintentos concurrentes, se reintenta secuencialmente; si finalmente
ningún roster se puede descargar, o el total de jugadores activos es inferior
a un mínimo razonable (300), el proceso falla en lugar de escribir un
catálogo parcial.

ESPN **no publica el `personId` oficial de NBA**, así que el emparejamiento se
hace de forma verificable por nombre normalizado contra los IDs ya conocidos
(catálogo estático de `nba_api` más las filas existentes en Supabase):

1. coincidencia exacta única de nombre normalizado (sin acentos, minúsculas,
sin puntuación, conservando sufijos `Jr.`/`II`/`III`);
2. si no hay coincidencia exacta, coincidencia única sin sufijo
(p. ej. `Bobby Portis` → `Bobby Portis Jr.`);
3. si varias filas comparten nombre, solo se acepta cuando entre los
candidatos hay exactamente un jugador actualmente activo en Supabase.

Si ningún paso produce un único candidato, el atleta se omite y el error queda
registrado; nunca se inventa ni reasigna un `external_id`. Se conserva el
catálogo histórico completo (los ~5.200 jugadores existentes, incluidos los
IDs que solo estén en Supabase) y los nombres existentes con sus diacríticos;
ESPN solo actualiza el estado activo/inactivo y el equipo actual. Si ESPN
reconociera menos de la mitad de los activos previos, se aborta para no
desactivar jugadores por una respuesta incompleta.

La fuente primaria (`CommonAllPlayers` + catálogo estático) no proporciona
posición, altura, peso, número de camiseta ni otros datos de perfil. El proceso
no inventa esos valores y deja esas columnas sin modificar. Aunque los rosters
de ESPN sí traen posición, altura y peso reales, el fallback los descarta a
propósito y solo actualiza estado activo/inactivo y equipo, para mantener el
mismo contrato de datos que la fuente primaria.

## Configuración de seguridad

El archivo `.env.local` está ignorado por Git. Añade:

```dotenv
SUPABASE_SERVICE_ROLE_KEY=tu-clave-service-role
```

No uses `NEXT_PUBLIC_SUPABASE_SERVICE_ROLE_KEY`. No copies la clave
`service_role` al frontend ni al repositorio.

La URL puede continuar usando `NEXT_PUBLIC_SUPABASE_URL`. Para una ejecución
backend más explícita, también puedes definir `SUPABASE_URL`.

## Instalar en Windows

Desde PowerShell, en la raíz del proyecto:

```powershell
& "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe" -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Comandos

Comprobación de conexión y fuente, sin escribir:

```powershell
.\.venv\Scripts\python.exe scripts\ingest_players.py --check-only
```

Validación completa de jugadores y correspondencia de equipos, sin escribir:

```powershell
.\.venv\Scripts\python.exe scripts\ingest_players.py --dry-run
```

Ingesta real:

```powershell
.\.venv\Scripts\python.exe scripts\ingest_players.py
```

La ingesta real requiere `SUPABASE_SERVICE_ROLE_KEY`. Usa lotes de 100
jugadores, reintenta tres veces las operaciones de Supabase y registra el
resultado en `ingestion_logs`.

## Esquema esperado

El proceso adapta la ingesta al esquema real:

- `players.external_id`: identificador único de `nba_api`.
- `players.full_name`, `first_name`, `last_name`.
- `players.team_id`: UUID interno obtenido mediante
  `teams.external_id`.
- `players.is_active`: activo/inactivo según `nba_api`.
- `players.source_updated_at` y `players.updated_at`.

No utiliza `current_team_id`, `name`, `jersey_number` ni `active`.

## Resultado

El proceso registra:

- fuente `stats.nba.com` (primaria) o `espn` (respaldo);
- trabajo `players`;
- fechas de inicio y finalización;
- jugadores procesados;
- registros insertados o actualizados;
- registros con error;
- estado `success`, `partial` o `failed`;
- ejemplos de error y conteos activos/inactivos.
