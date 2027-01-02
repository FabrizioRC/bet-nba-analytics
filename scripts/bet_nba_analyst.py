from __future__ import annotations

import argparse
import json
import os
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_CONFIG: dict[str, Any] = {
    "conservative": True,
    "min_recent_games": 5,
    "max_candidates": None,
    "markets": ["PTS", "REB", "AST", "PRA", "PR", "PA", "RA"],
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
    # Los `Unknown` con uso reciente verificable entran al análisis estadístico y
    # a la lista de candidatos, pero SIEMPRE conservan su estado `Unknown` y
    # quedan como `pending_verification`: nunca son picks oficiales ni
    # `Available` hasta confirmar disponibilidad actual.
    "allow_verified_unknown": True,
    "min_games_last_10": 8,
    "min_starter_rate_last_10": 0.6,
    "require_season_stats": True,
    "require_recent_stats": True,
    "prop_line": {"enabled": True, "timeout_seconds": 30},
}

CANDIDATE_STATUS_CONFIRMED = "confirmed"
CANDIDATE_STATUS_PENDING = "pending_verification"
CANDIDATE_STATUS_LABELS = {
    CANDIDATE_STATUS_CONFIRMED: "disponibilidad confirmada (pick oficial elegible)",
    CANDIDATE_STATUS_PENDING: "pendiente de verificación (sin recomendación de apuesta)",
}

# Mercados BET -> mercado PropLine. PTS/REB/AST/PRA/PR/RA tienen mercado
# equivalente en PropLine; PA no tiene mercado directo (se deja sin cuotas,
# nunca se inventa ni se aproxima con otro mercado).
MARKET_TO_PROPLINE = {
    "PTS": "player_points",
    "REB": "player_rebounds",
    "AST": "player_assists",
    "PRA": "player_points_rebounds_assists",
    "PR": "player_points_rebounds",
    "RA": "player_rebounds_assists",
}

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
    confirmed = [c for c in candidates if c.get("candidate_status") == CANDIDATE_STATUS_CONFIRMED]
    pending = [c for c in candidates if c.get("candidate_status") == CANDIDATE_STATUS_PENDING]
    result["candidates_confirmed"] = confirmed
    result["candidates_pending_verification"] = pending
    result["candidate_summary"] = {
        "total": len(candidates),
        "confirmed": len(confirmed),
        "pending_verification": len(pending),
        "official_picks": len(confirmed),
        "recommendable_bets": len(confirmed),
    }


