BET NBA Analytics es una aplicación Next.js con App Router.

## Datos públicos para Claude

La ruta `/datos` muestra todos los partidos y jugadores incluidos en el
archivo público `public/datos.json`. El contenido se renderiza en el servidor
para que pueda leerse sin ejecutar JavaScript.

Los archivos públicos siempre disponibles:

- https://raw.githubusercontent.com/FabrizioRC/bet-nba-analytics/main/public/datos.json
- https://raw.githubusercontent.com/FabrizioRC/bet-nba-analytics/main/public/resumen.txt

El flujo `Actualizar datos NBA` ejecuta `scripts/generar_datos_nba.py` cada día
a las 10:00 UTC y guarda los cambios en el repositorio. También puede
ejecutarse manualmente desde GitHub Actions.

El generador utiliza `nba_api` para obtener partidos, estadísticas de
temporada y promedios de los últimos 5/10 partidos. Lesiones, titularidad,
spread y total quedan marcados como no disponibles cuando `nba_api` no
proporciona esos datos.

## Getting Started

First, run the development server:

```bash
npm run dev
# or
yarn dev
# or
pnpm dev
# or
bun dev
```

Open [http://localhost:3000](http://localhost:3000) with your browser to see the result.

Para probar el generador localmente:

```bash
python -m pip install -r requirements.txt
python scripts/generar_datos_nba.py
```
