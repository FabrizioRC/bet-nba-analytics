"""Combinación de fuentes de disponibilidad: ESPN + NBA Official Injury Report.

Funciones puras (sin red, sin Supabase, sin sistema de archivos) para poder
probarlas con fixtures. La lectura/descarga de cada fuente vive en
``ingest_injury_snapshots`` (ESPN) y ``nba_injury_report`` (NBA oficial).

Reglas conservadoras (no negociables):

- ``Available`` solo si una fuente primaria lo afirma **explícitamente** y la
  fila pasa todas las validaciones (fecha de jornada, partido, equipo, jugador,
  hora de publicación anterior al inicio del partido).
- Ausencia de fila, ``NOT YET SUBMITTED`` o dato caducado **no** es
  ``Available``: se conserva ``Unknown`` (o el estado de la otra fuente si es
  explícito y vigente).
- Si las fuentes discrepan en un estado relevante, el resultado queda
  ``incierto`` con el conflicto explicado y **no** se permite pick oficial.
- Cada vista conserva procedencia de cada fuente: ``source``, ``url``,
  ``snapshot_at``, ``note_published_at``, ``freshness``, ``reliability``.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any

from feed_quality import (
    RELIABILITY_CONFIRMED,
    RELIABILITY_STALE,
    RELIABILITY_UNCERTAIN,
    assess_injury_note,
    clean_scalar,
    normalize_status,
    parse_timestamp,
)

EASTERN = timezone(timedelta(hours=-5))  # ET fijo, igual que la ingesta

SOURCE_ESPN = "espn"
SOURCE_NBA_OFFICIAL = "nba_official"

# Estados canónicos.
STATUS_AVAILABLE = "Available"
STATUS_OUT = "Out"
STATUS_QUESTIONABLE = "Questionable"
STATUS_PROBABLE = "Probable"
STATUS_DOUBTFUL = "Doubtful"
STATUS_DAY_TO_DAY = "Day-To-Day"
STATUS_UNKNOWN = "Unknown"

# Clase de compatibilidad entre estados: dos estados de la misma clase son
# compatibles (no hay conflicto); de clases distintas, hay conflicto.
_STATUS_CLASS = {
    "available": "available",
    "active": "available",
    "out": "out",
    "injured reserve": "out",
    "suspended": "out",
    "not with team": "out",
    "personal leave": "out",
    "questionable": "questionable",
    "doubtful": "doubtful",
    "probable": "probable",
    "day-to-day": "day_to_day",
    "day to day": "day_to_day",
    "day_to_day": "day_to_day",
}

# Nivel de confianza resultante.
CONFIDENCE_HIGH = "alta"
CONFIDENCE_MEDIUM = "media"
CONFIDENCE_LOW = "baja"
CONFIDENCE_NONE = "sin_confirmacion"

# Tolerancia para considerar que la hora del partido del reporte oficial
# coincide con el `start_time_utc` del feed.
GAME_TIME_TOLERANCE_MINUTES = 20
# Un reporte oficial publicado después del inicio del partido no puede
# confirmar la disponibilidad para ese partido.
REPORT_BEFORE_GAME_REQUIRED = True


# ---------------------------------------------------------------------------
# Validación de la fila oficial contra el partido/jugador real
# ---------------------------------------------------------------------------


def _game_window_start(game: dict[str, Any]) -> datetime | None:
    raw = game.get("start_time_utc") or game.get("start_time") or game.get("date")
    return parse_timestamp(raw)


def _parse_official_game_time(game: dict[str, Any]) -> datetime | None:
    """Hora (ET fija) del partido según el reporte oficial.

    El PDF de la NBA imprime la hora de inicio como ``HH:MM`` (sin AM/PM) en
    formato de 12 horas para los partidos de la tarde/noche: ``05:00`` = 5:00
    PM, ``07:30`` = 7:30 PM, ``12:00`` = mediodía. Las horas 01-11 se interpretan
    como PM (ningún partido NBA empieza de madrugada); ``12`` es mediodía y
    ``00`` sería medianoche (no se acepta si no se identifica). Se valida contra
    el ``start_time_utc`` del feed con tolerancia, así que una interpretación
    equivocada se rechaza en lugar de confirmar disponibilidad.
    """
    game_date = game.get("game_date")
    time_et = game.get("game_time_et")
    if not game_date or not time_et:
        return None
    text = str(time_et).strip().upper()
    try:
        hour, minute = (int(part) for part in text.split(":")[:2])
    except (ValueError, TypeError):
        return None
    if hour == 0 or hour > 12:
        return None
    if hour < 12:
        hour += 12  # formato 12h PM del reporte oficial
    try:
        day = date.fromisoformat(str(game_date)[:10])
        return datetime(day.year, day.month, day.day, hour, minute, tzinfo=EASTERN)
    except (ValueError, TypeError):
        return None


def _team_abbreviations(game: dict[str, Any]) -> set[str]:
    abbreviations = set()
    for side in ("away", "home"):
        value = (game.get(side) or {}).get("abbreviation")
        if value:
            abbreviations.add(str(value).upper())
    return abbreviations


def validate_official_row(
    row: dict[str, Any],
    *,
    player: dict[str, Any],
    game: dict[str, Any] | None,
    game_day: str | None,
    now_utc: Any,
) -> dict[str, Any]:
    """Valida que una fila oficial corresponda a este jugador, este partido y esta fecha.

    Devuelve ``{"valid": bool, "reasons": [...], "note_published_at": ...,
    "matchup": ..., "game_date": ...}``. Cualquier fallo deja la fila como no
    válida para confirmar disponibilidad (nunca se usa para convertir en
    ``Available``).
    """
    reasons: list[str] = []
    row_matchup = str(row.get("matchup") or "").upper()
    row_game_date = str(row.get("game_date") or "")[:10]

    # 1) Fecha de jornada.
    if game_day and row_game_date and row_game_date != str(game_day)[:10]:
        reasons.append(f"fecha_distinta: reporte={row_game_date} jornada={str(game_day)[:10]}")

    # 2) Partido.
    game_abbrs = _team_abbreviations(game or {})
    matchup_abbrs = set()
    if "@" in row_matchup:
        away_abbr, home_abbr = row_matchup.split("@", 1)
        matchup_abbrs = {away_abbr.strip().upper(), home_abbr.strip().upper()}
    if game_abbrs and matchup_abbrs and game_abbrs != matchup_abbrs:
        reasons.append(
            f"partido_distinto: reporte={row_matchup} feed={sorted(game_abbrs)}"
        )

    # 3) Equipo: el jugador debe pertenecer a uno de los equipos del partido y,
    # si el reporte trae equipo, debe coincidir con el del jugador.
    player_team = str((player.get("team") or {}).get("abbreviation") or "").upper()
    if player_team and game_abbrs and player_team not in game_abbrs:
        reasons.append(f"equipo_jugador_fuera_del_partido: {player_team} vs {sorted(game_abbrs)}")
    row_team = str(row.get("team") or "").strip()
    if row_team and player_team:
        # El reporte oficial usa el nombre completo ("San Antonio Spurs"); se
        # exige que el equipo del jugador esté dentro del nombre del reporte o
        # que el nombre del reporte coincida con el nombre del feed.
        feed_team_name = str((player.get("team") or {}).get("name") or "").strip()
        if row_team.lower() not in {feed_team_name.lower(), player_team.lower()}:
            if feed_team_name and row_team.lower() != feed_team_name.lower():
                reasons.append(
                    f"equipo_distinto: reporte={row_team!r} jugador={feed_team_name or player_team!r}"
                )

    # 4) Hora del partido (cuando el reporte la trae y el feed tiene inicio).
    official_time = _parse_official_game_time(row)
    feed_time = _game_window_start(game or {})
    if official_time is not None and feed_time is not None:
        delta_minutes = abs((official_time - feed_time).total_seconds()) / 60.0
        if delta_minutes > GAME_TIME_TOLERANCE_MINUTES:
            reasons.append(
                f"hora_partido_distinta: reporte={official_time.isoformat()} feed={feed_time.isoformat()}"
            )

    # 5) El reporte debe haberse publicado antes del inicio del partido.
    report_published = parse_timestamp(row.get("report_published_at"))
    if REPORT_BEFORE_GAME_REQUIRED and report_published and feed_time and report_published > feed_time:
        reasons.append(
            f"reporte_posterior_al_inicio: reporte={report_published.isoformat()} inicio={feed_time.isoformat()}"
        )
    now = parse_timestamp(now_utc)
    if report_published and now and report_published > now:
        reasons.append(
            f"reporte_con_fecha_futura: reporte={report_published.isoformat()} ahora={now.isoformat()}"
        )

    return {
        "valid": not reasons,
        "reasons": reasons,
        "matchup": row_matchup or None,
        "game_date": row_game_date or None,
        "game_time_et": row.get("game_time_et"),
        "note_published_at": report_published.isoformat() if report_published else None,
    }


# ---------------------------------------------------------------------------
# Frescura de la fuente oficial
# ---------------------------------------------------------------------------


def assess_official_freshness(
    *,
    status: Any,
    reason: Any,
    report_published_at: Any,
    now_utc: Any,
    game_day: Any = None,
    game_start_utc: Any = None,
) -> dict[str, Any]:
    """Frescura/fiabilidad de una fila del reporte oficial.

    Reutiliza ``feed_quality.assess_injury_note`` (misma escala vigente /
    desactualizada / no_verificable) y añade la comprobación de que el reporte
    sea del día de la jornada y anterior al inicio del partido.
    """
    assessment = assess_injury_note(
        status=status,
        reason=reason,
        now_utc=now_utc,
        note_published_at=report_published_at,
        game_day=game_day,
    )
    freshness = assessment["freshness"]
    basis = assessment["freshness_basis"]
    reasons = list(assessment["reasons"])

    published = parse_timestamp(report_published_at)
    start = parse_timestamp(game_start_utc)
    if published is not None and start is not None and published > start:
        freshness, basis = "desactualizada", "reporte_posterior_al_inicio_del_partido"
        reasons.append("reporte_posterior_al_inicio_del_partido")
    elif freshness == "vigente" and published is not None and game_day:
        try:
            published_et = published.astimezone(EASTERN).date().isoformat()
        except ValueError:
            published_et = None
        if published_et and published_et != str(game_day)[:10]:
            freshness, basis = "desactualizada", "reporte_de_otro_dia"
            reasons.append(f"reporte_de_otro_dia:{published_et}!={str(game_day)[:10]}")
    elif freshness == "no_verificable" and published is not None and basis in {"sin_nota", "sin_fecha_de_publicacion"}:
        # El reporte oficial es la fuente de autoridad: si se publicó el mismo
        # día de la jornada (y antes del inicio, ya comprobado), es vigente
        # aunque no traiga texto de motivo. Sin fecha o de otro día no lo es.
        try:
            published_et = published.astimezone(EASTERN).date().isoformat()
        except ValueError:
            published_et = None
        same_day = published_et is None or not game_day or published_et == str(game_day)[:10]
        fresh_by_age = True
        now = parse_timestamp(now_utc)
        if now is not None:
            age_hours = (now - published).total_seconds() / 3600
            fresh_by_age = age_hours <= 24.0
        if same_day and fresh_by_age:
            freshness, basis = "vigente", "reporte_oficial_vigente"
            reasons.append("reporte_oficial_publicado_el_dia_de_la_jornada")
        elif not same_day:
            freshness, basis = "desactualizada", "reporte_de_otro_dia"
            reasons.append(f"reporte_de_otro_dia:{published_et}!={str(game_day)[:10]}")

    if freshness == "desactualizada":
        reliability = RELIABILITY_STALE
    elif freshness == "vigente":
        reliability = RELIABILITY_CONFIRMED
    else:
        reliability = RELIABILITY_UNCERTAIN

    return {
        "freshness": freshness,
        "baseline": basis,
        "freshness_basis": basis,
        "note_published_at": published.isoformat() if published else None,
        "note_age_hours": assessment["note_age_hours"],
        "reliability": reliability,
        "reasons": reasons,
        "text_signals": assessment["text_signals"],
    }


# ---------------------------------------------------------------------------
# Clasificación y comparación de estados
# ---------------------------------------------------------------------------


def status_class(value: Any) -> str:
    normalized = normalize_status(value)
    return _STATUS_CLASS.get(normalized, "unknown")


def canonical_status(value: Any) -> str:
    """Estado canónico legible; ``Unknown`` si vacío; el original si no mapea."""
    text = clean_scalar(value)
    if text is None:
        return STATUS_UNKNOWN
    normalized = normalize_status(text)
    if normalized == "available" or normalized == "active":
        return STATUS_AVAILABLE
    if normalized == "out":
        return STATUS_OUT
    if normalized == "questionable":
        return STATUS_QUESTIONABLE
    if normalized == "probable":
        return STATUS_PROBABLE
    if normalized == "doubtful":
        return STATUS_DOUBTFUL
    if normalized in {"day-to-day", "day to day", "day_to_day"}:
        return STATUS_DAY_TO_DAY
    if normalized in {"unknown", "desconocido"}:
        return STATUS_UNKNOWN
    return str(text)


def _source_entry(
    *,
    source: str,
    status: Any,
    designation: Any = None,
    reason: Any = None,
    source_url: Any = None,
    snapshot_at: Any = None,
    note_published_at: Any = None,
    freshness: Any = None,
    reliability: Any = None,
    valid: bool = True,
    validation_notes: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "source": source,
        "status": canonical_status(status),
        "designation": canonical_status(designation if designation is not None else status),
        "reason": clean_scalar(reason),
        "source_url": clean_scalar(source_url),
        "snapshot_at": snapshot_at,
        "note_published_at": note_published_at,
        "freshness": freshness,
        "reliability": reliability,
        "valid_for_game": valid,
        "validation_notes": validation_notes or [],
    }


def _pick_precedence(sources: list[dict[str, Any]]) -> dict[str, Any]:
    """Elige la fuente que manda en la precedencia (oficial antes que ESPN)."""
    for source in sources:
        if source["source"] == SOURCE_NBA_OFFICIAL and source["valid_for_game"]:
            return source
    for source in sources:
        if source["source"] == SOURCE_ESPN:
            return source
    return sources[0]


def _confirmed_available(sources: list[dict[str, Any]], confidence: str) -> bool:
    """Solo hay ``Available`` confirmado si una fuente primaria válida lo dice."""
    if confidence not in {CONFIDENCE_HIGH, CONFIDENCE_MEDIUM}:
        return False
    for source in sources:
        if not source["valid_for_game"]:
            continue
        if status_class(source["status"]) != "available":
            continue
        if source["freshness"] == "desactualizada":
            continue
        if source["source"] == SOURCE_NBA_OFFICIAL and confidence == CONFIDENCE_HIGH:
            return True
        if source["source"] == SOURCE_ESPN and source["reliability"] == RELIABILITY_CONFIRMED:
            return True
    return False


# ---------------------------------------------------------------------------
# Vista combinada
# ---------------------------------------------------------------------------


def build_combined_availability(
    *,
    espn: dict[str, Any] | None,
    official: dict[str, Any] | None = None,
    player: dict[str, Any] | None = None,
    game: dict[str, Any] | None = None,
    game_day: str | None = None,
    now_utc: Any = None,
    official_report: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Combina ESPN y NBA Official para un jugador/partido del feed.

    Entradas:
    - ``espn``: fila del snapshot ESPN (dict con status/designation/reason/
      source_url/snapshot_at/note_published_at/freshness/reliability) o ``None``.
    - ``official``: fila parseada del reporte oficial (``OfficialPlayerRow`` como
      dict, con status/team/reason/game_date/game_time_et/matchup) o ``None``.
    - ``official_report``: metadato del reporte (``report_published_at``,
      ``source_url``) o ``None``.

    Salida: vista combinada con ``status``/``designation``/``available_confirmed``,
    ``confidence``, ``presence``, ``conflict``, ``conflict_reason``, ``sources``,
    ``freshness``/``reliability`` y ``pick_eligible``.

    ``pick_eligible`` solo es ``True`` si hay ``Available`` confirmado sin
    conflicto ni información desactualizada. ``Unknown`` nunca es elegible por
    esta vía.
    """
    now = parse_timestamp(now_utc)
    game_start = _game_window_start(game or {})
    sources: list[dict[str, Any]] = []
    validation_notes: list[str] = []

    if espn is not None:
        espn_status = canonical_status(espn.get("status"))
        espn_reported = bool(espn.get("reported", espn_status != STATUS_UNKNOWN))
        sources.append(
            _source_entry(
                source=SOURCE_ESPN,
                status=espn.get("status"),
                designation=espn.get("designation"),
                reason=espn.get("reason"),
                source_url=espn.get("source_url"),
                snapshot_at=espn.get("snapshot_at"),
                note_published_at=espn.get("note_published_at"),
                freshness=espn.get("freshness"),
                reliability=espn.get("reliability"),
                valid=espn_reported,
                validation_notes=[] if espn_reported else ["sin_reporte_espn"],
            )
        )

    official_valid = False
    official_source: dict[str, Any] | None = None
    if official is not None:
        row = dict(official)
        if official_report:
            row.setdefault("report_published_at", official_report.get("report_published_at"))
            row.setdefault("source_url", official_report.get("source_url"))
        validation = validate_official_row(
            row,
            player=player or {},
            game=game,
            game_day=game_day,
            now_utc=now,
        )
        freshness = assess_official_freshness(
            status=row.get("status"),
            reason=row.get("reason"),
            report_published_at=row.get("report_published_at"),
            now_utc=now,
            game_day=game_day,
            game_start_utc=game_start,
        )
        validation_notes.extend(validation["reasons"])
        official_valid = validation["valid"] and freshness["freshness"] != "desactualizada"
        official_source = _source_entry(
            source=SOURCE_NBA_OFFICIAL,
            status=row.get("status"),
            designation=row.get("status"),
            reason=row.get("reason"),
            source_url=row.get("source_url"),
            snapshot_at=row.get("report_published_at"),
            note_published_at=row.get("report_published_at"),
            freshness=freshness["freshness"],
            reliability=freshness["reliability"],
            valid=official_valid,
            validation_notes=validation["reasons"],
        )
        official_source["matchup"] = row.get("matchup")
        official_source["game_date"] = row.get("game_date")
        official_source["game_time_et"] = row.get("game_time_et")
        official_source["report_time_et"] = official_report.get("report_time_et") if official_report else None
        sources.append(official_source)

    # Sin ninguna fuente: Unknown, sin confirmación.
    if not sources:
        return {
            "status": STATUS_UNKNOWN,
            "designation": STATUS_UNKNOWN,
            "available_confirmed": False,
            "available": False,
            "confidence": CONFIDENCE_NONE,
            "presence": "unknown",
            "conflict": False,
            "conflict_reason": None,
            "freshness": None,
            "reliability": None,
            "sources": [],
            "pick_eligible": False,
            "validation_notes": ["sin_fuente"],
        }

    # Clases de estado por fuente válida.
    effective_sources = [source for source in sources if source["valid_for_game"]]
    if not effective_sources:
        # Todas las filas existen pero no son válidas para este partido.
        pick = _pick_precedence(sources)
        return {
            "status": STATUS_UNKNOWN,
            "designation": STATUS_UNKNOWN,
            "available_confirmed": False,
            "available": False,
            "confidence": CONFIDENCE_NONE,
            "presence": "unknown",
            "conflict": False,
            "conflict_reason": None,
            "freshness": pick.get("freshness"),
            "reliability": RELIABILITY_UNCERTAIN,
            "sources": sources,
            "pick_eligible": False,
            "validation_notes": validation_notes or ["fuente_no_valida_para_partido"],
        }

    classes = {status_class(source["status"]) for source in effective_sources}
    classes.discard("unknown")
    conflict = len(classes) > 1
    conflict_reason = None
    if conflict:
        conflict_reason = " | ".join(
            f"{source['source']}={source['status']}"
            + (f" ({source['freshness']})" if source.get("freshness") else "")
            + (f" url={source['source_url']}" if source.get("source_url") else "")
            for source in sources
        )

    pick = _pick_precedence(sources)
    selected_status = pick["status"] if pick["valid_for_game"] else STATUS_UNKNOWN
    if conflict:
        # Discrepancia: se conserva estado incierto, no se promueve a Available.
        selected_status = STATUS_UNKNOWN

    official_is_high = bool(
        official_source
        and official_source["valid_for_game"]
        and official_source["freshness"] == "vigente"
        and not conflict
    )
    espn_confirmed = bool(
        espn is not None
        and espn.get("freshness") == "vigente"
        and espn.get("reliability") == RELIABILITY_CONFIRMED
    )

    if conflict:
        confidence = CONFIDENCE_LOW
        presence = "conflict"
    elif official_is_high:
        confidence = CONFIDENCE_HIGH
        presence = "reported"
    elif official_source is not None and official_source["freshness"] == "desactualizada":
        confidence = CONFIDENCE_LOW
        presence = "stale"
    elif espn_confirmed:
        confidence = CONFIDENCE_MEDIUM
        presence = "reported"
    else:
        confidence = CONFIDENCE_LOW
        presence = "unknown"

    confirmed = _confirmed_available(sources, confidence)
    stale = any(source["freshness"] == "desactualizada" for source in sources)
    pick_eligible = confirmed and not conflict and not stale

    if conflict or stale:
        combined_reliability = RELIABILITY_STALE if stale else RELIABILITY_UNCERTAIN
    elif confidence == CONFIDENCE_HIGH:
        combined_reliability = RELIABILITY_CONFIRMED
    elif confidence == CONFIDENCE_MEDIUM:
        combined_reliability = pick.get("reliability") or RELIABILITY_CONFIRMED
    else:
        combined_reliability = RELIABILITY_UNCERTAIN

    return {
        "status": selected_status,
        "designation": selected_status,
        "available_confirmed": confirmed,
        "available": confirmed,
        "confidence": confidence,
        "presence": presence,
        "conflict": conflict,
        "conflict_reason": conflict_reason,
        "freshness": pick.get("freshness"),
        "reliability": combined_reliability,
        "sources": sources,
        "pick_eligible": pick_eligible,
        "validation_notes": validation_notes,
    }


