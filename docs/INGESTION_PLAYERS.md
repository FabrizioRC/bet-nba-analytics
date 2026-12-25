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

La fuente no proporciona posición, altura, peso, número de camiseta ni otros
datos de perfil. El proceso no inventa esos valores y deja esas columnas sin
modificar.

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

- fuente `nba_api`;
- trabajo `players`;
- fechas de inicio y finalización;
- jugadores procesados;
- registros insertados o actualizados;
- registros con error;
- estado `success`, `partial` o `failed`;
- ejemplos de error y conteos activos/inactivos.
