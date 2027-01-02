---
description: Claude analiza la jornada NBA completa mediante MCP y entrega como máximo tres oportunidades.
allowed-tools: Read, Glob, Grep
---

BET solo proporciona datos. No ejecutes `bet_nba_analyst.py` ni ningún selector de
picks. Consulta `get_jornada_full`, recorre todas sus páginas y usa las herramientas
MCP auxiliares para completar el análisis.

Detecta automáticamente la fecha de Perú. Si no quedan partidos por jugar hoy,
consulta la siguiente jornada pendiente. Evalúa todos los jugadores elegibles y
PTS, REB, AST, PR y RA; usa PRA solo con datos suficientes. Analiza Over y Under
sin sesgo. Excluye triples, PA, cuotas y casas de apuestas.

Compara globalmente todos los candidatos y entrega como máximo tres oportunidades.
No fuerces tres picks. Explica incertidumbres, datos faltantes y por qué cada
selección supera a las alternativas. No presentes una proyección o línea de análisis
como línea real disponible. Si falta una línea real verificable, identifica el
resultado como análisis estadístico, no como apuesta ejecutable.