# ---------------------------------------------------------------------------
# Índice del reporte oficial para cruzarlo con el feed
# ---------------------------------------------------------------------------


def index_official_report(report: Any) -> dict[str, Any]:
    """Indexa un ``OfficialReport`` (o su ``to_dict()``) por nombre normalizado.

    Devuelve ``{"by_player": {nombre_normalizado: [filas]}, "meta": {...},
    "not_yet_submitted": [...], "matchups": [...]}``. Un jugador puede tener
    varias filas (una por partido/slot si aparece repetido); el cruce decide
    cuál aplica por fecha/partido.
    """
    from nba_injury_report import normalize_player_name

    if hasattr(report, "to_dict"):
        report = report.to_dict()
    by_player: dict[str, list[dict[str, Any]]] = {}
    for row in report.get("rows") or []:
        key = normalize_player_name(row.get("player_name") or "")
        if not key:
            continue
        by_player.setdefault(key, []).append(
            {
                **row,
                "report_published_at": report.get("report_published_at"),
                "source_url": report.get("source_url"),
                "report_time_et": report.get("report_time_et"),
            }
        )
    return {
        "by_player": by_player,
        "meta": {
            "report_date": report.get("report_date"),
            "report_time_et": report.get("report_time_et"),
            "report_published_at": report.get("report_published_at"),
            "source_url": report.get("source_url"),
        },
        "not_yet_submitted": list(report.get("not_yet_submitted") or []),
        "matchups": list(report.get("matchups") or []),
    }


