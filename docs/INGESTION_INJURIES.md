# Ingesta de lesiones y disponibilidad

Sistema de reportes de lesión usado por el MCP (`get_injuries`) y por la fuente pública.

## Fuente y frecuencia

- **Fuente**: ESPN `site.api.espn.com/apis/site/v2/sports/basketball/nba/injuries`
  (JSON público, sin clave). Es la misma familia de endpoints que usa `ingest_games.py`.
- **Script**: `scripts/ingest_injury_snapshots.py`.
- **Frecuencia**: dentro del workflow diario (`actualizar-datos-nba.yml`, 10:00 y
  21:30 UTC) + workflow intradiario `actualizar-lesiones-intradiario.yml`
  (18:00, 21:00, 00:00 y 02:30 UTC). Todos comparten el grupo de concurrencia
  `actualizar-datos-nba` para no escribir a la vez en `injury_snapshots`.

## Estados

- `status`: estado **original de ESPN**, sin reescribir (`Out`, `Day-To-Day`,
  `Unknown` si no hay reporte). ESPN nunca emite `Questionable`/`Doubtful`/
  `Probable` como `status`; la graduación vive en `details.fantasyStatus`
  (`OUT`/`GTD`/`OFS`) y en el texto (`shortComment`/`longComment`).
- `designation`: categoría **derivada** (misma regla en Python y en
  `src/lib/injury-availability.ts`), prioridad:
  1. texto con `Doubtful` / `Probable` / `Questionable` (la más grave primero);
  2. `fantasyStatus == GTD` → `Day-To-Day`;
  3. `fantasyStatus == OUT` → `Out`;
  4. texto `day-to-day`/`game-time decision` → `Day-To-Day`;
  5. texto `ruled out`/`will miss`... → `Out`;
  6. `status` ESPN `Out`/`Day-To-Day`/`Available`;
  7. sin evidencia → `Unknown` (nunca se inventa estado).
- Contradicción típica (Jalen Duren): `status=Out`, `fantasyStatus=GTD`, texto
  "is questionable for Wednesday's game" → se conserva `status=Out` y
  `designation=Questionable`. `raw_payload` guarda la fila ESPN intacta y
  `raw_payload.derived` con la derivación.

## Jugadores sin reporte

`build_rows` recorre todos los jugadores activos. Si ESPN no los incluye:
`status=Unknown`, `designation=Unknown`, `reason=null`, `source_url=null`,
`raw_payload={"derived":{"reported":false,...}}`. **`Available` nunca se asigna
por defecto**; solo si ESPN lo reporta explícitamente (`Available`/`Active`).

## Fechas y frescura

- `snapshot_at` = `report.timestamp` de ESPN → hora de **sincronización**.
- `note_published_at` = `raw_payload.date` → fecha de **publicación de la nota**.
- `note_age_hours`, `freshness` (`vigente`/`desactualizada`/`no_verificable`),
  `reliability` (`confirmado`/`incierto`/`desactualizado`) y `stale` se calculan
  con `feed_quality.assess_injury_note` (misma lógica que `src/lib/injury-assessment.ts`).
  - Nota de más de 7 días (o 30 si es de largo plazo) → `desactualizada`.
  - Texto que refiere a otro día de la semana → `referencia_a_otro_dia` → `desactualizada`.
  - Sin fecha de nota → `no_verificable` (nunca `confirmado`).

## `get_injuries` (MCP)

- Mantiene `player_id`, `name`, `team`, `status`, `designation`, `reason`,
  `source`, `source_url` y `updated_at` (= `snapshot_at`, sincronización).
- Añade: `reported`, `note_published_at`, `note_age_hours`, `fantasy_status`,
  `injury_type`, `return_date`, `freshness`, `reliability`, `stale`.
- Por defecto devuelve solo `reported=true` (sin el relleno de jugadores sin
  reporte). `include_unreported=true` añade los `Unknown`.

## Historial

`injury_snapshots` es append-only por `snapshot_at`; el upsert usa la clave
única `(player_id, snapshot_at, source)`. No hay deletes ni migraciones.

## Fuente complementaria: NBA Official Injury Report

- **Fuente**: PDF oficial `https://ak-static.cms.nba.com/referee/injury/Injury-Report_YYYY-MM-DD_HH_MM{AM,PM}.pdf`
  (público, sin clave). Se descubre el reporte más reciente por fecha vía HEAD
  (`Last-Modified`).
- **Script**: `scripts/ingest_nba_official_injuries.py` (y lectores puros
  `scripts/nba_injury_report.py` + `scripts/injury_sources.py`).
- **Dónde escribe**: misma tabla `injury_snapshots`, `source = "nba_official"`.
  - `snapshot_at` = hora real de publicación del reporte (PDF + `Last-Modified`).
  - `status/designation` = estado oficial tal cual (`Available`, `Out`,
    `Questionable`, `Probable`, `Doubtful`).
  - `raw_payload` = `report` (fecha/hora/url/slot) + `row` (partido, fecha,
    hora ET, equipo, jugador, estado, motivo) + `derived`.
  - Upsert por `(player_id, snapshot_at, source)`: no duplica ni borra historial.
- **Reglas**: solo `Available` explícito, válido para el partido (fecha,
  matchup, equipo, hora) y vigente (publicado el día de la jornada y antes del
  inicio del partido) confirma disponibilidad. `NOT YET SUBMITTED` y jugadores
  no listados **no** generan fila ni equivalen a `Available`. Un reporte
  posterior al inicio no valida disponibilidad.
- **Disponibilidad combinada** (`scripts/injury_sources.py` y
  `src/lib/injury-sources.ts`): ESPN + oficial por jugador/partido. Campos
  añadidos en `datos.json` (`players[].availability`), MCP `get_injuries` y
  `availability` de cada jugador: `availability_status`, `available_confirmed`,
  `confidence` (alta/media/baja/sin_confirmacion), `presence`, `conflict`,
  `conflict_reason`, `pick_eligible`, `sources[]` (procedencia: `source`,
  `source_url`, `snapshot_at`, `freshness`, `reliability`, `valid_for_game`),
  `validation_notes`. Si las fuentes discrepan, el estado queda `Unknown` y
  `pick_eligible=false`. Los campos anteriores (`status`, `available`,
  `detail`, `source`...) se conservan para compatibilidad; `bet_nba_analyst`
  lee los campos combinados (conflicto -> excluido, `Available` confirmado ->
  pick oficial, `Unknown` verificado -> pendiente de verificación).