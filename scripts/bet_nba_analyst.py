from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess
import sys
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

DEFAULT_CONFIG: dict[str, Any] = {
    "conservative": True,
    "min_recent_games": 5,
    "max_candidates": None,
    "markets": ["PTS", "REB", "AST", "PRA", "PR", "RA"],
    "exclude_statuses": [
        "out",
        "injured reserve",
        "suspended",
        "not with team",
        "personal leave",
    ],
    "uncertain_statuses": [
        "questionable",
        "doubtful",
        "probable",
        "day-to-day",
    ],
    "require_known_availability": True,
    # Los `Unknown` con uso reciente verificable pueden entrar al análisis
    # estadístico, pero conservan su incertidumbre y no reciben un pick oficial
    # hasta contar con disponibilidad confiable.
    "allow_verified_unknown": True,
    "min_games_last_10": 8,
    "min_starter_rate_last_10": 0.6,
    "require_season_stats": True,
    "require_recent_stats": True,
}
REJECTED = "rejected"
NOT_OFFICIAL = "not_official"
STATISTICAL_MARKETS = ("PTS", "REB", "AST", "PR", "RA", "PRA")


def resolve_root() -> Path:
    """Raíz del repo: override explícito o carpeta padre de `scripts/`."""
    override = os.getenv("BET_NBA_ANALYST_ROOT")
    if override:
        return Path(override).expanduser().resolve()
    return Path(__file__).resolve().parents[1]


def env_path(name: str, default: Path) -> Path:
    value = os.getenv(name)
    if value:
        return Path(value).expanduser().resolve()
    return default.expanduser().resolve()


def resolve_paths(root: Path | None = None) -> dict[str, Any]:
    """Rutas de configuración, datos, reportes e historial.

    - `root`: raíz del repositorio (local o carpeta de trabajo de Claude).
    - `reports_dir`: `BET_REPORTS_DIR` o `<root>/reports`.
    - `history`: `BET_HISTORY_PATH` o `<reports_dir>/history.jsonl`.
    """
    base = (root or resolve_root()).expanduser().resolve()
    reports_dir = env_path("BET_REPORTS_DIR", base / "reports")
    # Si se define BET_HISTORY_PATH, el historial manda y los reportes se
    # escriben junto a él para que todo el flujo siga siendo autocontenido.
    history_override = os.getenv("BET_HISTORY_PATH")
    if history_override:
        history = Path(history_override).expanduser().resolve()
        reports_dir = history.parent
    else:
        history = reports_dir / "history.jsonl"
    return {
        "root": base,
        "config": env_path("BET_CONFIG_PATH", base / "bet_config.json"),
        "data": env_path("BET_DATA_PATH", base / "public" / "datos.json"),
        "reports_dir": reports_dir,
        "candidates": reports_dir / "bet-candidates.json",
        "history": history,
        "lock": reports_dir / ".bet-nba-analyst.lock",
    }


def _merge_config(defaults: dict[str, Any], loaded: dict[str, Any]) -> dict[str, Any]:
    """Mezcla la config cargada sobre los valores seguros por defecto."""
    merged = json.loads(json.dumps(defaults))
    for key, value in loaded.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = {**merged[key], **value}
        else:
            merged[key] = value
    return merged


def default_config() -> dict[str, Any]:
    return json.loads(json.dumps(DEFAULT_CONFIG))


def config_file_status(path: Path) -> str:
    """Estado del archivo de config: `ok`, `missing`, `invalid` o `unreadable`."""
    if not path.exists():
        return "missing"
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return "invalid"
    except OSError:
        return "unreadable"
    return "ok" if isinstance(loaded, dict) else "invalid"


