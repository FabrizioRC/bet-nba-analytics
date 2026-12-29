"""Calidad de datos para la fuente pública de Claude (datos.json + resumen.txt).

Funciones puras: sin red, sin Supabase y sin sistema de archivos. Cubren tres
garantías que antes no existían:

1. Los valores inválidos ("nan", "None", cadenas vacías) nunca llegan a los
   perfiles: se convierten en ``None`` (``null`` en JSON).
2. Cada partido del historial indica el equipo con el que se jugó *ese* partido
   (``team_id`` de ``player_game_stats``), sin usar nunca el equipo actual.
3. Cada nota de lesión se contrasta (estado ESPN vs. texto, fecha de
   publicación, partido al que se refiere) y se etiqueta como ``confirmado``,
   ``incierto`` o ``desactualizado``. Una nota nunca se convierte por sí sola en
   un estado definitivo.

La lógica de ``assess_injury_note`` está duplicada en
``src/lib/injury-assessment.ts``. Ambas implementaciones se prueban con los
mismos casos de ``tests/fixtures/injury_assessment_cases.json``.
"""

from __future__ import annotations

import math
import re
from datetime import UTC, date, datetime
from typing import Any

# ---------------------------------------------------------------------------
# Limpieza de valores inválidos
# ---------------------------------------------------------------------------

INVALID_TEXT_VALUES = frozenset({"", "nan", "none", "null", "n/a", "undefined", "<na>", "nat"})
PROFILE_INTEGER_FIELDS = ("draft_year", "draft_round", "draft_number")
PROFILE_FIELDS = (
    "position",
    "jersey_number",
    "height",
    "weight",
    "college",
    "country",
    "draft_year",
    "draft_round",
    "draft_number",
)


def clean_scalar(value: Any) -> Any:
    """Devuelve ``None`` para valores inválidos; si no, el valor (texto recortado)."""
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, float):
        return None if math.isnan(value) or math.isinf(value) else value
    if isinstance(value, str):
        text = value.strip()
        return None if text.lower() in INVALID_TEXT_VALUES else text
    return value


def _clean_integer(value: Any) -> int | None:
    cleaned = clean_scalar(value)
    if cleaned is None or isinstance(cleaned, bool):
        return None
    try:
        number = float(cleaned)
    except (TypeError, ValueError):
        return None
    if math.isnan(number) or math.isinf(number) or not number.is_integer():
        return None
    return int(number)


def find_invalid_values(
    value: Any,
    path: str = "$",
    limit: int = 20,
    include_empty: bool = True,
) -> list[str]:
    """Rutas de valores inválidos ("nan", "None", NaN/Infinity y, si se pide, "").

    ``include_empty=False`` se usa en datos.json, donde una cadena vacía puede
    ser un valor por defecto legítimo (p. ej. un nombre de equipo desconocido);
    en los perfiles una cadena vacía siempre debe ser ``null``.
    """
    found: list[str] = []
    invalid = INVALID_TEXT_VALUES if include_empty else INVALID_TEXT_VALUES - {""}

    def walk(node: Any, where: str) -> None:
        if len(found) >= limit:
            return
        if isinstance(node, dict):
            for key, child in node.items():
                walk(child, f"{where}.{key}")
        elif isinstance(node, list):
            for index, child in enumerate(node):
                walk(child, f"{where}[{index}]")
        elif isinstance(node, str):
            if node.strip().lower() in invalid:
                found.append(f"{where}={node!r}")
        elif isinstance(node, float) and (math.isnan(node) or math.isinf(node)):
            found.append(f"{where}={node!r}")

    walk(value, path)
    return found


def clean_profile(profile: Any) -> dict[str, Any] | None:
    """Limpia un perfil de jugador. No inventa campos: solo normaliza los existentes."""
    if not isinstance(profile, dict):
        return None
    result: dict[str, Any] = {}
    for key, value in profile.items():
        if key in PROFILE_INTEGER_FIELDS:
            result[key] = _clean_integer(value)
        else:
            result[key] = clean_scalar(value)
    return result


