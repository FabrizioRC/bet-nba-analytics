# Ingesta real de jugadores NBA

Este proceso descarga jugadores desde `nba_api` y sincroniza `public.players`
en Supabase mediante UPSERT por `external_id`.

## Fuente utilizada

La fuente es `nba_api.stats.static.players` (solo como índice de nombres/IDs)
y los **rosters públicos de ESPN** de los 30 equipos actuales (fuente principal,
porque `stats.nba.com` se cuelga en GitHub Actions). `CommonAllPlayers` de
`stats.nba.com` queda como respaldo si ESPN falla.

### Solo jugadores activos actuales

La ingesta procesa **únicamente los ~530 jugadores activos** que aparecen en
los rosters ESPN de los 30 equipos: no se descarga ni se reprocesa el catálogo
histórico completo (5.200+ jugadores). Los jugadores históricos permanecen en
`players` con `is_active=false` y no se borran; los que estaban activos y ya no
aparecen en ningún roster se marcan `is_active=false` y se les quita el equipo
(`deactivate_stale_active_players`). También se guarda la posición real de
ESPN en `players.position`.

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
