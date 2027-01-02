---
name: bet-nba-analyst
description: Claude analiza la jornada mediante MCP; BET solo proporciona datos NBA sin seleccionar picks.
---

# BET NBA Analyst

## Responsabilidad

BET proporciona datos NBA, estadísticas históricas, disponibilidad, metadatos y
diagnósticos. Claude realiza todo el análisis y selección.

No ejecutes `bet_nba_analyst.py` como autoridad de selección. No declares
`official_pick` desde BET.

## Fuentes MCP

- `get_jornada_full`: jornada completa paginada.
- `get_players_by_game`: jugadores de un partido.
- `get_team_roster`: roster y disponibilidad.
- `get_player_window`: partido a partido y L5/L10/L15.
- `get_matchup_context`: contexto verificable.
- `get_defensive_matchups`: métricas solo si existen.
- `get_injuries`: disponibilidad ESPN + NBA Official.

Recorre todas las páginas hasta `pagination.has_more=false` y exige
`integrity.complete=true`.

## Mercados

Analiza PTS, REB, AST, PR y RA. PRA solo con datos suficientes. Excluye triples,
PA, cuotas y bookmakers.

## Líneas

Distingue:

- Línea real de mercado: solo si existe fuente verificable integrada.
- Línea de análisis: valor elegido por Claude para estudiar Over/Under.
- Proyección estadística: estimación propia de Claude.

Nunca presentes una línea o proyección propia como línea real disponible.

## Selección

Analiza todos los candidatos y entrega como máximo tres oportunidades. No fuerces
tres, no uses Under por defecto y no conviertas frecuencias históricas en
probabilidades futuras.

Penaliza muestras insuficientes, variabilidad, minutos inestables, cambios de rol,
lesiones, conflictos de disponibilidad y datos desconocidos. Explica cada pick,
incertidumbres y datos faltantes.