def build_profile_index(players: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Índice ``player_id -> {name, position, profile}`` para ``jugadores_perfil.json``."""
    index: dict[str, dict[str, Any]] = {}
    for player in players:
        player_id = player.get("player_id")
        if not player_id:
            continue
        index[str(player_id)] = {
            "name": clean_scalar(player.get("name")),
            "position": clean_scalar(player.get("position")),
            "profile": clean_profile(player.get("profile")),
        }
    return index


def strip_redundant_profiles(
    players: list[dict[str, Any]],
    profiles: dict[str, dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[str]]:
    """Quita ``profile`` de cada jugador solo si ya está íntegro en ``profiles``.

    Devuelve ``(jugadores_sin_profile, avisos)``. Si el perfil no existe en el
    índice o difiere, el campo se conserva y se informa: nunca se pierde
    información.
    """
    result: list[dict[str, Any]] = []
    warnings: list[str] = []
    for player in players:
        entry = dict(player)
        if "profile" not in entry:
            result.append(entry)
            continue
        covered = profiles.get(str(entry.get("player_id")))
        own = clean_profile(entry.get("profile"))
        if covered is not None and covered.get("profile") == own:
            del entry["profile"]
        else:
            warnings.append(
                f"Perfil de {entry.get('name')} ({entry.get('player_id')}) conservado en datos.json: "
                "no coincide con jugadores_perfil.json"
            )
        result.append(entry)
    return result, warnings


# ---------------------------------------------------------------------------
# Equipo real de cada partido del historial
# ---------------------------------------------------------------------------


def resolve_log_team(team_id: Any, teams: dict[str, dict[str, Any]]) -> str | None:
    """Abreviatura del equipo con el que el jugador disputó el partido.

    ``team_id`` viene de ``player_game_stats`` (el equipo de ese partido). Si no
    existe o no está en el catálogo se devuelve ``None``: nunca se usa el equipo
    actual del jugador como sustituto.
    """
    if team_id is None or str(team_id) in {"", "None"}:
        return None
    team = teams.get(str(team_id))
    if not team:
        return None
    abbreviation = clean_scalar(team.get("abbreviation"))
    return abbreviation if isinstance(abbreviation, str) else None


# ---------------------------------------------------------------------------
# Evaluación de notas de lesión
# ---------------------------------------------------------------------------

OUT_STATUSES = frozenset({"out", "injured reserve", "suspended", "not with team"})
PARTIAL_STATUSES = {
    "questionable": "questionable",
    "doubtful": "doubtful",
    "probable": "probable",
    "day-to-day": "day_to_day",
}
AVAILABLE_STATUSES = frozenset({"available", "active"})

RELIABILITY_CONFIRMED = "confirmado"
RELIABILITY_UNCERTAIN = "incierto"
RELIABILITY_STALE = "desactualizado"

MAX_SHORT_NOTE_AGE_HOURS = 168.0  # 7 días
MAX_LONG_TERM_AGE_HOURS = 720.0  # 30 días si la nota no indica plazo

_FLAGS = re.IGNORECASE
TEXT_SIGNAL_PATTERNS: dict[str, re.Pattern[str]] = {
    "out": re.compile(
        r"\b(ruled out|will not play|won['’]t play|will miss|expected to miss|is out|are out|"
        r"listed as out|remains out|out indefinitely|out for the (?:season|year)|"
        r"season-ending|will be sidelined|has been sidelined|stepping away)\b",
        _FLAGS,
    ),
    "doubtful": re.compile(r"\bdoubtful\b", _FLAGS),
    "questionable": re.compile(r"\bquestionable\b", _FLAGS),
    "probable": re.compile(r"\bprobable\b", _FLAGS),
    "day_to_day": re.compile(r"\b(day-to-day|game-time decision)\b", _FLAGS),
}
PROGRESS_PATTERN = re.compile(
    r"\b(cleared for|cleared to|participat\w+|progress\w+|full[- ]contact|on-court (?:work|workload|workouts?)|"
    r"increas\w+ (?:the )?(?:intensity|workload)|ramp\w+ up|scrimmage\w*|shooting drills)\b",
    _FLAGS,
)
LONG_TERM_PATTERN = re.compile(
    r"\b(surgery|surgical|torn|tear|fracture[d]?|broken|rupture[d]?|acl|achilles|"
    r"season-ending|out for the (?:season|year)|miss the \d{4}-\d{2,4} season|"
    r"re-?evaluated in|re-?evaluat\w+ in)\b",
    _FLAGS,
)
PRESEASON_PATTERN = re.compile(r"\b(pre-?season|summer league|training camp)\b", _FLAGS)

WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_WEEKDAY_ALT = "|".join(WEEKDAYS)
GAME_WEEKDAY_PATTERNS = (
    re.compile(
        rf"\b({_WEEKDAY_ALT})['’]?s?\s+(?:\d+-\d+\s+)?"
        r"(?:game|matchup|meeting|contest|tilt|clash|win|loss|defeat|victory|practice|shootaround)\b",
        _FLAGS,
    ),
    re.compile(rf"\b({_WEEKDAY_ALT})\s+(?:versus|vs\.?|against|at)\b", _FLAGS),
)
HORIZON_PATTERN = re.compile(
    r"re-?evaluated\s+in\s+(?:approximately\s+|about\s+|around\s+)?"
    r"(\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)"
    r"(?:\s*(?:-|to|-to-)\s*(\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve))?"
    r"[\s-]*(day|week|month)s?\b",
    _FLAGS,
)
NUMBER_WORDS = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
}
UNIT_HOURS = {"day": 24.0, "week": 168.0, "month": 720.0}


def normalize_status(status: Any) -> str:
    return str(status or "").strip().lower()


def parse_timestamp(value: Any) -> datetime | None:
    """Convierte ISO-8601 (con ``Z`` o sin zona) a ``datetime`` UTC; ``None`` si es inválido."""
    if isinstance(value, datetime):
        parsed = value
    else:
        text = clean_scalar(value)
        if not isinstance(text, str):
            return None
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _parse_day(value: Any) -> date | None:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    text = clean_scalar(value)
    if not isinstance(text, str):
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def _status_class(status: str) -> str:
    if status in AVAILABLE_STATUSES:
        return "available"
    if status in OUT_STATUSES:
        return "out"
    if status in PARTIAL_STATUSES:
        return PARTIAL_STATUSES[status]
    return "unknown"


def text_signals(reason: str | None) -> list[str]:
    if not reason:
        return []
    return [name for name, pattern in TEXT_SIGNAL_PATTERNS.items() if pattern.search(reason)]


def _consistency(status_class: str, signals: list[str], has_text: bool) -> str:
    if not has_text:
        return "sin_texto"
    if not signals:
        return "sin_senal_en_texto"
    if len(signals) > 1:
        return "mixto"
    signal = signals[0]
    if status_class == "unknown":
        return "estado_desconocido"
    if status_class == "available":
        return "contradiccion"
    if status_class == "out":
        return "consistente" if signal == "out" else "contradiccion"
    if status_class == "day_to_day":
        # "Day-To-Day" es el estado paraguas de ESPN: cubre dudas (questionable,
        # doubtful, probable) y bajas de un solo partido, así que cualquier señal
        # única del texto es compatible con él.
        return "consistente"
    return "consistente" if signal == status_class else "contradiccion"


def team_search_tokens(teams: list[dict[str, Any]]) -> dict[str, set[str]]:
    """Palabras con las que una nota puede nombrar a cada equipo (abreviatura -> tokens).

    Incluye el nombre completo, el apodo (``Warriors``, ``Trail Blazers``) y la
    ciudad (``Golden State``, ``Oklahoma City``). La ciudad se deduce de los
    prefijos del nombre cuando falta el campo ``city``; solo se usa si es única
    entre los 30 equipos (``Los Angeles`` se descarta: es de Lakers y Clippers).
    """
    prefixes: dict[str, set[str]] = {}
    nicknames: dict[str, set[str]] = {}
    for team in teams:
        abbreviation = str(team.get("abbreviation") or "").strip()
        name = str(team.get("name") or "").strip()
        words = name.split()
        if not abbreviation or len(words) < 2:
            continue
        city = str(team.get("city") or "").strip()
        candidates = {" ".join(words[:count]).lower() for count in range(1, len(words))}
        if city and name.lower().startswith(city.lower()):
            candidates.add(city.lower())
        prefixes[abbreviation] = candidates
        extras = {name.lower(), words[-1].lower()}
        if city and name.lower().startswith(city.lower()):
            nickname = name[len(city):].strip().lower()
            if nickname:
                extras.add(nickname)
        else:
            extras.update(" ".join(words[count:]).lower() for count in range(1, len(words)))
        nicknames[abbreviation] = {value for value in extras if len(value) >= 4}
    occurrences: dict[str, int] = {}
    for candidates in prefixes.values():
        for candidate in candidates:
            occurrences[candidate] = occurrences.get(candidate, 0) + 1
    tokens: dict[str, set[str]] = {}
    for abbreviation, candidates in prefixes.items():
        unique_cities = {c for c in candidates if len(c) >= 4 and occurrences.get(c, 0) == 1}
        tokens[abbreviation] = unique_cities | nicknames.get(abbreviation, set())
    return tokens


def mentioned_teams(reason: str, teams: list[dict[str, Any]], exclude: str | None = None) -> set[str]:
    """Abreviaturas de equipos nombrados en la nota (excluye el propio equipo)."""
    found: set[str] = set()
    text = reason.lower()
    for abbreviation, values in team_search_tokens(teams).items():
        if abbreviation == exclude:
            continue
        for value in values:
            pattern = rf"(?<![a-z0-9]){re.escape(value)}(?![a-z0-9])"
            if re.search(pattern, text):
                found.add(abbreviation)
                break
    return found


def _horizon_hours(reason: str) -> float | None:
    match = HORIZON_PATTERN.search(reason)
    if not match:
        return None

    def number(raw: str | None) -> float | None:
        if raw is None:
            return None
        return float(raw) if raw.isdigit() else float(NUMBER_WORDS.get(raw.lower(), 0)) or None

    first, second = number(match.group(1)), number(match.group(2))
    largest = max(value for value in (first, second) if value is not None) if (first or second) else None
    if largest is None:
        return None
    return largest * UNIT_HOURS[match.group(3).lower()]


def _game_weekdays(reason: str) -> set[str]:
    found: set[str] = set()
    for pattern in GAME_WEEKDAY_PATTERNS:
        for match in pattern.finditer(reason):
            found.add(match.group(1).lower())
    return found


def assess_injury_note(
    *,
    status: Any,
    reason: Any,
    now_utc: Any = None,
    note_published_at: Any = None,
    game_day: Any = None,
    team_abbreviation: str | None = None,
    upcoming_opponent: str | None = None,
    teams: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Contrasta estado ESPN, texto de la nota, fecha de publicación y partido.

    ``game_day``: fecha (hora del Este) de la jornada analizada.
    ``upcoming_opponent``: abreviatura del rival de hoy del equipo del jugador.
    """
    normalized = normalize_status(status)
    status_class = _status_class(normalized)
    text = clean_scalar(reason)
    text = text if isinstance(text, str) else None
    signals = text_signals(text)
    progress = bool(text and PROGRESS_PATTERN.search(text))
    long_term = bool(text and LONG_TERM_PATTERN.search(text))
    preseason = bool(text and PRESEASON_PATTERN.search(text))
    consistency = _consistency(status_class, signals, text is not None)

    now = parse_timestamp(now_utc)
    published = parse_timestamp(note_published_at)
    age_hours: float | None = None
    if published is not None and now is not None:
        age_hours = round((now - published).total_seconds() / 3600, 2)

    day = _parse_day(game_day)
    weekdays = _game_weekdays(text) if text else set()
    mentions = mentioned_teams(text, teams or [], exclude=team_abbreviation) if text else set()
    horizon = _horizon_hours(text) if text else None

    freshness = "no_verificable"
    basis = "sin_fecha_de_publicacion"

    if text is None:
        basis = "sin_nota"
    elif preseason:
        freshness, basis = "desactualizada", "menciona_pretemporada"
    elif age_hours is not None and age_hours < 0:
        freshness, basis = "no_verificable", "fecha_de_publicacion_futura"
    elif long_term and not weekdays:
        if age_hours is None:
            freshness, basis = "no_verificable", "sin_fecha_de_publicacion"
        else:
            limit = horizon if horizon is not None else MAX_LONG_TERM_AGE_HOURS
            if age_hours > limit:
                freshness, basis = "desactualizada", "plazo_de_reevaluacion_superado"
            else:
                freshness, basis = "vigente", "dentro_del_plazo_de_reevaluacion"
    elif weekdays and day is not None:
        today_name = WEEKDAYS[day.weekday()]
        if today_name not in weekdays:
            freshness, basis = "desactualizada", "referencia_a_otro_dia"
        elif mentions and upcoming_opponent:
            if upcoming_opponent in mentions:
                freshness, basis = "vigente", "dia_y_rival_coinciden"
            else:
                freshness, basis = "desactualizada", "rival_distinto_al_de_hoy"
        else:
            freshness, basis = "vigente", "dia_coincide_con_la_jornada"
    elif mentions and upcoming_opponent:
        if upcoming_opponent in mentions:
            freshness, basis = "vigente", "rival_coincide"
        else:
            freshness, basis = "desactualizada", "rival_distinto_al_de_hoy"
    elif age_hours is not None:
        limit = MAX_LONG_TERM_AGE_HOURS if long_term else MAX_SHORT_NOTE_AGE_HOURS
        if age_hours > limit:
            freshness, basis = "desactualizada", "nota_antigua"
        else:
            freshness, basis = "vigente", "fecha_reciente"

    # Una fecha conocida y antigua prevalece sobre una coincidencia de día/rival.
    if (
        freshness == "vigente"
        and age_hours is not None
        and age_hours > (MAX_LONG_TERM_AGE_HOURS if long_term else MAX_SHORT_NOTE_AGE_HOURS)
        and not (long_term and horizon is not None and age_hours <= horizon)
    ):
        freshness, basis = "desactualizada", "nota_antigua"

    reasons: list[str] = []
    if consistency == "contradiccion":
        reasons.append(f"texto_indica_{signals[0] if signals else 'otro_estado'}_y_estado_es_{normalized or 'desconocido'}")
    elif consistency == "mixto":
        reasons.append("texto_con_senales_mixtas:" + "+".join(signals))
    elif consistency == "sin_senal_en_texto":
        reasons.append("texto_sin_senal_de_disponibilidad")
    elif consistency == "sin_texto":
        reasons.append("sin_texto_para_contrastar")
    elif consistency == "estado_desconocido":
        reasons.append("estado_espn_desconocido")
    if progress:
        reasons.append("texto_indica_progreso_de_recuperacion")
    if freshness == "desactualizada":
        reasons.append(f"nota_desactualizada:{basis}")
    elif freshness == "no_verificable":
        reasons.append(f"vigencia_no_verificable:{basis}")

    if freshness == "desactualizada":
        reliability = RELIABILITY_STALE
    elif freshness == "vigente" and consistency == "consistente" and not progress:
        reliability = RELIABILITY_CONFIRMED
    else:
        reliability = RELIABILITY_UNCERTAIN

    return {
        "status_espn": clean_scalar(status),
        "text_signals": signals,
        "consistency": consistency,
        "freshness": freshness,
        "freshness_basis": basis,
        "note_published_at": published.isoformat() if published else None,
        "note_age_hours": age_hours,
        "reliability": reliability,
        "reasons": reasons,
        "status_confirmed": clean_scalar(status) if reliability == RELIABILITY_CONFIRMED else None,
    }


def availability_label(detail: str | None, assessment: dict[str, Any] | None) -> str:
    """Etiqueta corta para el resumen de texto: marca lo que no está confirmado."""
    label = detail or "desconocido"
    if not assessment:
        return label
    reliability = assessment.get("reliability")
    if reliability == RELIABILITY_CONFIRMED:
        return label
    tag = "DESACTUALIZADO" if reliability == RELIABILITY_STALE else "INCIERTO"
    return f"{label} [{tag}]"