def find_official_rows(
    index: dict[str, Any],
    player_name: str,
    *,
    game_day: str | None = None,
    matchup: str | None = None,
    team_name: str | None = None,
) -> list[dict[str, Any]]:
    """Filas oficiales del jugador que encajan con jornada/partido (si hay datos)."""
    from nba_injury_report import normalize_player_name

    rows = list(index.get("by_player", {}).get(normalize_player_name(player_name), []))
    if game_day:
        rows = [row for row in rows if not row.get("game_date") or str(row.get("game_date"))[:10] == str(game_day)[:10]]
    if matchup:
        target = matchup.upper().replace(" ", "")
        rows = [row for row in rows if not row.get("matchup") or str(row.get("matchup")).upper() == target]
    if team_name:
        rows = [
            row
            for row in rows
            if not row.get("team") or str(row.get("team")).lower() == str(team_name).lower()
        ]
    return rows


# ---------------------------------------------------------------------------
# Combinación a nivel de feed (jugadores de la jornada)
# ---------------------------------------------------------------------------


def _report_matches_game(report: dict[str, Any], game: dict[str, Any] | None) -> bool:
    """¿El reporte contiene un partido con la misma pareja de equipos?"""
    if not game:
        return False
    abbrs = _team_abbreviations(game)
    for matchup in report.get("matchups") or []:
        row_abbrs = set()
        for side in ("away_abbr", "home_abbr"):
            value = matchup.get(side)
            if value:
                row_abbrs.add(str(value).upper())
        if row_abbrs and row_abbrs == abbrs:
            return True
    return False


