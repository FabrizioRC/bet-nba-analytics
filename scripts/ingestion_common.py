from __future__ import annotations

import logging
import math
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, TypeVar
from urllib.parse import urlparse

from dotenv import load_dotenv
from supabase import Client, create_client


ROOT_DIR = Path(__file__).resolve().parents[1]
ENV_PATH = ROOT_DIR / ".env.local"
PAGE_SIZE = 1000
MAX_ATTEMPTS = 3
MAX_RETRY_DELAY_SECONDS = 30.0
RETRY_BACKOFF_BASE_SECONDS = 2.0

LOGGER = logging.getLogger("bet-nba-ingestion")
T = TypeVar("T")


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def current_season() -> str:
    now = datetime.now(timezone.utc)
    if now.month >= 10:
        return f"{now.year}-{str(now.year + 1)[-2:]}"
    return f"{now.year - 1}-{str(now.year)[-2:]}"


def parse_optional_int(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError) as error:
        raise ValueError("Número entero inválido") from error
    if not math.isfinite(number) or not number.is_integer():
        raise ValueError("Número entero inválido")
    result = int(number)
    if result < 0:
        raise ValueError("Número negativo")
    return result


def parse_optional_decimal(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError) as error:
        raise ValueError("Número decimal inválido") from error
    if not math.isfinite(result) or result < 0:
        raise ValueError("Número decimal inválido")
    return round(result, 2)


def parse_optional_signed_int(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError) as error:
        raise ValueError("Número entero inválido") from error
    if not math.isfinite(number) or not number.is_integer():
        raise ValueError("Número entero inválido")
    return int(number)


def parse_optional_signed_decimal(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError) as error:
        raise ValueError("Número decimal inválido") from error
    if not math.isfinite(result):
        raise ValueError("Número decimal inválido")
    return round(result, 2)


def parse_optional_pct(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError) as error:
        raise ValueError("Porcentaje inválido") from error
    if not math.isfinite(result) or result < 0 or result > 1:
        raise ValueError("Porcentaje fuera de rango")
    return round(result, 4)


def json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(item) for item in value]
    if hasattr(value, "item"):
        try:
            return json_safe(value.item())
        except (TypeError, ValueError):
            pass
    return str(value)


def retry_delay_seconds(
    attempt: int,
    base_seconds: float = RETRY_BACKOFF_BASE_SECONDS,
    max_delay_seconds: float = MAX_RETRY_DELAY_SECONDS,
) -> float:
    """Backoff exponencial acotado: base, base*2, base*4... hasta el máximo.

    El reinicio de un runner de GitHub Actions o un pico de latencia de
    stats.nba.com puede durar decenas de segundos, así que la espera crece
    exponencialmente en lugar de reintentar a los 1-2 segundos.
    """
    return min(max_delay_seconds, base_seconds * (2 ** (attempt - 1)))


def retry(
    action: Callable[[], T],
    label: str,
    *, 
    max_attempts: int = MAX_ATTEMPTS,
    should_retry: Callable[[Exception], bool] | None = None,
) -> T:
    for attempt in range(1, max_attempts + 1):
        try:
            return action()
        except Exception as error:
            retriable = should_retry(error) if should_retry else True
            if attempt == max_attempts or not retriable:
                LOGGER.error(
                    "%s falló tras %s intento(s): %s%s",
                    label,
                    attempt,
                    error,
                    "" if retriable else " (error no reintentable)",
                )
                raise
            delay = retry_delay_seconds(attempt)
            LOGGER.warning(
                "%s falló (intento %s/%s): %s; reintentando en %.1fs",
                label,
                attempt,
                max_attempts,
                error,
                delay,
            )
            time.sleep(delay)
    raise RuntimeError(f"No se pudo completar {label}")


def load_environment() -> None:
    """Carga .env.local en desarrollo.

    En GitHub Actions no existe el archivo: las variables llegan por `env:` del
    workflow y cualquier clave presente en el entorno tiene prioridad sobre el
    archivo (override=False).
    """
    load_dotenv(dotenv_path=ENV_PATH, override=False)


def require_env(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"Falta la variable de entorno {name}")
    return value


def supabase_url() -> str:
    """URL del proyecto Supabase, validada antes de entregarla al SDK.

    El SDK de `supabase` lanza `SupabaseException("Invalid URL")` si la URL no
    empieza por `http://` o `https://`. Ese mensaje no dice qué variable está
    mal ni por qué, así que se valida aquí y se explica el problema sin repetir
    el valor (que puede contener información privada del proyecto).
    """
    candidates = (
        ("SUPABASE_URL", os.getenv("SUPABASE_URL", "").strip()),
        ("NEXT_PUBLIC_SUPABASE_URL", os.getenv("NEXT_PUBLIC_SUPABASE_URL", "").strip()),
    )
    name, raw = next(((name, value) for name, value in candidates if value), (None, ""))
    if name is None:
        raise RuntimeError(
            "Falta la variable de entorno SUPABASE_URL o NEXT_PUBLIC_SUPABASE_URL. "
            "En GitHub Actions define el secreto NEXT_PUBLIC_SUPABASE_URL con la URL "
            "del proyecto (https://<project-ref>.supabase.co)."
        )

    if not re.match(r"^https?://", raw):
        raise RuntimeError(
            f"{name} no es una URL válida: debe empezar por https:// "
            "(por ejemplo https://<project-ref>.supabase.co). Revisa el secreto en "
            "GitHub → Settings → Secrets and variables → Actions. "
            f"Valor recibido: {len(raw)} caracteres "
            f"({'esquema ausente' if '://' not in raw else 'esquema no soportado'})."
        )

    try:
        parsed = urlparse(raw)
    except ValueError as error:
        raise RuntimeError(f"{name} no es una URL válida.") from error
    if not parsed.hostname or "." not in parsed.hostname:
        raise RuntimeError(
            f"{name} no contiene un dominio válido "
            "(esperado https://<project-ref>.supabase.co)."
        )
    if parsed.path.strip("/") not in ("", "rest", "auth"):
        raise RuntimeError(
            f"{name} no debe incluir una ruta: usa solo https://<project-ref>.supabase.co."
        )
    return raw.rstrip("/")


