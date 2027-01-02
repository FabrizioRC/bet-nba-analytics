---
name: bet-nba-analyst
description: Analiza la jornada NBA con criterios conservadores: todos los partidos y jugadores elegibles, motivos de exclusión, cuotas PropLine solo después del análisis estadístico, sin inventar probabilidades.
---

# BET NBA Analyst

## Ejecución única

`bet-analisis` (comando) y `bet-nba-analyst` (Skill) ejecutan **el mismo script**:

```powershell
python scripts/bet_nba_analyst.py            # ejecución real
python scripts/bet_nba_analyst.py --dry-run  # sin escribir ni consultar cuotas
```

No llames a herramientas MCP NBA ni a PropLine por tu cuenta para este análisis:
las consultas NBA las resuelve el script (feed local) y las cuotas, únicamente
el bloque `attach_prop_line_odds` tras el análisis estadístico. Si `bet-analisis`
o `bet-nba-analyst` ya está en curso, el lock lo impide; no lances una segunda
consulta.

## Rutas

La raíz se resuelve desde la ubicación del repo (`BET_NBA_ANALYST_ROOT` la
permite cambiar). Todas las rutas admiten override por variable de entorno para
trabajar igual en local y en el entorno de Claude:

- Configuración: `bet_config.json` (`BET_CONFIG_PATH`)
- Feed: `public/datos.json` (`BET_DATA_PATH`)
- Directorio de reportes: `reports/` (`BET_REPORTS_DIR`)
- Historial: `reports/history.jsonl` (`BET_HISTORY_PATH`; si se define, los
  reportes se escriben en su mismo directorio)
- Candidatos: `<reportes>/bet-candidates.json`
- Reporte: `<reportes>/bet-report-<fecha>.md`
- Bloqueo: `<reportes>/.bet-nba-analyst.lock`

Si falta `bet_config.json`, el script crea una configuración segura por defecto
(en un entorno de solo lectura usa esos mismos valores en memoria y lo avisa en
`warnings`). Si existe pero es inválido, no lo sobrescribe: usa los valores
seguros y lo avisa.

## Flujo obligatorio

1. Cargar configuración o usar la configuración segura por defecto.
2. Cargar el feed NBA completo (todos los partidos de `games` y todos los
   jugadores de `players`).
3. Analizar estadísticamente todos los jugadores sin depender de PropLine.
4. Registrar todos los jugadores evaluados y el motivo de exclusión.
5. Integrar cuotas PropLine solo después del análisis estadístico.
6. Cruzar candidatos por jugador, partido y mercado.
7. Escribir candidatos completos, reporte e historial. No limitar a 10 candidatos
   (`max_candidates: null` por defecto).

## Disponibilidad combinada (ESPN + NBA Official)

El feed `datos.json` y el MCP `get_injuries` exponen la disponibilidad combinada
en `players[].availability`: `availability_status`, `available_confirmed`,
`confidence`, `presence`, `conflict`, `conflict_reason`, `pick_eligible`,
`sources[]` (procedencia: `source`, `source_url`, `snapshot_at`, `freshness`,
`reliability`, `valid_for_game`, `validation_notes`), `espn_status`,
`official_status`, `official_matchup`, `official_game_date`.

Reglas de consumo (no se pueden relajar):

- `conflict: true` → el jugador queda excluido del análisis y **nunca** es pick
  oficial ni recomendación de apuesta (se conserva `Unknown`).
- Solo `availability_status == "available"` (con `available_confirmed: true` y
  `pick_eligible: true`) puede ser pick oficial (`candidate_status: confirmed`).
- `availability_status` `out`/`questionable`/`doubtful`/`probable`/`day-to-day`
  → excluido.
- `availability_status: Unknown` verificado por uso reciente → candidato
  `pending_verification` (conserva `Unknown`, sin recomendación de apuesta).
- `NOT YET SUBMITTED`, jugadores no listados, reportes posteriores al inicio y
  conflictos nunca se convierten en `Available`.
- Feeds antiguos sin `availability_status` (solo ESPN) siguen funcionando con
  `availability.status` (compatibilidad).

## Candidatos oficiales vs pendientes de verificación

- `candidate_status: confirmed` → solo si la disponibilidad viene de un reporte
  real (`Available`/`Activo`). Es el único caso que puede ser pick oficial o
  recomendación de apuesta.
- `candidate_status: pending_verification` → cualquier `Unknown` que haya
  pasado el filtro de uso reciente (`allow_verified_unknown: true`, umbrales
  `min_games_last_10: 8` y `min_starter_rate_last_10: 0.6`). Entra al análisis
  estadístico y a la lista de candidatos, pero:
  - conserva SIEMPRE su estado `Unknown` (nunca se etiqueta `Available`);
  - `pick_official: false`, `verification_required: true`;
  - no lleva recomendación de apuesta hasta una verificación ACTUAL de
    disponibilidad (nota oficial del jugador, designación pre-partido, etc.);
  - si no se confirma, permanece como pendiente y no se recomienda apostar.

## Criterios conservadores

- No inventar probabilidades, cuotas, líneas ni datos faltantes.
- No recomendar apuestas por candidatos pendientes de verificación; solo se
  recomienda apuesta por candidatos `confirmed`.
- Excluir lesionados, dudosos, suspendidos, jugadores sin partido hoy, con
  disponibilidad desconocida/no confirmada o con muestra insuficiente.
  `Unknown` (sin reporte) no es `Available`.
- Usar solo datos presentes en `datos.json` o tools MCP.
- Si PropLine no tiene cuotas para un candidato, dejarlo como `odds: null` y
  explicar el motivo en `odds_status`.
- Solo se cruzan mercados con equivalencia exacta en PropLine
  (`PTS`, `REB`, `AST`, `PRA`, `PR`, `RA`). `PA` no tiene mercado directo y no
  se aproxima con otro.
- `bet-analisis` y `bet-nba-analyst` ejecutan la misma lógica; no duplicar
  consultas NBA.

## Herramientas permitidas

- Archivos locales del repositorio y `python scripts/bet_nba_analyst.py`.
- `PROPLINE_API_KEY` del entorno (solo la usa el script).
- No invocar MCP NBA (`get_games_by_date`, `get_player_trends`,
  `get_player_game_log`, `get_injuries`, `get_player_prop_odds`) en paralelo:
  el feed y las cuotas ya están cubiertos por el script.

## Salida esperada

- `<reportes>/bet-candidates.json`: todos los jugadores evaluados, elegibles y
  excluidos, `candidate_summary`, listas separadas `candidates_confirmed` y
  `candidates_pending_verification`, motivos de exclusión y cuotas cruzadas.
- `<reportes>/bet-report-<fecha>.md`: resumen conservador sin límite de
  candidatos, con secciones separadas de confirmados (pick oficial) y pendientes
  de verificación (sin recomendación de apuesta).
- `<reportes>/history.jsonl`: una línea por ejecución con contadores, estado de
  candidatos y motivos.