def evaluate_players(data: dict[str, Any], config: dict[str, Any]) -> dict[str, Any]:
    """Evalúa TODOS los jugadores del feed, con o sin cuotas PropLine.

    El análisis es puramente estadístico/disponibilidad: no depende de PropLine.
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
            # `pending_verification` si hay evidencia real de uso reciente y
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
            # Un candidato solo es `confirmed` si su disponibilidad está
            # confirmada explícitamente (`Available` real, `pick_eligible`).
            # `Unknown` verificado queda `pending_verification`: conserva su
            # estado y no es pick oficial ni recomendación de apuesta.
            is_confirmed = combined_status == "available" or status in {"available", "active"}
            if pick_eligible is not None and pick_eligible is False:
                is_confirmed = False
            candidate_status = (
                CANDIDATE_STATUS_CONFIRMED if is_confirmed else CANDIDATE_STATUS_PENDING
            )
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
                    "availability": player.get("availability"),
                    "availability_status": combined_status or status or None,
                    "availability_basis": availability_basis,
                    "availability_note": availability_note,
                    "candidate_status": candidate_status,
                    "pick_official": is_confirmed,
                    "bet_recommendation": is_confirmed,
                    "verification_required": not is_confirmed,
                    "verification_reason": None
                    if is_confirmed
                    else "estado Unknown: se requiere confirmación actual de disponibilidad antes de recomendar apuesta",
                    "odds": None,
                    "odds_status": "sin cuotas consultadas" if not (config.get("prop_line") or {}).get("enabled", True) else "pendiente",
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
        # PropLine usa identificadores como `nba:203932`.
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


def attach_prop_line_odds(
    result: dict[str, Any],
    config: dict[str, Any],
    client: Any = None,
    warnings: list[str] | None = None,
) -> list[str]:
    """Integra cuotas PropLine DESPUÉS del análisis estadístico.

    Cruza por:
    - partido: `game_id` del candidato -> evento PropLine por equipos;
    - jugador: `player_id` o nombre normalizado;
    - mercado: `MARKET_TO_PROPLINE[market]` exacto.
    Si no hay cuota para un candidato, `odds` queda `None` y `odds_status`
    explica el motivo; nunca se inventan líneas ni probabilidades.
    """
    warnings = warnings if warnings is not None else []
    prop_config = config.get("prop_line") or {}
    if not prop_config.get("enabled", True):
        for candidate in result.get("candidates") or []:
            candidate["odds_status"] = "PropLine deshabilitado"
        return warnings
    if client is None:
        for candidate in result.get("candidates") or []:
            candidate["odds_status"] = "cliente PropLine no disponible"
        return warnings

    timeout = int(prop_config.get("timeout_seconds", 30))
    try:
        events = client.fetch_events(timeout=timeout)
    except Exception as error:  # noqa: BLE001
        warnings.append(f"PropLine no disponible: {error}")
        for candidate in result.get("candidates") or []:
            candidate["odds_status"] = "PropLine no disponible"
        return warnings

    games_by_id = {str(game.get("game_id")): game for game in result.get("games") or [] if game.get("game_id") is not None}
    odds_by_game: dict[str, list[dict[str, Any]]] = {}
    odds_events: dict[str, dict[str, Any]] = {}
    for game_id, game in games_by_id.items():
        event = _match_game_event(game, events)
        if event is None:
            continue
        event_id = str(event.get("id"))
        odds_events[game_id] = event
        try:
            odds = client.fetch_odds(event_id, timeout=timeout)
        except Exception as error:  # noqa: BLE001
            warnings.append(
                f"PropLine sin cuotas para {event.get('away_team')} @ {event.get('home_team')}: {error}"
            )
            continue
        odds_by_game[game_id] = client.normalize_odds(odds)

    markets_config = list(config.get("markets") or DEFAULT_CONFIG["markets"])
    for candidate in result.get("candidates") or []:
        raw_game_id = candidate.get("game_id")
        game_id = str(raw_game_id) if raw_game_id is not None else ""
        game = games_by_id.get(game_id)
        selections = odds_by_game.get(game_id, [])
        if not selections:
            # Sin cuotas por game_id: intentar localizar el partido por equipos
            # (algunos feeds no traen game_id o usan otro identificador).
            team_abbr = normalize_name(candidate.get("team"))
            opponent_abbr = normalize_name(candidate.get("opponent"))
            for fallback_id, fallback_game in games_by_id.items():
                if fallback_id == game_id or not team_abbr or not opponent_abbr:
                    continue
                sides = {
                    normalize_name((fallback_game.get("away") or {}).get("abbreviation")),
                    normalize_name((fallback_game.get("home") or {}).get("abbreviation")),
                }
                if sides == {team_abbr, opponent_abbr}:
                    game = fallback_game
                    game_id = fallback_id
                    selections = odds_by_game.get(game_id, [])
                    break
        if game is None:
            candidate["odds_status"] = "candidato sin partido en juegos"
            continue
        if game_id not in odds_events:
            candidate["odds_status"] = "sin evento PropLine para el partido"
            continue
        if not selections:
            candidate["odds_status"] = "sin cuotas PropLine para el partido"
            continue
        attached: dict[str, list[dict[str, Any]]] = {}
        for market in markets_config:
            prop_market = MARKET_TO_PROPLINE.get(market)
            if prop_market is None:
                continue
            matches = [
                selection
                for selection in selections
                if selection.get("market") == prop_market
                and _selection_matches_player(selection, candidate)
                and _event_side_matches_selection(game, selection)
            ]
            if matches:
                attached[market] = matches
        candidate["odds"] = attached or None
        candidate["odds_status"] = "ok" if attached else "jugador sin cuotas en los mercados consultados"

    return warnings


def _odds_text(odds: Any) -> str:
    if not odds:
        return "sin cuotas (sin datos de PropLine)"
    parts: list[str] = []
    for market, selections in odds.items():
        for selection in selections:
            price = selection.get("price_american")
            decimal = selection.get("price_decimal")
            price_text = f"{price:+g}" if isinstance(price, (int, float)) else "n/d"
            decimal_text = f"{decimal:g}" if isinstance(decimal, (int, float)) else "n/d"
            parts.append(
                f"{market} {selection.get('side') or '?'} {selection.get('line')} "
                f"({price_text} / {decimal_text}) {selection.get('bookmaker') or '?'}"
            )
    return "; ".join(parts)


def write_outputs(
    root: Path | None,
    data: dict[str, Any],
    result: dict[str, Any],
    config: dict[str, Any],
    warnings: list[str],
    dry_run: bool = False,
    paths: dict[str, Any] | None = None,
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
    # aunque `candidates` se modifique (p. ej. `max_candidates`).
    confirmed = [c for c in candidates if c.get("candidate_status") == CANDIDATE_STATUS_CONFIRMED]
    pending = [c for c in candidates if c.get("candidate_status") == CANDIDATE_STATUS_PENDING]
    candidate_summary = result.get("candidate_summary") or {
        "total": len(candidates),
        "confirmed": len(confirmed),
        "pending_verification": len(pending),
        "official_picks": len(confirmed),
        "recommendable_bets": len(confirmed),
    }

    candidates_path = resolved["candidates"]
    candidates_path.write_text(
        json.dumps(
            {
                "generated_at_utc": generated_at,
                "date": date,
                "config": config,
                "warnings": warnings,
                "candidate_status_labels": CANDIDATE_STATUS_LABELS,
                "candidate_summary": candidate_summary,
                "games": result.get("game_summary") or [],
                "exclusion_reasons": result.get("exclusion_reasons") or [],
                "evaluated": evaluated,
                "candidates": candidates,
                "candidates_confirmed": confirmed,
                "candidates_pending_verification": pending,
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
        "Criterio conservador: no se inventan probabilidades, cuotas ni datos faltantes. "
        "Cuotas PropLine integradas después del análisis estadístico.",
        "Los candidatos con estado `Unknown` verificado se mantienen como "
        "PENDIENTES DE VERIFICACIÓN: conservan su estado Unknown, no son pick oficial, "
        "no son Available y no llevan recomendación de apuesta hasta confirmar disponibilidad.",
        "",
        f"Generado (UTC): {generated_at}",
        f"Jornada: {date}",
        f"Partidos: {len(result.get('games') or [])}",
        f"Jugadores evaluados: {len(evaluated)}",
        f"Candidatos: {len(candidates)} "
        f"(confirmados {candidate_summary.get('confirmed', 0)} · "
        f"pendientes de verificación {candidate_summary.get('pending_verification', 0)})",
        f"Picks oficiales (solo confirmados): {candidate_summary.get('official_picks', 0)}",
        f"Recomendaciones de apuesta: {candidate_summary.get('recommendable_bets', 0)}",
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

    def _candidate_line(candidate: dict[str, Any]) -> str:
        line = (
            f"- {candidate['name']} ({candidate['team']} vs {candidate['opponent']}) | "
            f"disponibilidad {candidate.get('availability_status') or 'desconocida'} "
            f"[{candidate.get('availability_basis') or 'reporte'}] | "
            f"temporada {candidate['season']} | últimos 5 {candidate['last_5']} | "
            f"últimos 10 {candidate['last_10']} | cuotas {_odds_text(candidate.get('odds'))} | "
            f"estado cuotas: {candidate.get('odds_status')}"
        )
        if candidate.get("verification_required"):
            line += (
                " | NO RECOMENDAR APUESTA: pendiente de verificación actual de "
                "disponibilidad (estado Unknown)"
            )
        return line

    lines.extend(["", "## Candidatos con disponibilidad confirmada (pick oficial)", ""])
    if not confirmed:
        lines.append("Sin candidatos con disponibilidad confirmada.")
    for candidate in confirmed:
        lines.append(_candidate_line(candidate))

    lines.extend(["", "## Candidatos pendientes de verificación (sin recomendación de apuesta)", ""])
    if not pending:
        lines.append("Sin candidatos pendientes de verificación.")
    for candidate in pending:
        lines.append(_candidate_line(candidate))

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
        "candidates_confirmed": len(confirmed),
        "candidates_pending_verification": len(pending),
        "candidates_with_odds": sum(1 for candidate in candidates if candidate.get("odds")),
        "candidates_without_odds": sum(1 for candidate in candidates if not candidate.get("odds")),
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
    data = load_data(paths["data"])
    result = evaluate_players(data, config)
    max_candidates = config.get("max_candidates")
    if isinstance(max_candidates, int) and max_candidates > 0:
        result["candidates"] = result["candidates"][:max_candidates]
        _refresh_candidate_groups(result)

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

    try:
        if not dry_run:
            if (config.get("prop_line") or {}).get("enabled", True):
                if client is None:
                    try:
                        import propline_client  # type: ignore
                    except Exception as error:  # noqa: BLE001
                        warnings.append(f"No se pudo cargar el cliente PropLine: {error}")
                        client = None
                    else:
                        client = propline_client
                warnings = attach_prop_line_odds(result, config, client, warnings)
            else:
                for candidate in result["candidates"]:
                    candidate["odds_status"] = "PropLine deshabilitado"
        else:
            for candidate in result["candidates"]:
                candidate["odds_status"] = "dry-run: cuotas no consultadas"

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
            )
        )
    finally:
        if lock_path is not None:
            release_lock(lock_path)

    evaluated = result["evaluated"]
    return {
        "date": data.get("date"),
        "games": len(result["games"]),
        "evaluated": len(evaluated),
        "candidates": len(result["candidates"]),
        "candidate_summary": result["candidate_summary"],
        "candidates_confirmed": len(result["candidates_confirmed"]),
        "candidates_pending_verification": len(result["candidates_pending_verification"]),
        "excluded": sum(1 for item in evaluated if item.get("exclusion_reason")),
        "exclusion_reasons": result["exclusion_reasons"],
        "candidates_with_odds": sum(1 for candidate in result["candidates"] if candidate.get("odds")),
        "warnings": warnings,
        "paths": {key: str(value) for key, value in paths.items()},
        "outputs": {key: str(value) for key, value in outputs.items()},
        "dry_run": dry_run,
        "result": result,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Analiza la jornada NBA para BET sin inventar datos.")
    parser.add_argument("--data", type=Path, default=None, help="Ruta a datos.json")
    parser.add_argument("--config", type=Path, default=None, help="Ruta a bet_config.json")
    parser.add_argument("--dry-run", action="store_true", help="No escribe archivos ni cuotas")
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