def load_or_create_config(path: Path) -> tuple[dict[str, Any], bool]:
    """Carga la config; si falta crea una segura; si está corrupta no la pisa.

    - `created=True`: no existía y se intentó escribir la config por defecto.
    - Si existe pero es ilegible/inválida, se trabaja en memoria con los
      valores seguros por defecto (el archivo no se modifica).
    - En un entorno de solo lectura (p. ej. Claude) se usa la config en
      memoria aunque no se pueda escribir el archivo.
    """
    state = config_file_status(path)
    if state == "ok":
        loaded = json.loads(path.read_text(encoding="utf-8"))
        return _merge_config(DEFAULT_CONFIG, loaded), False
    if state in {"invalid", "unreadable"}:
        return default_config(), False

    config = default_config()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(config, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
    except OSError:
        # Entorno de solo lectura: usar la config en memoria.
        pass
    return config, True


def normalize_name(value: Any) -> str:
    text = str(value or "").strip().lower()
    normalized = unicodedata.normalize("NFKD", text)
    return "".join(char for char in normalized if not unicodedata.combining(char))


def load_data(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"datos.json inválido en {path}")
    return payload


def _availability(player: dict[str, Any]) -> dict[str, Any]:
    value = player.get("availability")
    return value if isinstance(value, dict) else {}


def _availability_status(player: dict[str, Any]) -> str:
    return str(_availability(player).get("status") or "").strip().lower()


def _available_flag(player: dict[str, Any]) -> Any:
    return _availability(player).get("available")


def _combined_status(player: dict[str, Any]) -> str | None:
    """Estado combinado (ESPN + NBA Official) si el feed lo trae."""
    availability = _availability(player)
    value = availability.get("availability_status") or availability.get("combined_status")
    if value is None:
        return None
    text = str(value).strip().lower()
    return text or None


def _has_source_conflict(player: dict[str, Any]) -> bool:
    return bool(_availability(player).get("conflict"))


def _pick_eligible(player: dict[str, Any]) -> bool | None:
    """`pick_eligible` combinado (None si el feed no lo trae)."""
    value = _availability(player).get("pick_eligible")
    return None if value is None else bool(value)


def _available_confirmed(player: dict[str, Any]) -> bool | None:
    value = _availability(player).get("available_confirmed")
    return None if value is None else bool(value)


def _availability_sources(player: dict[str, Any]) -> list[dict[str, Any]]:
    sources = _availability(player).get("sources")
    return [item for item in sources if isinstance(item, dict)] if isinstance(sources, list) else []


def _has_official_source(player: dict[str, Any]) -> bool:
    """¿La disponibilidad viene (o se contrasta) con NBA Official Injury Report?"""
    return any(str(item.get("source") or "").lower() == "nba_official" for item in _availability_sources(player))


def _has_stats(summary: Any) -> bool:
    return isinstance(summary, dict) and bool(summary)


def _recent_games_played(player: dict[str, Any]) -> list[dict[str, Any]]:
    games = player.get("last_15_games")
    if not isinstance(games, list):
        return []
    return [game for game in games if isinstance(game, dict) and not game.get("did_not_play")]


def _market_values(game: dict[str, Any], market: str) -> float | None:
    if market == "PTS":
        value = game.get("points")
    elif market == "REB":
        value = game.get("rebounds")
    elif market == "AST":
        value = game.get("assists")
    elif market == "PR":
        value = game.get("PR")
        if value is None:
            points, rebounds = game.get("points"), game.get("rebounds")
            value = None if points is None or rebounds is None else points + rebounds
    elif market == "RA":
        value = game.get("RA")
        if value is None:
            rebounds, assists = game.get("rebounds"), game.get("assists")
            value = None if rebounds is None or assists is None else rebounds + assists
    elif market == "PRA":
        value = game.get("PRA")
        if value is None:
            points, rebounds, assists = game.get("points"), game.get("rebounds"), game.get("assists")
            value = None if points is None or rebounds is None or assists is None else points + rebounds + assists
    else:
        return None
    return float(value) if isinstance(value, (int, float)) else None


def _round_half(value: float) -> float:
    return round(value * 2) / 2


def _window_hit(values: list[float], line: float, side: str) -> dict[str, Any]:
    if not values:
        return {"games": 0, "hits": 0, "rate": None}
    hits = sum(value > line for value in values) if side == "Over" else sum(value < line for value in values)
    return {"games": len(values), "hits": hits, "rate": round(hits / len(values), 4)}


def statistical_analysis(player: dict[str, Any], config: dict[str, Any]) -> dict[str, Any] | None:
    """Construye una selección estadística sin inferir probabilidades ni precios."""
    played = _recent_games_played(player)
    minimum = int(config.get("min_recent_games") or 5)
    if len(played) < minimum:
        return None

    market_results: list[dict[str, Any]] = []
    for market in STATISTICAL_MARKETS:
        values = [
            value
            for game in played
            if (value := _market_values(game, market)) is not None
        ]
        if len(values) < minimum:
            continue
        average = sum(values) / len(values)
        median = statistics.median(values)
        deviation = statistics.pstdev(values) if len(values) > 1 else 0.0
        difference = average - median
        side = "Over" if difference >= 0.5 else "Under"
        line = _round_half(median + 0.5 if side == "Under" else median)
        l5 = _window_hit(values[:5], line, side)
        l10 = _window_hit(values[:10], line, side)
        l15 = _window_hit(values[:15], line, side)
        if l10["rate"] is None or l10["rate"] < 0.55:
            continue
        if l15["rate"] is not None and l15["rate"] < 0.50:
            continue
        minutes = [
            float(game["minutes"])
            for game in played[:15]
            if isinstance(game.get("minutes"), (int, float))
        ]
        avg_minutes = sum(minutes) / len(minutes) if minutes else None
        minute_deviation = statistics.pstdev(minutes) if len(minutes) > 1 else 0.0
        if avg_minutes is not None and avg_minutes < 15:
            continue
        if avg_minutes and avg_minutes > 0:
            variation = deviation / max(abs(average), 1.0)
            minute_variation = minute_deviation / avg_minutes
        else:
            variation = 1.0
            minute_variation = 1.0
        if minute_variation > 0.35:
            continue
        confidence = "alta" if l10["rate"] >= 0.7 and l15["rate"] is not None and l15["rate"] >= 0.65 else "media"
        if variation >= 0.5:
            confidence = "baja"
        market_results.append(
            {
                "market": market,
                "side": side,
                "suggested_line": line,
                "average": round(average, 2),
                "median": round(median, 2),
                "deviation": round(deviation, 2),
                "l5": l5,
                "l10": l10,
                "l15": l15,
                "minutes_average": round(avg_minutes, 2) if avg_minutes is not None else None,
                "minutes_deviation": round(minute_deviation, 2),
                "confidence": confidence,
                "data_basis": "historial real de partidos disputados; no usa partidos futuros",
            }
        )

    if not market_results:
        return None
    return max(
        market_results,
        key=lambda item: (
            item["l10"]["rate"] or 0,
            item["l15"]["rate"] or 0,
            1 if item["confidence"] == "alta" else 0,
        ),
    )


def _context_for_game(data: dict[str, Any], game_id: Any) -> dict[str, Any]:
    for game in data.get("games") or []:
        if str(game.get("game_id")) == str(game_id):
            context = game.get("context") if isinstance(game.get("context"), dict) else {}
            back_to_back = context.get("back_to_back") if isinstance(context.get("back_to_back"), dict) else {}
            return {
                "home": None,
                "back_to_back": back_to_back,
                "game_total": context.get("total"),
                "defensive_data": "no disponible en el feed",
            }
    return {
        "home": None,
        "back_to_back": None,
        "game_total": None,
        "defensive_data": "no disponible en el feed",
    }


UNKNOWN_EXCLUDED_BASE = "disponibilidad desconocida (sin reporte)"
UNKNOWN_REASON_SAMPLE = f"{UNKNOWN_EXCLUDED_BASE}: muestra reciente insuficiente"
UNKNOWN_REASON_STARTER = f"{UNKNOWN_EXCLUDED_BASE}: titularidad reciente insuficiente"


def _unknown_verified(player: dict[str, Any], config: dict[str, Any]) -> tuple[bool, str, str]:
    """Alternativa conservadora a `Unknown`.

    No convierte `Unknown` en disponible ni asigna probabilidades: exige
    evidencia real de participación reciente (>= `min_games_last_10` partidos
    disputados en los últimos 10 y titularidad >= `min_starter_rate_last_10`).
    Devuelve (ok, categoría_de_motivo, detalle_verificable).
    """
    limit = int(config.get("min_games_last_10") or 8)
    min_rate = float(config.get("min_starter_rate_last_10") or 0.6)
    played = _recent_games_played(player)[:10]
    if len(played) < limit:
        return False, UNKNOWN_REASON_SAMPLE, f"disputó {len(played)}/10 (mínimo {limit})"
    starts = sum(1 for game in played if game.get("started"))
    rate = starts / len(played)
    if rate < min_rate:
        return False, UNKNOWN_REASON_STARTER, f"titular en {starts}/{len(played)} (mínimo {min_rate:.0%})"
    return True, "", f"sin reporte de lesiones; disputó {len(played)}/10 y fue titular en {starts}/{len(played)}"


def _team_abbr(side: Any) -> str | None:
    if not isinstance(side, dict):
        return None
    return side.get("abbreviation") or side.get("name")


def _players_by_game(players: list[dict[str, Any]], games: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """Jugadores agrupados por `game_id`; incluye jugadores con `plays_today=False`."""
    by_game: dict[str, list[dict[str, Any]]] = {}
    for player in players:
        game_id = player.get("game_id")
        if game_id is None:
            continue
        by_game.setdefault(str(game_id), []).append(player)
    for game in games:
        game_id = game.get("game_id")
        if game_id is not None:
            by_game.setdefault(str(game_id), [])
    return by_game


def _games_summary(
    games: list[dict[str, Any]],
    players: list[dict[str, Any]],
    evaluated_by_game: dict[str, dict[str, int]],
) -> list[dict[str, Any]]:
    by_game = _players_by_game(players, games)
    summary: list[dict[str, Any]] = []
    for game in games:
        game_id = game.get("game_id")
        key = str(game_id) if game_id is not None else None
        game_players = by_game.get(key or "", [])
        away = game.get("away") or {}
        home = game.get("home") or {}
        counts = evaluated_by_game.get(key or "", {"evaluated": 0, "eligible": 0, "excluded": 0})
        summary.append(
            {
                "game_id": game_id,
                "matchup": f"{_team_abbr(away) or '?'} @ {_team_abbr(home) or '?'}",
                "away": _team_abbr(away),
                "home": _team_abbr(home),
                "status": game.get("status"),
                "start_time_utc": game.get("start_time_utc"),
                "players": len(game_players),
                "evaluated": counts["evaluated"],
                "eligible": counts["eligible"],
                "excluded": counts["excluded"],
            }
        )
    return summary


def _refresh_candidate_groups(result: dict[str, Any]) -> None:
    """Recalcula listas y resumen de candidatos a partir de `result["candidates"]`."""
    candidates = result.get("candidates") or []
    statistical_picks = [c for c in candidates if c.get("statistical_pick")]
    rejected = [c for c in candidates if c.get("selection_status") == REJECTED]
    result["statistical_picks"] = statistical_picks
    result["rejected"] = rejected
    result["candidate_summary"] = {
        "total": len(candidates),
        "statistical_picks": len(statistical_picks),
        "rejected": len(rejected),
    }


def evaluate_players(data: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    """Evalúa TODOS los jugadores del feed.

    El análisis es puramente estadístico/disponibilidad.
    Cada jugador queda en `evaluated` con su motivo de exclusión (o `null`).
    """
    games = data.get("games") or []
    players = data.get("players") or []
    config = _merge_config(DEFAULT_CONFIG, config or {})
    min_recent_games = int(config.get("min_recent_games") or 0)
    exclude_statuses = {str(value).strip().lower() for value in (config.get("exclude_statuses") or [])}
    uncertain_statuses = {str(value).strip().lower() for value in (config.get("uncertain_statuses") or [])}
    require_known = bool(config.get("require_known_availability", True))
    require_season_stats = bool(config.get("require_season_stats", False))
    require_recent_stats = bool(config.get("require_recent_stats", False))

    allow_verified_unknown = bool(config.get("allow_verified_unknown", True))

    evaluated: list[dict[str, Any]] = []
    candidates: list[dict[str, Any]] = []
    reason_counts: dict[str, int] = {}

    for player in players:
        game_id = player.get("game_id")
        recent_games = player.get("last_15_games")
        recent_games = recent_games if isinstance(recent_games, list) else []
        status = _availability_status(player)
        available = _available_flag(player)
        combined_status = _combined_status(player)
        conflict = _has_source_conflict(player)
        pick_eligible = _pick_eligible(player)
        available_confirmed = _available_confirmed(player)
        uncertainty_reason = _availability(player).get("conflict_reason")
        exclusion_reason: str | None = None
        availability_basis = "reporte"
        availability_note: str | None = None

        if not player.get("plays_today"):
            exclusion_reason = "sin partido hoy"
        elif conflict:
            # Discrepancia entre fuentes: conservar Unknown y excluir de picks
            # oficiales (nunca se confía en una fuente cuando la otra difiere).
            exclusion_reason = "conflicto de fuentes de disponibilidad"
            availability_basis = "conflicto"
            availability_note = (
                f"conflicto: {uncertainty_reason}" if uncertainty_reason else "conflicto entre ESPN y NBA oficial"
            )
        elif combined_status in {"out", "injured reserve", "suspended", "not with team", "personal leave"}:
            exclusion_reason = "no disponible por estado de lesión/suspensión"
            availability_basis = "official" if _has_official_source(player) else "reporte"
        elif combined_status in {"questionable", "doubtful", "probable", "day-to-day"}:
            exclusion_reason = "estado de disponibilidad no conservador"
            availability_basis = "official" if _has_official_source(player) else "reporte"
        elif combined_status == "available":
            # `Available` combinado (oficial o ESPN válido y vigente).
            availability_basis = "official" if _has_official_source(player) else "reporte"
            availability_note = "disponibilidad confirmada"
        elif status in exclude_statuses:
            exclusion_reason = "no disponible por estado de lesión/suspensión"
        elif status in uncertain_statuses:
            exclusion_reason = "estado de disponibilidad no conservador"
        elif require_known and not status and not combined_status:
            exclusion_reason = UNKNOWN_EXCLUDED_BASE
        elif require_known and (
            status in {"unknown", "desconocido"}
            or (not status and combined_status in {"unknown", None})
        ):
            # `Unknown` sin confirmación oficial: solo se admite como
            # `Unknown` verificable si hay evidencia real de uso reciente y
            # aun así nunca es pick oficial ni `Available`.
            if allow_verified_unknown:
                verified, reason, note = _unknown_verified(player, config)
                if verified:
                    availability_basis = "unknown_verificado_por_uso_reciente"
                    availability_note = note
                else:
                    exclusion_reason = reason
                    availability_note = note
            else:
                exclusion_reason = UNKNOWN_EXCLUDED_BASE
                availability_note = f"disputó {len(_recent_games_played(player)[:10])}/10"
        elif require_known and available is False and status not in {"available", "active"}:
            exclusion_reason = "disponibilidad no confirmada"
        if exclusion_reason is None and len(recent_games) < min_recent_games:
            exclusion_reason = "muestra insuficiente de partidos recientes"
        elif exclusion_reason is None and require_season_stats and not _has_stats(player.get("season")):
            exclusion_reason = "sin estadísticas de temporada"
        elif exclusion_reason is None and require_recent_stats and not any(
            _has_stats(player.get(key)) for key in ("last_5", "last_10", "last_15")
        ):
            exclusion_reason = "sin estadísticas recientes"

        evaluated.append(
            {
                "player_id": player.get("player_id"),
                "name": player.get("name"),
                "team": (player.get("team") or {}).get("abbreviation"),
                "game_id": game_id,
                "opponent": (player.get("opponent") or {}).get("abbreviation"),
                "plays_today": bool(player.get("plays_today")),
                "availability_status": status or None,
                "combined_availability_status": combined_status,
                "availability_available": available,
                "available_confirmed": available_confirmed,
                "source_conflict": conflict,
                "availability_basis": availability_basis,
                "availability_note": availability_note,
                "recent_games": len(recent_games),
                "exclusion_reason": exclusion_reason,
                "eligible": exclusion_reason is None,
            }
        )
        if exclusion_reason:
            reason_counts[exclusion_reason] = reason_counts.get(exclusion_reason, 0) + 1
        else:
            statistical = statistical_analysis(player, config)
            if statistical is not None:
                selection_status = NOT_OFFICIAL
                statistical_pick = True
                rejected_reason = None
            else:
                selection_status = REJECTED
                statistical_pick = False
                rejected_reason = "no supera los criterios estadísticos conservadores de muestra, consistencia y estabilidad"
            candidates.append(
                {
                    "player_id": player.get("player_id"),
                    "name": player.get("name"),
                    "team": (player.get("team") or {}).get("abbreviation"),
                    "opponent": (player.get("opponent") or {}).get("abbreviation"),
                    "game_id": game_id,
                    "home": player.get("home"),
                    "season": player.get("season"),
                    "last_5": player.get("last_5"),
                    "last_10": player.get("last_10"),
                    "last_15": player.get("last_15"),
                    "_recent_games_detail": player.get("last_15_games"),
                    "availability": player.get("availability"),
                    "availability_status": combined_status or status or None,
                    "availability_basis": availability_basis,
                    "availability_note": availability_note,
                    "statistical_pick": statistical_pick,
                    "selection_status": selection_status,
                    "rejected_reason": rejected_reason,
                    "statistical_selection": statistical,
                }
            )

    per_game: dict[str, dict[str, int]] = {}
    for item in evaluated:
        key = str(item.get("game_id")) if item.get("game_id") is not None else ""
        slot = per_game.setdefault(key, {"evaluated": 0, "eligible": 0, "excluded": 0})
        slot["evaluated"] += 1
        if item["eligible"]:
            slot["eligible"] += 1
        else:
            slot["excluded"] += 1

    result = {
        "games": games,
        "evaluated": evaluated,
        "candidates": candidates,
        "exclusion_reasons": [
            {"reason": reason, "count": count}
            for reason, count in sorted(reason_counts.items(), key=lambda pair: (-pair[1], pair[0]))
        ],
        "game_summary": _games_summary(games, players, per_game),
    }
    for candidate in candidates:
        candidate["final_pick"] = False
        candidate["selection_status"] = NOT_OFFICIAL
    _refresh_candidate_groups(result)
    return result


def _match_game_event(game: dict[str, Any], events: list[dict[str, Any]]) -> dict[str, Any] | None:
    def side_names(side: Any) -> set[str]:
        if not isinstance(side, dict):
            return set()
        return {
            normalize_name(value)
            for value in (side.get("name"), side.get("abbreviation"), side.get("city"))
            if value
        }

    away_names = side_names(game.get("away"))
    home_names = side_names(game.get("home"))
    for event in events:
        event_away = normalize_name(event.get("away_team"))
        event_home = normalize_name(event.get("home_team"))
        if event_away in away_names and event_home in home_names:
            return event
        # Fallback por abreviatura: "LAL" vs "LAL".
        away_abbr = normalize_name((game.get("away") or {}).get("abbreviation"))
        home_abbr = normalize_name((game.get("home") or {}).get("abbreviation"))
        if away_abbr and home_abbr and event_away == away_abbr and event_home == home_abbr:
            return event
    return None


def _event_side_matches_selection(game: dict[str, Any], selection: dict[str, Any]) -> bool:
    """Verifica que la selección pertenezca al partido cruzado."""
    team = normalize_name(selection.get("team"))
    if not team:
        return True
    teams = {
        normalize_name((game.get("away") or {}).get("name")),
        normalize_name((game.get("away") or {}).get("abbreviation")),
        normalize_name((game.get("home") or {}).get("name")),
        normalize_name((game.get("home") or {}).get("abbreviation")),
    }
    return team in teams


def _normalize_player_id(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if ":" in text:
        text = text.rsplit(":", 1)[-1]
    return text


def _selection_matches_player(selection: dict[str, Any], candidate: dict[str, Any]) -> bool:
    selection_player = _normalize_player_id(selection.get("player_id"))
    candidate_player = _normalize_player_id(candidate.get("player_id"))
    if selection_player is not None and candidate_player is not None:
        if selection_player == candidate_player:
            return True
    selection_name = normalize_name(selection.get("player"))
    candidate_name = normalize_name(candidate.get("name"))
    return bool(selection_name) and selection_name == candidate_name


def build_data_gaps(candidates: list[dict[str, Any]], freshness: dict[str, Any]) -> dict[str, Any]:
    return {
        "feed": freshness,
        "availability_context_pending": [
            {
                "player_id": candidate.get("player_id"),
                "name": candidate.get("name"),
                "game_id": candidate.get("game_id"),
            }
            for candidate in candidates
            if candidate.get("availability_status") in {"unknown", "desconocido", None}
        ],
    }


def write_outputs(
    root: Path | None,
    data: dict[str, Any],
    result: dict[str, Any],
    config: dict[str, Any],
    warnings: list[str],
    dry_run: bool = False,
    paths: dict[str, Any] | None = None,
    freshness: dict[str, Any] | None = None,
) -> dict[str, Path]:
    if dry_run:
        return {}

    resolved = paths or resolve_paths(root)
    report_dir = resolved["reports_dir"]
    report_dir.mkdir(parents=True, exist_ok=True)
    date = str(data.get("date") or datetime.now(timezone.utc).date().isoformat())
    generated_at = data.get("generated_at_utc") or datetime.now(timezone.utc).isoformat()
    evaluated = result.get("evaluated") or []
    candidates = result.get("candidates") or []
    excluded = sum(1 for item in evaluated if item.get("exclusion_reason"))
    # Se derivan siempre de `candidates` para que la separación sea coherente
    # y no se pierdan candidatos elegibles por límites de presentación.
    candidate_summary = result.get("candidate_summary") or {
        "total": len(candidates),
    }
    data_gaps = build_data_gaps(candidates, freshness or feed_freshness(data))

    candidates_path = resolved["candidates"]
    candidates_path.write_text(
        json.dumps(
            {
                "generated_at_utc": generated_at,
                "date": date,
                "timezone": data.get("timezone"),
                "jornada_status": data.get("jornada_status"),
                "requested_date": data.get("requested_date"),
                "config": config,
                "warnings": warnings,
                "data_gaps": data_gaps,
                "candidate_summary": candidate_summary,
                "games": result.get("game_summary") or [],
                "exclusion_reasons": result.get("exclusion_reasons") or [],
                "evaluated": evaluated,
                "candidates": candidates,
                "statistical_picks": result.get("statistical_picks") or [],
                "rejected": result.get("rejected") or [],
            },
            indent=2,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )

    report_path = report_dir / f"bet-report-{date}.md"
    lines = [
        "# BET NBA Analyst - Reporte",
        "",
        "Criterio conservador: no se inventan probabilidades, líneas ni datos faltantes.",
        "La selección es exclusivamente estadística y contextual.",
        "",
        f"Generado (UTC): {generated_at}",
        f"Jornada: {date}",
        f"Zona horaria de selección: {data.get('timezone') or 'America/Lima'}",
        f"Estado de jornada: {data.get('jornada_status') or 'hoy'}",
        f"Partidos: {len(result.get('games') or [])}",
        f"Jugadores evaluados: {len(evaluated)}",
        f"Candidatos auditados: {len(candidates)}",
        f"Picks estadísticos: {candidate_summary.get('statistical_picks', 0)}",
        f"Descartados estadísticamente: {candidate_summary.get('rejected', 0)}",
        f"Excluidos: {excluded}",
        "",
        "## Partidos y cobertura",
        "",
    ]
    games = result.get("game_summary") or []
    if not games:
        lines.append("Sin partidos en la jornada.")
    for game in games:
        lines.append(
            f"- {game.get('matchup')} ({game.get('game_id')}) | estado {game.get('status')} | "
            f"evaluados {game.get('evaluated')} | elegibles {game.get('eligible')} | "
            f"excluidos {game.get('excluded')}"
        )

    lines.extend(["", "## Resumen de exclusiones", ""])
    reasons = result.get("exclusion_reasons") or []
    if not reasons:
        lines.append("Sin exclusiones.")
    for item in reasons:
        lines.append(f"- {item.get('reason')}: {item.get('count')}")

    lines.extend(["", "## Datos pendientes y faltantes", ""])
    if data_gaps["feed"].get("fresh"):
        lines.append("- Feed: actualizado dentro de los últimos 15 minutos.")
    else:
        lines.append(
            f"- Feed: frescura no confirmada ({data_gaps['feed'].get('age_seconds')} segundos desde la actualización)."
        )
    lines.append(
        f"- Disponibilidad con contexto pendiente: "
        f"{len(data_gaps['availability_context_pending'])} candidatos."
    )

    statistical_picks = result.get("statistical_picks") or []
    rejected = result.get("rejected") or []

    def _statistical_pick_line(candidate: dict[str, Any]) -> str:
        selection = candidate.get("statistical_selection") or {}
        market = selection.get("market")
        side = selection.get("side")
        line_value = selection.get("suggested_line")
        l5 = selection.get("l5") or {}
        l10 = selection.get("l10") or {}
        l15 = selection.get("l15") or {}
        return (
            f"- {candidate['name']} ({candidate['team']} vs {candidate['opponent']}) | "
            f"{market} {side} {line_value:g} (línea estadística sugerida, no línea de mercado) | "
            f"L5 {l5.get('hits')}/{l5.get('games')} ({(l5.get('rate') or 0):.0%}) | "
            f"L10 {l10.get('hits')}/{l10.get('games')} ({(l10.get('rate') or 0):.0%}) | "
            f"L15 {l15.get('hits')}/{l15.get('games')} ({(l15.get('rate') or 0):.0%}) | "
            f"promedio {selection.get('average')} | mediana {selection.get('median')} | "
            f"desviación {selection.get('deviation')} | minutos {selection.get('minutes_average')} | "
            f"confianza {selection.get('confidence')} | "
            f"estado {candidate.get('selection_status')}"
        )

    lines.extend(["", "## Selecciones descartadas estadísticamente", ""])
    if not rejected:
        lines.append("Sin selecciones descartadas estadísticamente.")
    for candidate in rejected:
        lines.append(
            f"- {candidate['name']} ({candidate['team']} vs {candidate['opponent']}) | "
            f"{candidate.get('rejected_reason')}"
        )

    lines.extend(["", "## Jugadores evaluados", ""])
    for item in evaluated:
        status = "elegible" if item.get("eligible") else f"excluido: {item.get('exclusion_reason')}"
        basis = item.get("availability_basis") or "reporte"
        note = item.get("availability_note")
        note_text = f" — {note}" if note else ""
        lines.append(
            f"- {item.get('name')} ({item.get('team')} vs {item.get('opponent')}) | "
            f"disponibilidad {item.get('availability_status') or 'desconocida'} [{basis}]{note_text} | {status}"
        )

    if warnings:
        lines.extend(["", "## Avisos", ""])
        lines.extend(f"- {warning}" for warning in warnings)
    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    history_path = resolved["history"]
    history_path.parent.mkdir(parents=True, exist_ok=True)
    history_entry = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "data_generated_at_utc": generated_at,
        "date": date,
        "games": len(result.get("games") or []),
        "evaluated": len(evaluated),
        "candidates": len(candidates),
        "excluded": excluded,
        "exclusion_reasons": reasons,
        "candidate_summary": candidate_summary,
        "statistical_picks": len(result.get("statistical_picks") or []),
        "rejected": len(result.get("rejected") or []),
        "warnings": warnings,
    }
    with history_path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(history_entry, ensure_ascii=False) + "\n")

    return {
        "candidates": candidates_path,
        "report": report_path,
        "history": history_path,
    }


def acquire_lock(root: Path, lock_path: Path | None = None) -> Path:
    """Bloqueo de ejecución compartido por `bet-nba-analyst` y `bet-analisis`."""
    target = lock_path or resolve_paths(root)["lock"]
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError as error:
        raise RuntimeError(
            f"Otra ejecución de bet-nba-analyst/bet-analisis está en curso: {target}"
        ) from error
    try:
        os.write(fd, f"{os.getpid()} {datetime.now(timezone.utc).isoformat()}\n".encode("utf-8"))
    finally:
        os.close(fd)
    return target


def release_lock(lock_path: Path) -> None:
    try:
        lock_path.unlink()
    except FileNotFoundError:
        pass


def feed_freshness(data: dict[str, Any], now: datetime | None = None) -> dict[str, Any]:
    """Evalúa frescura del feed sin descartar datos reales si están disponibles."""
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone.utc)
    generated_text = str(data.get("generated_at_utc") or "").strip()
    generated_at: datetime | None = None
    if generated_text:
        try:
            generated_at = datetime.fromisoformat(generated_text.replace("Z", "+00:00"))
            if generated_at.tzinfo is None:
                generated_at = generated_at.replace(tzinfo=timezone.utc)
        except ValueError:
            generated_at = None
    age_seconds = (
        int((current - generated_at.astimezone(timezone.utc)).total_seconds())
        if generated_at is not None
        else None
    )
    fresh = age_seconds is not None and 0 <= age_seconds <= 15 * 60
    return {
        "fresh": fresh,
        "generated_at_utc": generated_text or None,
        "age_seconds": age_seconds,
        "max_age_seconds": 15 * 60,
    }


def refresh_default_feed(root: Path, data_path: Path) -> tuple[bool, str | None]:
    """Regenera el feed de jornada antes de analizar el feed local por defecto."""
    generator = root / "scripts" / "generar_datos_nba.py"
    if not generator.exists():
        return False, f"No existe el generador NBA: {generator}"
    try:
        completed = subprocess.run(
            [sys.executable, str(generator)],
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=600,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return False, "La actualización del feed NBA excedió el tiempo límite; se conserva el feed local."
    except OSError as error:
        return False, f"No se pudo actualizar el feed NBA: {error}; se conserva el feed local."
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()
        suffix = f" ({detail[-500:]})" if detail else ""
        return False, f"La actualización del feed NBA falló; se conserva el feed local{suffix}"
    if not data_path.exists():
        return False, "El generador terminó, pero no creó public/datos.json; se conserva el feed local."
    return True, None


def run(
    *,
    root: Path | None = None,
    config_path: Path | None = None,
    data_path: Path | None = None,
    dry_run: bool = False,
    client: Any = None,
) -> dict[str, Any]:
    """Ejecuta el flujo completo. Punto de entrada único para Skill y comando."""
    root_value = (root or resolve_root()).expanduser().resolve()
    paths = resolve_paths(root_value)
    if config_path is not None:
        paths["config"] = Path(config_path).expanduser().resolve()
    if data_path is not None:
        paths["data"] = Path(data_path).expanduser().resolve()

    config_state = config_file_status(paths["config"])
    config, created = load_or_create_config(paths["config"])
    warnings: list[str] = []
    if created:
        warnings.append(
            "Falta bet_config.json: se usó la configuración segura por defecto "
            f"({paths['config']})."
        )
    elif config_state == "invalid":
        warnings.append(
            f"bet_config.json inválido en {paths['config']}: se usaron valores seguros por defecto."
        )
    elif config_state == "unreadable":
        warnings.append(
            f"bet_config.json ilegible en {paths['config']}: se usaron valores seguros por defecto."
        )

    lock_path = None
    if not dry_run:
        lock_path = acquire_lock(root_value, paths["lock"])
    freshness: dict[str, Any] = {
        "fresh": False,
        "generated_at_utc": None,
        "age_seconds": None,
        "max_age_seconds": 15 * 60,
    }

    try:
        feed_refreshed = False
        feed_refresh_warning: str | None = None
        if not dry_run and data_path is None and not os.getenv("BET_DATA_PATH"):
            feed_refreshed, feed_refresh_warning = refresh_default_feed(root_value, paths["data"])
            if feed_refresh_warning:
                warnings.append(feed_refresh_warning)

        data = load_data(paths["data"])
        freshness = feed_freshness(data)
        if not freshness["fresh"]:
            age = freshness["age_seconds"]
            age_text = f"{age // 60} minutos" if isinstance(age, int) else "timestamp inválido"
            warnings.append(
                f"Frescura del feed no confirmada (edad {age_text}; máximo 15 minutos). "
                "Se conserva el método conservador y se marcan como pendientes los datos no confirmados."
            )
        result = evaluate_players(data, config)

        outputs = (
            {}
            if dry_run
            else write_outputs(
                root_value,
                data,
                result,
                config,
                warnings,
                dry_run=False,
                paths=paths,
                freshness=freshness,
            )
        )
    finally:
        if lock_path is not None:
            release_lock(lock_path)

    evaluated = result["evaluated"]
    return {
        "date": data.get("date"),
        "jornada_status": data.get("jornada_status"),
        "requested_date": data.get("requested_date"),
        "feed_generated_at_utc": data.get("generated_at_utc"),
        "feed_refreshed": feed_refreshed,
        "feed_freshness": freshness,
        "games": len(result["games"]),
        "evaluated": len(evaluated),
        "candidates": len(result["candidates"]),
        "candidate_summary": result["candidate_summary"],
        "statistical_picks": len(result["statistical_picks"]),
        "rejected": len(result["rejected"]),
        "excluded": sum(1 for item in evaluated if item.get("exclusion_reason")),
        "exclusion_reasons": result["exclusion_reasons"],
        "warnings": warnings,
        "paths": {key: str(value) for key, value in paths.items()},
        "outputs": {key: str(value) for key, value in outputs.items()},
        "dry_run": dry_run,
        "result": result,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Genera datos auxiliares NBA para Claude; no selecciona picks oficiales.")
    parser.add_argument("--data", type=Path, default=None, help="Ruta a datos.json")
    parser.add_argument("--config", type=Path, default=None, help="Ruta a bet_config.json")
    parser.add_argument("--dry-run", action="store_true", help="No escribe archivos ni consulta fuentes externas")
    args = parser.parse_args(argv)

    payload = run(config_path=args.config, data_path=args.data, dry_run=args.dry_run)
    result = payload.pop("result")
    payload["players_by_game"] = [
        {
            "game_id": game.get("game_id"),
            "matchup": game.get("matchup"),
            "players": game.get("players"),
            "evaluated": game.get("evaluated"),
            "eligible": game.get("eligible"),
            "excluded": game.get("excluded"),
        }
        for game in result.get("game_summary") or []
    ]
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
