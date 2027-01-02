"""Helpers to build the public Claude feed (datos.json + resumen.txt).

Pure functions only: no network, no Supabase, no filesystem. The generator
(`scripts/generar_datos_nba.py`) feeds them real rows and the Next.js live route
(`src/app/api/datos/route.ts`) mirrors the same shape from Supabase.
"""

from __future__ import annotations

from typing import Any

from feed_quality import (
    RELIABILITY_CONFIRMED,
    assess_injury_note,
    availability_label,
    clean_scalar,
)
from injury_sources import (
    SOURCE_ESPN,
    SOURCE_NBA_OFFICIAL,
    build_combined_availability,
    build_feed_views,
    find_official_rows,
    index_official_report,
)

SCHEMA_VERSION = "2.1"
RECENT_GAMES_LIMIT = 15
COUNTING_MARKETS = ("PTS", "REB", "AST", "PRA", "PR", "PA", "RA")
MARKET_FIELDS = {
    "PTS": "points",
    "REB": "rebounds",
    "AST": "assists",
    "PRA": "PRA",
    "PR": "PR",
    "PA": "PA",
    "RA": "RA",
}

# ESPN player statuses -> readable Spanish label.
ESPN_STATUS_LABELS = {
    "available": "disponible",
    "active": "disponible",
    "out": "baja (out)",
    "injured reserve": "baja (injured reserve)",
    "day-to-day": "día a día",
    "questionable": "duda (questionable)",
    "doubtful": "duda (doubtful)",
    "probable": "probable",
    "suspended": "suspendido",
    "not with team": "no con el equipo",
    "personal leave": "permiso personal",
}


