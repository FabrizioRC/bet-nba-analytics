---
description: Ejecuta el análisis BET NBA con la Skill bet-nba-analyst y genera reporte, candidatos e historial.
allowed-tools: Bash(python scripts/bet_nba_analyst.py*), Read, Glob, Grep
---

Usa la Skill `bet-nba-analyst`. No dupliques consultas NBA ni llames a PropLine antes del análisis estadístico. Delega toda la lógica a la Skill y conserva la salida completa.

Ejecuta una sola vez `python scripts/bet_nba_analyst.py` (o `--dry-run` si el usuario lo pide) y devuelve el resumen JSON: candidatos con cuotas cruzadas, motivos de exclusión, separación entre `candidates_confirmed` (pick oficial, solo disponibilidad `available` confirmada sin conflicto) y `candidates_pending_verification` (sin recomendación de apuesta), conflictos excluidos y rutas de los archivos generados. Si la ejecución termina por lock activo, informa que ya hay un análisis en curso y no repitas la consulta NBA.