def create_supabase_client(require_service_role: bool) -> Client:
    url = supabase_url()
    service_role_key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()

    if require_service_role and not service_role_key:
        raise RuntimeError(
            "La ingesta requiere SUPABASE_SERVICE_ROLE_KEY. "
            "No uses una variable NEXT_PUBLIC para la clave privada."
        )

    key = service_role_key or require_env(
        "NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY"
    )
    return create_client(url, key)


def fetch_teams(client: Client) -> dict[int, str]:
    teams_by_external_id: dict[int, str] = {}
    start = 0

    while True:
        end = start + PAGE_SIZE - 1

        def request() -> Any:
            return (
                client.table("teams")
                .select("id,external_id")
                .order("external_id")
                .range(start, end)
                .execute()
            )

        response = retry(request, f"consulta teams {start}-{end}")
        rows = response.data or []
        if not rows:
            break

        for row in rows:
            external_id = int(row["external_id"])
            internal_id = str(row["id"])
            if external_id in teams_by_external_id:
                raise RuntimeError(
                    f"teams.external_id duplicado: {external_id}"
                )
            teams_by_external_id[external_id] = internal_id

        if len(rows) < PAGE_SIZE:
            break
        start += PAGE_SIZE

    if not teams_by_external_id:
        raise RuntimeError("No se encontraron equipos en Supabase")
    return teams_by_external_id


def fetch_players(client: Client) -> dict[int, str]:
    players_by_external_id: dict[int, str] = {}
    start = 0

    while True:
        end = start + PAGE_SIZE - 1

        def request() -> Any:
            return (
                client.table("players")
                .select("id,external_id")
                .order("external_id")
                .range(start, end)
                .execute()
            )

        response = retry(request, f"consulta players {start}-{end}")
        rows = response.data or []
        if not rows:
            break

        for row in rows:
            external_id = int(row["external_id"])
            internal_id = str(row["id"])
            if external_id in players_by_external_id:
                raise RuntimeError(
                    f"players.external_id duplicado: {external_id}"
                )
            players_by_external_id[external_id] = internal_id

        if len(rows) < PAGE_SIZE:
            break
        start += PAGE_SIZE

    if not players_by_external_id:
        raise RuntimeError("No se encontraron jugadores en Supabase")
    return players_by_external_id


def fetch_finished_games(
    client: Client,
    season: str | None,
    game_id: str | None = None,
    limit: int = 0,
    offset: int = 0,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    start = offset

    while True:
        end = start + PAGE_SIZE - 1

        def request() -> Any:
            query = (
                client.table("games")
                .select("id,external_id,season,status")
                .eq("status", "finished")
            )
            if season is not None and game_id is None:
                query = query.eq("season", season)
            if game_id is not None:
                query = query.eq("external_id", game_id)
            return query.order("external_id").range(start, end).execute()

        response = retry(request, f"consulta games {start}-{end}")
        page = response.data or []
        if not page:
            break

        rows.extend(page)
        if limit > 0 and len(rows) >= limit:
            return rows[:limit]
        if len(page) < PAGE_SIZE:
            break
        start += PAGE_SIZE

    return rows


def insert_ingestion_log(
    client: Client,
    run_id: str,
    started_at: str,
    source: str,
    dataset: str,
    job: str,
) -> None:
    payload = {
        "run_id": run_id,
        "source": source,
        "dataset": dataset,
        "job": job,
        "status": "running",
        "started_at": started_at,
        "records_processed": 0,
        "records_upserted": 0,
        "records_failed": 0,
        "metadata": {"phase": "started"},
    }

    def request() -> Any:
        return client.table("ingestion_logs").insert(payload).execute()

    retry(request, "crear ingestion_logs")


def update_ingestion_log(
    client: Client,
    run_id: str,
    status: str,
    completed_at: str,
    processed: int,
    upserted: int,
    failed: int,
    error_message: str | None,
    metadata: dict[str, Any],
) -> None:
    payload = {
        "status": status,
        "completed_at": completed_at,
        "records_processed": processed,
        "records_upserted": upserted,
        "records_failed": failed,
        "error_message": error_message,
        "metadata": metadata,
    }

    def request() -> Any:
        return (
            client.table("ingestion_logs")
            .update(payload)
            .eq("run_id", run_id)
            .execute()
        )

    retry(request, "actualizar ingestion_logs")
