from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

BASE = "https://api.prop-line.com/v1"
MARKETS = [
    "player_points",
    "player_rebounds",
    "player_assists",
    "player_points_rebounds_assists",
    "player_points_rebounds",
    "player_rebounds_assists",
]


def extract_player_id(value: Any) -> str | None:
    """ID numérico de jugador a partir de `nba:1628401` o `1628401`."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if ":" in text:
        text = text.rsplit(":", 1)[-1]
    return text or None


def _load_dotenv_local() -> None:
    """Carga `.env.local` de la raíz del repo si `PROPLINE_API_KEY` no está.

    En Claude/MCP la clave se define como variable de entorno; en local suele
    estar solo en `.env.local` (igual que la usa Next.js).
    """
    if os.getenv("PROPLINE_API_KEY"):
        return
    root = os.getenv("BET_NBA_ANALYST_ROOT")
    candidates = []
    if root:
        candidates.append(Path(root) / ".env.local")
    candidates.append(Path(__file__).resolve().parents[1] / ".env.local")
    for path in candidates:
        if not path.is_file():
            continue
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            text = line.strip()
            if not text or text.startswith("#") or "=" not in text:
                continue
            key, value = text.split("=", 1)
            if key.strip() == "PROPLINE_API_KEY" and value.strip():
                os.environ["PROPLINE_API_KEY"] = value.strip().strip('"').strip("'")
                return


def api_key() -> str | None:
    _load_dotenv_local()
    return os.getenv("PROPLINE_API_KEY")


def _request(path: str, timeout: int = 30) -> Any:
    key = api_key()
    if not key:
        raise RuntimeError("PROPLINE_API_KEY not configured")
    request = urllib.request.Request(
        f"{BASE}{path}",
        headers={"X-API-Key": key},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        raise RuntimeError(f"PropLine request failed: {error.code}") from error


def fetch_events(timeout: int = 30) -> list[dict[str, Any]]:
    payload = _request("/sports/basketball_nba/events", timeout=timeout)
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict):
        for key in ("events", "data", "results"):
            value = payload.get(key)
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]
    return []


def fetch_odds(event_id: str, markets: list[str] | None = None, timeout: int = 30) -> dict[str, Any]:
    selected = markets or MARKETS
    payload = _request(
        f"/sports/basketball_nba/events/{event_id}/odds?markets={','.join(selected)}&line_type=main",
        timeout=timeout,
    )
    return payload if isinstance(payload, dict) else {}


def american_to_decimal(price: float | int | None) -> float | None:
    if price is None or price == 0:
        return None
    value = float(price)
    if value > 0:
        return round((value / 100 + 1) * 10000) / 10000
    return round((100 / abs(value) + 1) * 10000) / 10000


def normalize_odds(payload: dict[str, Any]) -> list[dict[str, Any]]:
    event = f"{payload.get('away_team') or ''} @ {payload.get('home_team') or ''}".strip()
    selections: list[dict[str, Any]] = []
    for book in payload.get("bookmakers") or []:
        if not isinstance(book, dict):
            continue
        for market in book.get("markets") or []:
            if not isinstance(market, dict):
                continue
            for outcome in market.get("outcomes") or []:
                if not isinstance(outcome, dict):
                    continue
                price = outcome.get("price")
                selections.append(
                    {
                        "player": outcome.get("description"),
                        "player_id": outcome.get("player_id"),
                        "team": outcome.get("player_team"),
                        "event": event,
                        "market": str(market.get("key") or ""),
                        "line": outcome.get("point"),
                        "side": str(outcome.get("name") or ""),
                        "price_american": price,
                        "price_decimal": american_to_decimal(price),
                        "bookmaker": str(book.get("key") or ""),
                        "updated_at": market.get("last_update"),
                    }
                )
    return selections