def number_or_none(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number in (float("inf"), float("-inf")):
        return None
    return round(number, 2)


def integer_or_none(value: Any) -> int | None:
    number = number_or_none(value)
    return int(number) if number is not None else None


def average(values: list[float | None]) -> float | None:
    clean = [value for value in values if value is not None]
    if not clean:
        return None
    return round(sum(clean) / len(clean), 2)


def describe_status(status: str | None) -> str:
    if not status:
        return "desconocido"
    return ESPN_STATUS_LABELS.get(status.strip().lower(), status.strip())


def is_out_status(status: str | None) -> bool:
    if not status:
        return False
    return status.strip().lower() in {"out", "injured reserve", "suspended", "not with team"}


def is_available_status(status: str | None) -> bool:
    if not status:
        return False
    return status.strip().lower() in {"available", "active"}


def market_values(row: dict[str, Any]) -> dict[str, int | None]:
    points = integer_or_none(row.get("points"))
    rebounds = integer_or_none(row.get("rebounds"))
    assists = integer_or_none(row.get("assists"))
    steals = integer_or_none(row.get("steals"))
    blocks = integer_or_none(row.get("blocks"))
    turnovers = integer_or_none(row.get("turnovers"))

    def total(*values: int | None) -> int | None:
        if any(value is None for value in values):
            return None
        return sum(value for value in values if value is not None)

    return {
        "PTS": points,
        "REB": rebounds,
        "AST": assists,
        "STL": steals,
        "BLK": blocks,
        "TOV": turnovers,
        "PRA": total(points, rebounds, assists),
        "PR": total(points, rebounds),
        "PA": total(points, assists),
        "RA": total(rebounds, assists),
    }


def performance_from_season_row(row: dict[str, Any] | None) -> dict[str, Any] | None:
    """Per-game averages for the same fields emitted in the game log."""
    if row is None:
        return None
    points = number_or_none(row.get("points_per_game"))
    rebounds = number_or_none(row.get("rebounds_per_game"))
    assists = number_or_none(row.get("assists_per_game"))
    steals = number_or_none(row.get("steals_per_game"))
    blocks = number_or_none(row.get("blocks_per_game"))
    turnovers = number_or_none(row.get("turnovers_per_game"))
    minutes = number_or_none(row.get("minutes_per_game"))
    games = integer_or_none(row.get("games_played"))

    def total(*values: float | None) -> float | None:
        if any(value is None for value in values):
            return None
        return round(sum(value for value in values if value is not None), 2)

    return {
        "games": games,
        "minutes": minutes,
        "points": points,
        "rebounds": rebounds,
        "assists": assists,
        "steals": steals,
        "blocks": blocks,
        "turnovers": turnovers,
        "PRA": total(points, rebounds, assists),
        "PR": total(points, rebounds),
        "PA": total(points, assists),
        "RA": total(rebounds, assists),
    }


def game_log_entry(
    *,
    game_id: str,
    game_date: str | None,
    team: str | None = None,
    opponent: str | None,
    is_home: bool | None,
    result: str | None,
    row: dict[str, Any],
) -> dict[str, Any]:
    """Una fila del historial. ``team`` es el equipo con el que se jugó ESE partido."""
    values = market_values(row)
    minutes = number_or_none(row.get("minutes"))
    did_not_play = bool(row.get("did_not_play")) or minutes is None
    entry: dict[str, Any] = {
        "game_id": game_id,
        "date": game_date[:10] if game_date else None,
        "team": clean_scalar(team),
        "opponent": opponent,
        "home": is_home,
        "result": result,
        "started": bool(row.get("started")),
        "minutes": minutes,
        "points": values["PTS"],
        "rebounds": values["REB"],
        "assists": values["AST"],
        "steals": values["STL"],
        "blocks": values["BLK"],
        "turnovers": values["TOV"],
        "PRA": values["PRA"],
        "PR": values["PR"],
        "PA": values["PA"],
        "RA": values["RA"],
    }
    if did_not_play:
        entry["did_not_play"] = True
    return entry


def _played(games: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        game
        for game in games
        if not game.get("did_not_play") and game.get("minutes") is not None
    ]


def summarize_window(games: list[dict[str, Any]], count: int) -> dict[str, Any] | None:
    """Average of the last N games played (DNP games are skipped)."""
    window = _played(games)[:count]
    if not window:
        return None
    summary: dict[str, Any] = {"games": len(window)}
    for field in (
        "minutes",
        "points",
        "rebounds",
        "assists",
        "steals",
        "blocks",
        "turnovers",
        "PRA",
        "PR",
        "PA",
        "RA",
    ):
        summary[field] = average([game.get(field) for game in window])
    summary["starts"] = sum(1 for game in window if game.get("started"))
    return summary


def summarize_last_games(
    games: list[dict[str, Any]],
    count: int,
) -> tuple[dict[str, Any] | None, int]:
    """Window summary over the last N entries in the log, plus DNP count inside it."""
    slot = games[:count]
    return summarize_window(slot, count), sum(1 for game in slot if game.get("did_not_play"))


def hit_rates(games: list[dict[str, Any]], line: float | None) -> dict[str, Any] | None:
    if line is None:
        return None
    played = _played(games)
    result: dict[str, Any] = {}
    for market in COUNTING_MARKETS:
        field = MARKET_FIELDS[market]
        values = [game[field] for game in played if game.get(field) is not None]

        def ratio(window: list[int]) -> str | None:
            if not window:
                return None
            return f"{sum(1 for value in window if value > line)}/{len(window)}"

        result[market] = {"last_5": ratio(values[:5]), "last_10": ratio(values[:10])}
    return result


def build_availability(
    injury: dict[str, Any] | None,
    *,
    stale_after_hours: float = 12,
    now_utc: str | None = None,
    assessment_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Disponibilidad del jugador según el último reporte de lesiones.

    ``available`` conserva su significado original (deriva solo del estado de
    ESPN). ``available_confirmed`` solo es ``True``/``False`` cuando la nota se
    contrastó y es vigente y coherente; si no, es ``None`` (no confirmado).
    """
    if not injury:
        return {
            "status": "unknown",
            "available": None,
            "available_confirmed": None,
            "detail": "Sin reporte de lesiones",
            "source": None,
            "updated_at": None,
            "previous_status": None,
            "stale": None,
            "assessment": None,
        }
    status = injury.get("status")
    stale = None
    if now_utc and injury.get("snapshot_at"):
        from datetime import datetime, timezone

        try:
            now = datetime.fromisoformat(now_utc.replace("Z", "+00:00"))
            then = datetime.fromisoformat(str(injury["snapshot_at"]).replace("Z", "+00:00"))
            if now.tzinfo is None:
                now = now.replace(tzinfo=timezone.utc)
            if then.tzinfo is None:
                then = then.replace(tzinfo=timezone.utc)
            stale = (now - then).total_seconds() / 3600 > stale_after_hours
        except ValueError:
            stale = None

    assessment = None
    available_confirmed: bool | None = None
    if is_available_status(status):
        # Sin lesión reportada: no hay nota que contrastar.
        available_confirmed = True
    else:
        context = assessment_context or {}
        assessment = assess_injury_note(
            status=status,
            reason=injury.get("reason"),
            now_utc=now_utc,
            note_published_at=injury.get("note_published_at"),
            game_day=context.get("game_day"),
            team_abbreviation=context.get("team_abbreviation"),
            upcoming_opponent=context.get("upcoming_opponent"),
            teams=context.get("teams"),
        )
        if assessment["reliability"] == RELIABILITY_CONFIRMED:
            available_confirmed = False if is_out_status(status) else None
    return {
        "status": status,
        "available": is_available_status(status),
        "available_confirmed": available_confirmed,
        "detail": describe_status(status),
        "designation": injury.get("designation"),
        "reason": injury.get("reason"),
        "source": injury.get("source"),
        "source_url": injury.get("source_url"),
        "updated_at": injury.get("snapshot_at"),
        "previous_status": injury.get("previous_status"),
        "stale": stale,
        "assessment": assessment,
    }


def latest_injury_by_player(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Latest snapshot per player; keeps the previous one for context."""
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        player_id = row.get("player_id")
        if not player_id:
            continue
        grouped.setdefault(player_id, []).append(row)
    result: dict[str, dict[str, Any]] = {}
    for player_id, snapshots in grouped.items():
        ordered = sorted(snapshots, key=lambda item: item.get("snapshot_at") or "", reverse=True)
        latest = dict(ordered[0])
        latest["previous_status"] = ordered[1].get("status") if len(ordered) > 1 else None
        result[player_id] = latest
    return result


def _official_row_from_snapshot(row: dict[str, Any]) -> dict[str, Any]:
    """Reconstruye la fila oficial (partido/equipo/fecha) desde `raw_payload`."""
    payload = row.get("raw_payload") if isinstance(row.get("raw_payload"), dict) else {}
    inner = payload.get("row") if isinstance(payload.get("row"), dict) else {}
    report = payload.get("report") if isinstance(payload.get("report"), dict) else {}
    return {
        "player_name": inner.get("player_name"),
        "team": inner.get("team"),
        "status": inner.get("status") or row.get("status"),
        "reason": inner.get("reason") if inner.get("reason") is not None else row.get("reason"),
        "game_date": inner.get("game_date"),
        "game_time_et": inner.get("game_time_et"),
        "matchup": inner.get("matchup"),
        "away_abbr": inner.get("away_abbr"),
        "home_abbr": inner.get("home_abbr"),
        "report_published_at": report.get("report_published_at") or row.get("snapshot_at"),
        "source_url": report.get("source_url") or row.get("source_url"),
        "report_time_et": report.get("report_time_et"),
        "invalid_for_game": False,
    }


def combine_availability(
    espn_row: dict[str, Any] | None,
    official_rows: list[dict[str, Any]] | None = None,
    *,
    player: dict[str, Any] | None = None,
    game: dict[str, Any] | None = None,
    game_day: str | None = None,
    now_utc: str | None = None,
) -> dict[str, Any]:
    """Vista de disponibilidad combinada (ESPN + NBA Official).

    Devuelve los campos de `build_availability` más los campos aditivos de la
    fuente oficial: `sources`, `confidence`, `conflict`, `conflict_reason`,
    `availability_status`, `presence`, `validation_notes` y `pick_eligible`.

    - Un `Available` solo queda confirmado (`available_confirmed=True`,
      `pick_eligible=True`) si una fuente primaria explícita lo dice, la fila
      es válida para el partido y es vigente (no desactualizada).
    - Si las fuentes discrepan, el estado queda `Unknown`, `conflict=True` y
      `pick_eligible=False`.
    - Sin ninguna fila, `Unknown` y `available_confirmed=None` (compat).
    """
    base = build_availability(espn_row, now_utc=now_utc, stale_after_hours=12,
                              assessment_context={"game_day": game_day,
                                                  "team_abbreviation": (player or {}).get("team", {}).get("abbreviation") if isinstance((player or {}).get("team"), dict) else None,
                                                  "upcoming_opponent": (player or {}).get("opponent", {}).get("abbreviation") if isinstance((player or {}).get("opponent"), dict) else None})
    official = None
    report_meta = None
    if official_rows:
        official = _official_row_from_snapshot(official_rows[0])
        report_meta = {
            "report_published_at": official.get("report_published_at"),
            "source_url": official.get("source_url"),
            "report_time_et": official.get("report_time_et"),
            "matchups": [
                {"matchup": r.get("matchup"), "away_abbr": r.get("away_abbr"), "home_abbr": r.get("home_abbr")}
                for r in official_rows
            ],
        }
    espn = None
    if espn_row is not None:
        espn = {
            "status": espn_row.get("status"),
            "designation": espn_row.get("designation") if espn_row.get("designation") is not None else espn_row.get("status"),
            "reason": espn_row.get("reason"),
            "source_url": espn_row.get("source_url"),
            "snapshot_at": espn_row.get("snapshot_at"),
            "note_published_at": espn_row.get("note_published_at"),
            "freshness": (base.get("assessment") or {}).get("freshness") if base.get("assessment") else None,
            "reliability": (base.get("assessment") or {}).get("reliability") if base.get("assessment") else None,
            "reported": espn_row.get("status") not in (None, "Unknown"),
        }
    combined = build_combined_availability(
        espn=espn,
        official=official,
        official_report=report_meta,
        player=player,
        game=game,
        game_day=game_day,
        now_utc=now_utc,
    )
    # Combinar con los campos originales: los consumidores actuales siguen
    # leyendo `status`, `available`, `detail`, `source`... y el estado combinado
    # se expone en `availability_status` (y en `combined_status`).
    return {
        **base,
        "availability_status": combined["status"],
        "combined_status": combined["status"],
        # `available` mantiene su significado original (solo ESPN). El estado
        # combinado y la confirmación viven en `availability_status` y
        # `available_confirmed`; un conflicto deja `available_confirmed=False`.
        "available_confirmed": combined["available_confirmed"],
        "confidence": combined["confidence"],
        "presence": combined["presence"],
        "conflict": combined["conflict"],
        "conflict_reason": combined["conflict_reason"],
        "pick_eligible": combined["pick_eligible"],
        "sources": combined["sources"],
        "validation_notes": combined["validation_notes"],
        "freshness": combined["freshness"],
        "reliability": combined["reliability"],
        # Paridad con el feed live: estados crudos de cada fuente.
        "espn_status": (espn_row or {}).get("status"),
        "official_status": (official or {}).get("status"),
        "official_matchup": (official or {}).get("matchup"),
        "official_game_date": (official or {}).get("game_date"),
    }


def build_injuries_section(
    rows: list[dict[str, Any]],
    *,
    now_utc: str | None = None,
    game_day: str | None = None,
    teams: list[dict[str, Any]] | None = None,
    upcoming_opponents: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Jugadores con un reporte real (out/doubtful/questionable/probable...).

    Cada reporte incluye ``assessment``: contraste entre el estado de ESPN, el
    texto de la nota, su fecha de publicación (si existe) y el partido al que
    se refiere. ``upcoming_opponents`` mapea abreviatura de equipo -> rival de hoy.
    """
    latest = latest_injury_by_player(rows)
    reports: list[dict[str, Any]] = []
    for row in latest.values():
        status = row.get("status")
        if is_available_status(status):
            continue
        team_abbreviation = row.get("team_abbreviation")
        assessment = assess_injury_note(
            status=status,
            reason=row.get("reason"),
            now_utc=now_utc,
            note_published_at=row.get("note_published_at"),
            game_day=game_day,
            team_abbreviation=team_abbreviation,
            upcoming_opponent=(upcoming_opponents or {}).get(team_abbreviation or ""),
            teams=teams,
        )
        reports.append(
            {
                "name": row.get("name"),
                "player_id": row.get("external_id"),
                "team": team_abbreviation,
                "status": status,
                "detail": describe_status(status),
                "reason": row.get("reason"),
                "updated_at": row.get("snapshot_at"),
                "source": row.get("source"),
                "assessment": assessment,
            }
        )
    reports.sort(key=lambda item: (str(item.get("team") or ""), str(item.get("name") or "")))
    return reports


def build_team_section(
    *,
    team: dict[str, Any],
    recent_games: list[dict[str, Any]],
    standing: dict[str, Any] | None,
) -> dict[str, Any]:
    window = recent_games[:15]
    wins = sum(1 for game in window if game.get("result") == "W")
    losses = sum(1 for game in window if game.get("result") == "L")
    points_for = average([game.get("points_for") for game in window])
    points_against = average([game.get("points_against") for game in window])
    return {
        "team_id": int(team.get("external_id") or 0),
        "name": team.get("name") or "",
        "abbreviation": team.get("abbreviation") or "",
        "conference": team.get("conference"),
        "division": team.get("division"),
        "standing": standing,
        "last_15": {
            "games": len(window),
            "wins": wins,
            "losses": losses,
            "points_for": points_for,
            "points_against": points_against,
            "net_rating_avg": round(points_for - points_against, 2)
            if points_for is not None and points_against is not None
            else None,
        },
        "last_15_games": window,
    }


def build_player_section(
    *,
    player: dict[str, Any],
    team: dict[str, Any] | None,
    opponent: dict[str, Any] | None,
    is_home: bool | None,
    game_id: str | None,
    season_row: dict[str, Any] | None,
    season_type: str,
    recent_games: list[dict[str, Any]],
    injury: dict[str, Any] | None,
    now_utc: str | None,
    game_day: str | None = None,
    teams_index: list[dict[str, Any]] | None = None,
    assessment_opponent: str | None = None,
    official_injuries: list[dict[str, Any]] | None = None,
    game_start_utc: str | None = None,
) -> dict[str, Any]:
    recent = recent_games[:RECENT_GAMES_LIMIT]
    last_5, _ = summarize_last_games(recent, 5)
    last_10, _ = summarize_last_games(recent, 10)
    last_15, dnp_15 = summarize_last_games(recent, 15)
    section_game = None
    if team is not None or opponent is not None:
        section_game = {
            "game_id": game_id,
            "away": opponent if is_home else team,
            "home": team if is_home else opponent,
            "start_time_utc": game_start_utc,
            "date": game_day,
        }
    availability = combine_availability(
        injury,
        official_injuries,
        player={
            "team": {"abbreviation": (team or {}).get("abbreviation"), "name": (team or {}).get("name")},
            "opponent": {"abbreviation": (opponent or {}).get("abbreviation")},
        },
        game=section_game,
        game_day=game_day,
        now_utc=now_utc,
    )
    return {
        "player_id": int(player.get("external_id") or 0),
        "name": player.get("full_name") or "",
        "team": {
            "team_id": int((team or {}).get("external_id") or 0),
            "name": (team or {}).get("name") or "",
            "abbreviation": (team or {}).get("abbreviation") or "",
        }
        if team
        else None,
        "opponent": {
            "team_id": int((opponent or {}).get("external_id") or 0),
            "name": (opponent or {}).get("name") or "",
            "abbreviation": (opponent or {}).get("abbreviation") or "",
        }
        if opponent
        else None,
        "home": is_home,
        "game_id": game_id,
        "availability": availability,
        "season": performance_from_season_row(season_row),
        "season_type": season_type,
        "last_5": last_5,
        "last_10": last_10,
        "last_15": last_15,
        "dnp_last_15": dnp_15,
        "last_15_games": recent,
    }


def build_summary(data: dict[str, Any]) -> str:
    games = data.get("games") or []
    players = data.get("players") or []
    injuries = data.get("injuries") or []
    lines = [
        "BET NBA Analytics - Resumen para Claude",
        f"Generado (UTC): {data.get('generated_at_utc') or 'sin generar'}",
        f"Jornada: {data.get('date') or 'sin fecha'} ({data.get('timezone') or 'UTC'})",
        f"Estado: {data.get('status')} · Partidos: {len(games)} · Jugadores: {len(players)} · Lesiones: {len(injuries)}",
        "",
    ]

    if not games:
        lines.append("No hay partidos disponibles para la jornada.")
        return "\n".join(lines) + "\n"

    lines.append("PARTIDOS (hora UTC)")
    for game in games:
        context = game.get("context") or {}
        away = game.get("away") or {}
        home = game.get("home") or {}
        spread = context.get("spread")
        spread_team = context.get("spread_team")
        total = context.get("total")
        moneyline = context.get("moneyline") or {}
        spread_text = (
            "n/d" if spread is None else f"{spread_team or '?'} {spread:+g}"
        )
        total_text = "n/d" if total is None else f"{total:g}"
        moneyline_text = (
            f"{away.get('abbreviation')} {moneyline.get('away')} / {home.get('abbreviation')} {moneyline.get('home')}"
            if moneyline.get("away") is not None and moneyline.get("home") is not None
            else "n/d"
        )
        back_to_back = context.get("back_to_back") or {}
        lines.append(
            f"- {game.get('game_id')} | {away.get('abbreviation')} @ {home.get('abbreviation')} | "
            f"{game.get('start_time_utc') or 'hora n/d'} | {game.get('status')} | "
            f"Spread {spread_text} | Total {total_text} | ML {moneyline_text} | "
            f"B2B {away.get('abbreviation')}={'si' if back_to_back.get('away') else 'no'} "
            f"{home.get('abbreviation')}={'si' if back_to_back.get('home') else 'no'}"
        )

    lines.append("")
    lines.append("LESIONES / DISPONIBILIDAD (último reporte por jugador)")
    if not injuries:
        lines.append("- Sin lesiones reportadas.")
    lines.append(
        "Fiabilidad de cada nota: confirmado = estado y texto coinciden y la nota es vigente; "
        "incierto = contradicción, nota sin fecha verificable o texto de recuperación; "
        "desactualizado = la nota habla de otro día/rival o es antigua."
    )
    for injury in injuries:
        assessment = injury.get("assessment") or {}
        reliability = assessment.get("reliability")
        reasons = ", ".join(assessment.get("reasons") or [])
        lines.append(
            f"- {injury.get('name')} ({injury.get('team')}) | {injury.get('detail')} | "
            f"{injury.get('reason') or 'sin motivo'} | snapshot {injury.get('updated_at') or 'sin hora'} | "
            f"nota publicada: {assessment.get('note_published_at') or 'fecha n/d'} | "
            f"fiabilidad: {reliability or 'n/d'}" + (f" ({reasons})" if reasons else "")
        )

    lines.append("")
    lines.append("JUGADORES DE LA JORNADA — TEMPORADA, ÚLTIMOS 5/10/15 Y PARTIDO A PARTIDO")
    lines.append(
        "Formato log: FECHA [EQUIPO CON EL QUE JUGÓ] vs RIVAL (L=local, V=visitante) | TITULAR/SUPLENTE | "
        "MIN | PTS REB AST | STL BLK TOV | PRA PR PA RA (= combinados)"
    )
    today = [player for player in players if player.get("plays_today")]
    others = [player for player in players if not player.get("plays_today")]

    def triple(summary: dict[str, Any] | None) -> str:
        if not summary:
            return "n/d"
        values = (summary.get("points"), summary.get("rebounds"), summary.get("assists"))
        return "/".join("-" if value is None else f"{value:g}" for value in values)

    for player in today or players:
        team = (player.get("team") or {}).get("abbreviation") or "—"
        opponent = (player.get("opponent") or {}).get("abbreviation") or "—"
        home = player.get("home")
        side = "local" if home is True else "visitante" if home is False else "localía n/d"
        availability = player.get("availability") or {}

        lines.append(
            f"- {player.get('name')} | {team} vs {opponent} ({side}) | "
            f"{availability_label(availability.get('detail'), availability.get('assessment'))} | "
            f"Temporada {triple(player.get('season'))} PTS/REB/AST | "
            f"5J {triple(player.get('last_5'))} | 10J {triple(player.get('last_10'))} | "
            f"15J {triple(player.get('last_15'))}" +
            (f" | DNP 15J: {player.get('dnp_last_15')}" if player.get("dnp_last_15") else "")
        )
        for game in player.get("last_15_games") or []:
            if game.get("did_not_play"):
                lines.append(
                    f"    {game.get('date')} [{game.get('team') or '?'}] vs {game.get('opponent') or '?'} | NO JUGÓ"
                )
                continue
            location = "L" if game.get("home") is True else "V" if game.get("home") is False else "-"
            lines.append(
                f"    {game.get('date')} [{game.get('team') or '?'}] vs {game.get('opponent') or '?'} ({location}) | "
                f"{'TITULAR' if game.get('started') else 'SUPLENTE'} | MIN {game.get('minutes')} | "
                f"PTS {game.get('points')} REB {game.get('rebounds')} AST {game.get('assists')} | "
                f"STL {game.get('steals')} BLK {game.get('blocks')} TOV {game.get('turnovers')} | "
                f"PRA {game.get('PRA')} PR {game.get('PR')} PA {game.get('PA')} RA {game.get('RA')}"
            )

    if others:
        lines.append("")
        lines.append("OTROS JUGADORES ACTIVOS — SOLO PROMEDIOS (pretemporada/lesión o sin partido hoy)")
        lines.append("El detalle partido a partido de todos los jugadores está en datos.json → players[].last_15_games")
        for player in others:
            team = (player.get("team") or {}).get("abbreviation") or "—"
            availability = player.get("availability") or {}
            lines.append(
                f"- {player.get('name')} | {team} | "
                f"{availability_label(availability.get('detail'), availability.get('assessment'))} | "
                f"Temporada {triple(player.get('season'))} PTS/REB/AST | "
                f"5J {triple(player.get('last_5'))} | 10J {triple(player.get('last_10'))} | "
                f"15J {triple(player.get('last_15'))}"
            )

    warnings = data.get("warnings") or []
    if warnings:
        lines.append("")
        lines.append("AVISOS")
        for warning in warnings:
            lines.append(f"- {warning}")

    return "\n".join(lines) + "\n"
