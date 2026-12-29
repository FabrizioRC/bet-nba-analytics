"""Reglas de fecha de partido NBA compartidas por la ingesta y el frontend.

La NBA publica cada partido con un "día de juego" oficial en horario del
Este de EE. UU. (ET). Ese es el `game_date` que se guarda en Supabase.
`start_time_utc` es la fuente cronológica (instante exacto en UTC).

- `game_date`          -> fecha oficial ET del partido (YYYY-MM-DD)
- `start_time_utc`     -> instante UTC del inicio
- vista "Perú"         -> `start_time_utc` convertido a America/Lima

Nunca se debe derivar `game_date` de la fecha UTC (eso desplaza los partidos
nocturnos de EE. UU. al día siguiente) ni usar la fecha de Lima como fecha
oficial del partido.
"""

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

NBA_EASTERN = ZoneInfo("America/New_York")
PERU = ZoneInfo("America/Lima")


def _parse_utc(value: str) -> datetime:
    parsed = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def official_game_date_et(start_time_utc: str) -> str:
    """Día de juego oficial (ET) a partir del instante UTC del partido."""
    return _parse_utc(start_time_utc).astimezone(NBA_EASTERN).date().isoformat()


def game_date_peru(start_time_utc: str) -> str:
    """Fecha en Perú (America/Lima) de un partido, a partir del instante UTC."""
    return _parse_utc(start_time_utc).astimezone(PERU).date().isoformat()