def build_feed_views(
    players: list[dict[str, Any]],
    games_by_id: dict[str, dict[str, Any]],
    reports: list[Any],
    *,
    game_day: str | None = None,
    now_utc: Any = None,
) -> dict[str, dict[str, Any]]:
    """Combina las vistas del feed (``players[]``) con la fuente oficial.

    ``reports`` es una lista de ``OfficialReport`` (o su ``to_dict()``),
    preferiblemente ordenada de más reciente a más antigua. Para cada jugador
    se busca la fila oficial de **su** partido (y fecha) en el reporte más
    reciente publicado antes del inicio del partido; si no hay fila para su
    partido, se conserva solo ESPN (``Unknown`` si tampoco hay).

    Devuelve ``{str(player_id): vista_combinada}``. No escribe nada ni consulta
    la red: es la pieza pura que usará la integración (Fase C) y las pruebas.
    """
    from nba_injury_report import normalize_player_name

    report_dicts: list[dict[str, Any]] = []
    for report in reports:
        if hasattr(report, "to_dict"):
            report = report.to_dict()
        # Orden dentro del reporte: la fila oficial más reciente primero.
        report_dicts.append(report)
    report_dicts.sort(key=lambda item: str(item.get("report_published_at") or ""), reverse=True)

    views: dict[str, dict[str, Any]] = {}
    for player in players:
        player_id = player.get("player_id")
        game = games_by_id.get(str(player.get("game_id"))) if player.get("game_id") is not None else None
        matchup = None
        if game:
            matchup = f"{(game.get('away') or {}).get('abbreviation')}@{(game.get('home') or {}).get('abbreviation')}"
        team_name = (player.get("team") or {}).get("name")
        game_start = game.get("start_time_utc") if game else None

        availability = player.get("availability") or {}
        espn = {
            "status": availability.get("status") or "Unknown",
            "designation": availability.get("status") or "Unknown",
            "reason": availability.get("reason"),
            "source_url": availability.get("source_url"),
            "snapshot_at": availability.get("updated_at"),
            "note_published_at": None,
            "freshness": None,
            "reliability": None,
            "reported": availability.get("available") is not None and availability.get("status") != "Unknown",
        }
        # Si el feed ya trae la evaluación de ESPN que calcula el MCP, se usa.
        assessment = availability.get("assessment") or {}
        if assessment:
            espn["freshness"] = assessment.get("freshness")
            espn["reliability"] = assessment.get("reliability")
            espn["note_published_at"] = assessment.get("note_published_at")

        selected_row: dict[str, Any] | None = None
        selected_report: dict[str, Any] | None = None
        # Buscar en los reportes del mismo día, del más reciente al más antiguo,
        # respetando que el reporte sea anterior al inicio del partido.
        candidate_reports = list(report_dicts)
        if game_day:
            same_day = [
                report
                for report in candidate_reports
                if not report.get("report_date") or str(report.get("report_date"))[:10] == str(game_day)[:10]
            ]
            if same_day:
                candidate_reports = same_day
        for report in candidate_reports:
            published = parse_timestamp(report.get("report_published_at"))
            start = parse_timestamp(game_start)
            if published is not None and start is not None and published > start:
                # Reporte posterior al inicio: no puede confirmar este partido.
                continue
            index = index_official_report(report)
            rows = find_official_rows(
                index,
                player.get("name") or "",
                game_day=game_day,
                matchup=matchup,
                team_name=team_name,
            )
            if not rows:
                continue
            selected_row = rows[0]
            selected_report = {
                "report_published_at": report.get("report_published_at"),
                "source_url": report.get("source_url"),
                "report_time_et": report.get("report_time_et"),
            }
            break

        combined = build_combined_availability(
            espn=espn,
            official=selected_row,
            official_report=selected_report,
            player=player,
            game=game,
            game_day=game_day,
            now_utc=now_utc,
        )
        combined["player_id"] = player_id
        combined["name"] = player.get("name")
        combined["game_id"] = player.get("game_id")
        combined["team"] = (player.get("team") or {}).get("abbreviation")
        combined["matchup"] = matchup
        views[str(player_id)] = combined
    return views


def summarize_views(views: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Contadores agregados de las vistas combinadas (para reportes/dry-run)."""
    total = len(views)
    by_status: dict[str, int] = {}
    by_confidence: dict[str, int] = {}
    conflicts = 0
    pick_eligible = 0
    available_confirmed = 0
    unknown = 0
    for view in views.values():
        status = str(view.get("status") or "Unknown")
        by_status[status] = by_status.get(status, 0) + 1
        confidence = str(view.get("confidence") or CONFIDENCE_NONE)
        by_confidence[confidence] = by_confidence.get(confidence, 0) + 1
        if view.get("conflict"):
            conflicts += 1
        if view.get("pick_eligible"):
            pick_eligible += 1
        if view.get("available_confirmed"):
            available_confirmed += 1
        if status == STATUS_UNKNOWN:
            unknown += 1
    return {
        "total": total,
        "by_status": by_status,
        "by_confidence": by_confidence,
        "conflicts": conflicts,
        "available_confirmed": available_confirmed,
        "pick_eligible": pick_eligible,
        "unknown": unknown,
    }
