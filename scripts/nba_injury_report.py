"""NBA Official Injury Report (PDF) como fuente complementaria de disponibilidad.

Fuente pública y oficial de la NBA:

    https://ak-static.cms.nba.com/referee/injury/Injury-Report_YYYY-MM-DD_HH_MMAM|PM.pdf

Cada PDF se publica en horarios fijos (hora del Este) y contiene, por partido,
una tabla con: Game Date, Game Time (ET), Matchup, Team, Player Name,
Current Status y Reason. Los equipos que aún no han enviado su reporte aparecen
como ``NOT YET SUBMITTED``.

Este módulo es el *lector* puro: no escribe en Supabase ni toca el feed. Las
funciones ``parse_pdf`` / ``parse_report_text`` no tienen red y son las que se
prueban con fixtures; ``select_latest_report`` / ``download_report`` consultan
la red con ``urllib`` (stdlib).

Reglas de lectura (conservadoras):

- ``Current Status`` se conserva tal cual lo publica la NBA (Available, Out,
  Questionable, Probable, Doubtful).
- Un jugador que no aparece en el reporte **no** es ``Available``: no se genera
  fila.
- ``NOT YET SUBMITTED`` es un equipo pendiente de reporte, no un estado de
  ningún jugador.
- El parser lee por coordenadas (columna) para no mezclar celdas; si la
  posición no se puede determinar, la fila se marca como no parseada y se
  informa en ``warnings`` en lugar de inventar valores.
"""

from __future__ import annotations

import re
import unicodedata
import urllib.error
import urllib.request
import zlib
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any

BASE_URL = "https://ak-static.cms.nba.com/referee/injury"
REPORT_PREFIX = "Injury-Report"
USER_AGENT = "BET-NBA-Analytics/1.0"

# Horarios fijos en los que la NBA publica el Injury Report (hora del Este).
# Se prueban todos los del día; el más reciente publicado es el vigente.
REPORT_SLOTS: tuple[str, ...] = (
    "01:00AM",
    "05:00AM",
    "11:30AM",
    "12:00PM",
    "01:00PM",
    "02:00PM",
    "03:00PM",
    "03:30PM",
    "04:00PM",
    "04:30PM",
    "05:00PM",
    "05:30PM",
    "06:00PM",
    "07:00PM",
    "07:30PM",
    "08:00PM",
    "09:00PM",
    "10:00PM",
)

EASTERN = timezone(timedelta(hours=-5))  # ET fijo (sin DST) para el corte de jornada

STATUS_ORDER = ("Available", "Out", "Questionable", "Probable", "Doubtful")
STATUS_BY_LOWER = {status.lower(): status for status in STATUS_ORDER}
NOT_YET_SUBMITTED = "NOT YET SUBMITTED"

# Columnas del PDF (x inicial en puntos; tomadas del layout real).
COLUMN_NAMES = ("game_date", "game_time", "matchup", "team", "player", "status", "reason")
COLUMN_X = (19.0, 115.0, 195.0, 260.0, 420.0, 581.0, 662.0)
COLUMN_TOLERANCE = 8.0

# Operadores de texto PDF: (x y) Td (texto) Tj  y  (texto) TJ.
_TJ_ESCAPE_RE = re.compile(r"\\([nrtbf()\\])")
_TJ_ESCAPE_MAP = {"n": "\n", "r": "\r", "t": "\t", "b": "\b", "f": "\f"}

_REPORT_HEADER_RE = re.compile(
    r"Injury\s+Report:\s*(?P<month>\d{1,2})/(?P<day>\d{1,2})/(?P<year>\d{2,4})\s+"
    r"(?P<hour>\d{1,2}):(?P<minute>\d{2})\s*(?P<ampm>AM|PM)",
    re.I,
)
_MATCHUP_RE = re.compile(r"^([A-Z]{2,4})@([A-Z]{2,4})$")


@dataclass
class OfficialPlayerRow:
    """Fila de jugador en el reporte oficial (estado + contexto del partido)."""

    player_name: str  # tal cual lo publica la NBA: "Castle, Stephon"
    team: str  # "San Antonio Spurs"
    status: str  # "Available" | "Out" | "Questionable" | "Probable" | "Doubtful"
    reason: str | None
    game_date: str  # ISO "2027-01-01" (fecha ET del partido)
    game_time_et: str | None  # "05:00 PM" ET del partido
    matchup: str  # "SAS@WAS"
    away_abbr: str
    home_abbr: str
    page: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "player_name": self.player_name,
            "team": self.team,
            "status": self.status,
            "reason": self.reason,
            "game_date": self.game_date,
            "game_time_et": self.game_time_et,
            "matchup": self.matchup,
            "away_abbr": self.away_abbr,
            "home_abbr": self.home_abbr,
            "page": self.page,
        }


@dataclass
class OfficialReport:
    """Reporte oficial parseado."""

    report_date: str | None  # "2027-01-01" (fecha publicada por la NBA)
    report_time_et: str | None  # "02:00 PM"
    report_published_at: str | None  # ISO UTC estimado (ET fijo) o Last-Modified
    source_url: str | None
    rows: list[OfficialPlayerRow] = field(default_factory=list)
    not_yet_submitted: list[dict[str, str]] = field(default_factory=list)
    matchups: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    raw_pages: int = 0

    def players_by_name(self) -> dict[str, list[OfficialPlayerRow]]:
        index: dict[str, list[OfficialPlayerRow]] = {}
        for row in self.rows:
            index.setdefault(normalize_player_name(row.player_name), []).append(row)
        return index

    def to_dict(self) -> dict[str, Any]:
        return {
            "report_date": self.report_date,
            "report_time_et": self.report_time_et,
            "report_published_at": self.report_published_at,
            "source_url": self.source_url,
            "rows": [row.to_dict() for row in self.rows],
            "not_yet_submitted": self.not_yet_submitted,
            "matchups": self.matchups,
            "warnings": self.warnings,
            "raw_pages": self.raw_pages,
        }


# ---------------------------------------------------------------------------
# Normalización
# ---------------------------------------------------------------------------


def strip_accents(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value)
    return "".join(char for char in normalized if not unicodedata.combining(char))


def normalize_player_name(value: str) -> str:
    """Normaliza un nombre para cruzar: "Castle, Stephon" -> "stephon castle"."""
    text = strip_accents(str(value or "")).strip()
    if not text:
        return ""
    if "," in text:
        last, first = text.split(",", 1)
        text = f"{first.strip()} {last.strip()}"
    text = re.sub(r"[^a-z0-9 ]+", " ", text.lower())
    return re.sub(r"\s+", " ", text).strip()


def normalize_status(value: Any) -> str | None:
    """Estado oficial canónico; ``None`` si no es un estado reconocido."""
    text = strip_accents(str(value or "")).strip().lower()
    if text in STATUS_BY_LOWER:
        return STATUS_BY_LOWER[text]
    return None


# ---------------------------------------------------------------------------
# Lectura de PDF (stdlib: streams FlateDecode con coordenadas)
# ---------------------------------------------------------------------------


def _pdf_unescape(text: str) -> str:
    def replace(match: re.Match[str]) -> str:
        char = match.group(1)
        return _TJ_ESCAPE_MAP.get(char, char)

    return _TJ_ESCAPE_RE.sub(replace, text)


def _iter_text_items(stream_text: str) -> list[dict[str, Any]]:
    """Extrae los textos con su posición (x, y) de un content stream.

    Cada operación ``Td`` es relativa: se mantiene el cursor del bloque ``BT``
    y se ignora todo lo que no sea texto entre ``Td``/``Tj``.
    """
    items: list[dict[str, Any]] = []
    # Recorrido secuencial simple de las operaciones relevantes.
    token_re = re.compile(
        r"(?P<td>(?:-?\d+(?:\.\d+)?)\s+(?:-?\d+(?:\.\d+)?)\s+Td)"
        r"|(?P<tj>\((?:\\.|[^\\)])*\)\s*Tj)"
        r"|(?P<tjarr>\[(?:[^\]]*)\]\s*TJ)"
        r"|(?P<bt>BT)"
        r"|(?P<et>ET)"
    )
    x = y = 0.0
    for match in token_re.finditer(stream_text):
        if match.group("bt"):
            x = y = 0.0
            continue
        if match.group("et"):
            continue
        if match.group("td"):
            dx, dy = re.match(r"(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)", match.group("td")).groups()  # type: ignore[union-attr]
            x += float(dx)
            y += float(dy)
            continue
        if match.group("tj"):
            raw = match.group("tj")
            text = raw[raw.index("(") + 1 : raw.rindex(")")]
            items.append({"x": x, "y": y, "text": _pdf_unescape(text)})
            continue
        if match.group("tjarr"):
            raw = match.group("tjarr")
            parts = re.findall(r"\((.*?)(?<!\\)\)", raw, re.S)
            text = "".join(_pdf_unescape(part) for part in parts)
            items.append({"x": x, "y": y, "text": text})
    return items


def extract_pdf_text_streams(pdf_bytes: bytes) -> list[str]:
    """Devuelve los content streams de texto descomprimidos (uno por página)."""
    streams = re.findall(rb"stream\r?\n(.*?)\r?\nendstream", pdf_bytes, re.S)
    pages: list[str] = []
    for raw in streams:
        try:
            text = zlib.decompress(raw).decode("latin-1")
        except zlib.error:
            continue
        if "Tj" in text or "TJ" in text:
            pages.append(text)
    return pages


# ---------------------------------------------------------------------------
# Reconstrucción de filas por columna
# ---------------------------------------------------------------------------


def _column_for_x(x: float) -> str | None:
    """Columna a la que pertenece un texto según su coordenada x (por rango)."""
    if x < 110.0:
        return "game_date"
    if x < 190.0:
        return "game_time"
    if x < 255.0:
        return "matchup"
    if x < 415.0:
        return "team"
    if x < 575.0:
        return "player"
    if x < 655.0:
        return "status"
    return "reason"


def _cluster_rows(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Agrupa textos con la misma y (fila visual) y los ordena por x."""
    rows: list[dict[str, Any]] = []
    for item in items:
        row = None
        for candidate in rows:
            if abs(candidate["y"] - item["y"]) <= 3.0:
                row = candidate
                break
        if row is None:
            row = {"y": item["y"], "cells": []}
            rows.append(row)
        row["cells"].append(item)
    for row in rows:
        row["cells"].sort(key=lambda cell: cell["x"])
    # El PDF dibuja de abajo hacia arriba: el primer partido está en el y más
    # bajo de la página y el siguiente encima. El orden de lectura es y ascendente.
    rows.sort(key=lambda row: row["y"])
    return rows


def _row_to_cells(row: dict[str, Any]) -> dict[str, str]:
    """Convierte una fila visual en celdas por columna."""
    cells: dict[str, list[str]] = {}
    for cell in row["cells"]:
        name = _column_for_x(cell["x"])
        if name is None:
            continue
        cells.setdefault(name, []).append(cell["text"])
    return {name: " ".join(part for part in parts if part).strip() for name, parts in cells.items()}


def parse_report_text(pages: list[str]) -> dict[str, Any]:
    """Parsea el texto de las páginas del reporte oficial.

    Devuelve ``{"header": {...}, "rows": [...], "not_yet_submitted": [...],
    "matchups": [...], "warnings": [...]}``.
    """
    header: dict[str, Any] = {"report_date": None, "report_time_et": None}
    rows: list[dict[str, Any]] = []
    not_yet: list[dict[str, str]] = []
    matchups: list[dict[str, Any]] = []
    warnings: list[str] = []
    seen_matchups: set[tuple[str, str]] = set()
    # El partido/equipo continúa entre páginas: el contexto se conserva.
    page_context: dict[str, Any] = {}
    page_team = ""

    for page_index, page in enumerate(pages):
        items = _iter_text_items(page)
        if not items:
            continue
        # Cabecera del reporte (fecha/hora de publicación).
        joined = " ".join(item["text"] for item in items[:40])
        match = _REPORT_HEADER_RE.search(joined)
        if match and header["report_date"] is None:
            year = int(match.group("year"))
            if year < 100:
                year += 2000
            header["report_date"] = f"{year:04d}-{int(match.group('month')):02d}-{int(match.group('day')):02d}"
            hour = int(match.group("hour"))
            ampm = match.group("ampm").upper()
            if ampm == "PM" and hour != 12:
                hour += 12
            if ampm == "AM" and hour == 12:
                hour = 0
            header["report_time_et"] = f"{hour:02d}:{match.group('minute')}"

        # La columna Reason puede ocupar varias líneas (cada una en su propio y,
        # a veces incluso por encima de la fila del jugador en el content
        # stream). Se separa de las filas de datos y se asigna después por
        # proximidad vertical a la fila del jugador.
        reason_items = [item for item in items if item["x"] >= 655.0]
        data_items = [item for item in items if item["x"] < 655.0]
        visual_rows = _cluster_rows(data_items)
        current_context: dict[str, Any] = dict(page_context)
        current_team = page_team
        for visual in visual_rows:
            cells = _row_to_cells(visual)
            if not cells:
                continue
            row_text = " ".join(cell["text"] for cell in visual["cells"])
            game_date = cells.get("game_date", "")
            game_time = cells.get("game_time", "")
            matchup = cells.get("matchup", "")
            team = cells.get("team", "")
            player = cells.get("player", "")
            status = cells.get("status", "")
            # Cabeceras de página / columnas / títulos: no son datos.
            if "Page" in row_text and " of " in row_text and not status:
                continue
            if "Game Date" in row_text and "Player" in row_text and "Current" in row_text:
                continue
            if "Injury Report:" in row_text:
                continue

            # Contexto de partido: aparece en la primera fila de cada partido.
            # La celda de fecha puede traer "01/01/2027 07:30 (ET)".
            context = dict(current_context)
            date_source = f"{game_date} {game_time}".strip()
            date_match = re.search(r"(\d{1,2})/(\d{1,2})/(\d{2,4})", date_source)
            if date_match:
                year = int(date_match.group(3))
                if year < 100:
                    year += 2000
                context["game_date"] = f"{year:04d}-{int(date_match.group(1)):02d}-{int(date_match.group(2)):02d}"
            time_match = re.search(r"(\d{1,2}:\d{2})", f"{game_time} {game_date}")
            if time_match:
                context["game_time_et"] = time_match.group(1)
            matchup_match = _MATCHUP_RE.match(matchup.strip())
            if matchup_match:
                context["matchup"] = matchup.strip()
                context["away_abbr"] = matchup_match.group(1)
                context["home_abbr"] = matchup_match.group(2)
            current_context = context

            # El nombre de equipo solo aparece en la primera fila de cada equipo;
            # se conserva para las filas siguientes del mismo bloque.
            if team:
                current_team = team
                key = context.get("matchup", "")
                if key and key not in seen_matchups:
                    seen_matchups.add(key)
                    matchups.append(
                        {
                            "game_date": context.get("game_date"),
                            "game_time_et": context.get("game_time_et"),
                            "matchup": key,
                            "away_abbr": context.get("away_abbr"),
                            "home_abbr": context.get("home_abbr"),
                            "teams": [team],
                        }
                    )
                elif key:
                    for entry in matchups:
                        if entry.get("matchup") == key and team not in entry["teams"]:
                            entry["teams"].append(team)
                            break

            # "NOT YET SUBMITTED" (equipo pendiente de reporte): no es un
            # estado de jugador ni implica disponibilidad. El texto puede estar
            # en la columna Reason (se lee después) o en el propio status.
            if "NOT YET" in status.upper() or status.replace(" ", "").upper() == "NOTYETSUBMITTED":
                key = (context.get("matchup", ""), current_team)
                if key not in seen_matchups:
                    seen_matchups.add(key)
                    not_yet.append(
                        {
                            "team": current_team or team,
                            "game_date": context.get("game_date"),
                            "game_time_et": context.get("game_time_et"),
                            "matchup": context.get("matchup"),
                        }
                    )
                continue

            canonical_status = normalize_status(status)
            if canonical_status is None:
                # Fila con datos pero sin estado reconocible: se avisa y no se inventa.
                if player and status:
                    warnings.append(
                        f"fila_sin_estado_reconocible: page={page_index + 1} player={player!r} status={status!r}"
                    )
                continue
            if not player:
                warnings.append(f"fila_sin_jugador: page={page_index + 1} status={canonical_status}")
                continue
            if not current_context.get("matchup"):
                warnings.append(f"fila_sin_partido: page={page_index + 1} player={player!r}")
                continue
            row_data = {
                "player_name": player,
                "team": current_team or team,
                "status": canonical_status,
                "reason": None,
                "game_date": current_context.get("game_date"),
                "game_time_et": current_context.get("game_time_et"),
                "matchup": current_context.get("matchup"),
                "away_abbr": current_context.get("away_abbr"),
                "home_abbr": current_context.get("home_abbr"),
                "page": page_index + 1,
                "_y": visual["y"],
                "_team": current_team or team,
            }
            rows.append(row_data)
            page_context = current_context
            page_team = current_team

        # Asignar las líneas de Reason a la fila de jugador más cercana por y
        # (el motivo puede ocupar varias líneas, con y en cualquier sentido
        # respecto a la fila del jugador). Las palabras de una misma línea se
        # ordenan por x para reconstruir el texto.
        page_rows = [row for row in rows if row.get("page") == page_index + 1 and "_y" in row]
        grouped_reason: dict[float, list[dict[str, Any]]] = {}
        for item in reason_items:
            key = round(float(item["y"]) * 2) / 2  # agrupa por y con 0.5 de tolerancia
            grouped_reason.setdefault(key, []).append(item)
        for line_key in sorted(grouped_reason):
            parts = sorted(grouped_reason[line_key], key=lambda item: item["x"])
            text = " ".join((part.get("text") or "").strip() for part in parts).strip()
            text = re.sub(r"\s+", " ", text)
            if not text:
                continue
            normalized_reason = text.replace(" ", "").lower()
            if normalized_reason in {"reason", "notyetsubmitted"}:
                if normalized_reason == "notyetsubmitted":
                    team_row = None
                    for row in page_rows:
                        if abs(row["_y"] - line_key) <= 30.0 and row.get("_team"):
                            team_row = row
                            break
                    team_name = team_row["_team"] if team_row else ""
                    key = (page_context.get("matchup", "") if page_context else "", team_name)
                    if key not in seen_matchups and team_name:
                        seen_matchups.add(key)
                        not_yet.append(
                            {
                                "team": team_name,
                                "game_date": page_context.get("game_date"),
                                "game_time_et": page_context.get("game_time_et"),
                                "matchup": page_context.get("matchup"),
                            }
                        )
                continue
            best_row = None
            best_distance = None
            for row in page_rows:
                distance = abs(row["_y"] - line_key)
                if distance > 30.0:
                    continue
                if best_distance is None or distance < best_distance:
                    best_distance = distance
                    best_row = row
            if best_row is None:
                # Línea de motivo sin fila cercana: se registra aviso, no se inventa.
                warnings.append(f"motivo_sin_fila: page={page_index + 1} text={text!r}")
                continue
            best_row["reason"] = ((best_row.get("reason") or "") + " " + text).strip()

    for row in rows:
        row.pop("_y", None)
        row.pop("_team", None)

    return {
        "header": header,
        "rows": rows,
        "not_yet_submitted": not_yet,
        "matchups": matchups,
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# Fecha/hora del reporte
# ---------------------------------------------------------------------------


def _et_to_utc(game_date: str | None, time_et: str | None) -> str | None:
    """Convierte fecha + hora ET (24h "HH:MM") a ISO UTC (ET fijo -05:00)."""
    if not game_date or not time_et:
        return None
    try:
        hour, minute = (int(part) for part in time_et.split(":"))
        parsed = datetime.fromisoformat(game_date).replace(hour=hour, minute=minute, tzinfo=EASTERN)
    except ValueError:
        return None
    return parsed.astimezone(timezone.utc).isoformat()


def report_published_at(report_date: str | None, report_time_et: str | None) -> str | None:
    return _et_to_utc(report_date, report_time_et)


def parse_pdf(
    pdf_bytes: bytes,
    *,
    source_url: str | None = None,
    last_modified: str | None = None,
) -> OfficialReport:
    """Parsea un PDF oficial completo a ``OfficialReport``."""
    pages = extract_pdf_text_streams(pdf_bytes)
    parsed = parse_report_text(pages)
    header = parsed["header"]  # noqa: F841
    published = report_published_at(header.get("report_date"), header.get("report_time_et"))
    if published is None and last_modified:
        try:
            from email.utils import parsedate_to_datetime

            published = parsedate_to_datetime(last_modified).astimezone(timezone.utc).isoformat()
        except (TypeError, ValueError):
            published = None
    rows = [
        OfficialPlayerRow(
            player_name=item["player_name"],
            team=item.get("team") or "",
            status=item["status"],
            reason=item.get("reason"),
            game_date=item.get("game_date") or "",
            game_time_et=item.get("game_time_et"),
            matchup=item.get("matchup") or "",
            away_abbr=item.get("away_abbr") or "",
            home_abbr=item.get("home_abbr") or "",
            page=item.get("page"),
        )
        for item in parsed["rows"]
    ]
    return OfficialReport(
        report_date=header.get("report_date"),
        report_time_et=header.get("report_time_et"),
        report_published_at=published,
        source_url=source_url,
        rows=rows,
        not_yet_submitted=parsed["not_yet_submitted"],
        matchups=parsed["matchups"],
        warnings=parsed["warnings"],
        raw_pages=len(pages),
    )


# ---------------------------------------------------------------------------
# Localizar y descargar el reporte más reciente (red, stdlib)
# ---------------------------------------------------------------------------


def report_url(report_date: str, slot: str) -> str:
    """URL del reporte para una fecha ISO (YYYY-MM-DD) y un horario.

    El horario puede venir como ``05:00PM`` o ``05_00PM``: en el CDN el nombre
    del archivo usa guion bajo (``Injury-Report_2027-01-01_05_00PM.pdf``).
    """
    file_slot = slot.replace(":", "_")
    return f"{BASE_URL}/{REPORT_PREFIX}_{report_date}_{file_slot}.pdf"


def _head(url: str, timeout: int = 20) -> dict[str, Any] | None:
    request = urllib.request.Request(url, method="HEAD", headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return {
                "status": response.status,
                "last_modified": response.headers.get("Last-Modified"),
                "content_length": response.headers.get("Content-Length"),
            }
    except urllib.error.HTTPError as error:
        if error.code in {403, 404}:
            return None
        raise
    except urllib.error.URLError:
        return None


def download_report(url: str, timeout: int = 30) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def find_available_slots(report_date: str, *, timeout: int = 20) -> list[dict[str, Any]]:
    """Slots publicados para una fecha ISO, ordenados por publicación (más nuevo primero)."""
    from email.utils import parsedate_to_datetime

    found: list[dict[str, Any]] = []
    for slot in REPORT_SLOTS:
        url = report_url(report_date, slot)
        head = _head(url, timeout=timeout)
        if head is None:
            continue
        last_modified = head.get("last_modified")
        published_ts = 0.0
        if last_modified:
            try:
                published_ts = parsedate_to_datetime(last_modified).timestamp()
            except (TypeError, ValueError):
                published_ts = 0.0
        found.append(
            {
                "slot": slot,
                "url": url,
                "last_modified": last_modified,
                "published_ts": published_ts,
                "content_length": head.get("content_length"),
            }
        )
    found.sort(key=lambda item: (item["published_ts"], item["slot"]), reverse=True)
    return found


def select_latest_report(
    report_date: str | None = None,
    *,
    timeout: int = 20,
    dates: list[str] | None = None,
) -> dict[str, Any] | None:
    """Localiza el reporte oficial más reciente para una fecha (o lista de fechas).

    ``report_date`` es la fecha ET de la jornada (por defecto: hoy en ET).
    Devuelve el metadato del slot elegido, o ``None`` si no hay ninguno.
    """
    candidate_dates = dates or [report_date or date.today().isoformat()]
    candidates: list[dict[str, Any]] = []
    for day in candidate_dates:
        for slot in find_available_slots(day, timeout=timeout):
            slot["report_date"] = day
            candidates.append(slot)
    if not candidates:
        return None
    candidates.sort(key=lambda item: (item["published_ts"], item["report_date"], item["slot"]), reverse=True)
    return candidates[0]


def select_latest_report_before(
    deadline_utc: Any,
    *,
    report_date: str | None = None,
    dates: list[str] | None = None,
    timeout: int = 20,
) -> dict[str, Any] | None:
    """Reporte oficial más reciente publicado **antes** de ``deadline_utc``.

    Se usa para no confirmar disponibilidad con un reporte publicado después
    del inicio de un partido. ``deadline_utc`` acepta datetime o ISO-8601.
    """
    if isinstance(deadline_utc, datetime):
        deadline = deadline_utc
    else:
        text = str(deadline_utc or "").strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        deadline = datetime.fromisoformat(text)
    if deadline.tzinfo is None:
        deadline = deadline.replace(tzinfo=timezone.utc)
    deadline_ts = deadline.timestamp()

    candidate_dates = dates or [report_date or deadline.astimezone(EASTERN).date().isoformat()]
    candidates: list[dict[str, Any]] = []
    for day in candidate_dates:
        for slot in find_available_slots(day, timeout=timeout):
            if slot["published_ts"] > deadline_ts:
                continue
            slot["report_date"] = day
            candidates.append(slot)
    if not candidates:
        return None
    candidates.sort(key=lambda item: (item["published_ts"], item["report_date"], item["slot"]), reverse=True)
    return candidates[0]


def load_reports_for_date(
    report_date: str,
    *,
    timeout: int = 30,
    max_slots: int | None = None,
) -> list[OfficialReport]:
    """Descarga y parsea los reportes publicados para una fecha (más nuevo primero).

    Devuelve una lista de ``OfficialReport`` con ``source_url`` y
    ``report_published_at``. Los errores de descarga se ignoran (se devuelven
    los reportes que sí se pudieron leer) para no romper el flujo.
    """
    slots = find_available_slots(report_date, timeout=timeout)
    if max_slots is not None:
        slots = slots[:max_slots]
    reports: list[OfficialReport] = []
    for slot in slots:
        try:
            data = download_report(slot["url"], timeout=timeout)
        except Exception:  # noqa: BLE001
            continue
        report = parse_pdf(data, source_url=slot["url"], last_modified=slot.get("last_modified"))
        report.report_slot = slot["slot"]  # type: ignore[attr-defined]
        if report.report_published_at is None:
            report.report_published_at = datetime.fromtimestamp(
                slot.get("published_ts") or 0, tz=timezone.utc
            ).isoformat()
        reports.append(report)
    reports.sort(key=lambda report: str(report.report_published_at or ""), reverse=True)
    return reports


def select_report_for_game(
    reports: list[OfficialReport],
    *,
    game_start_utc: Any = None,
    game_day: str | None = None,
) -> OfficialReport | None:
    """Reporte más reciente de una lista que sea anterior al inicio del partido.

    Si ``game_start_utc`` es ``None``, devuelve el más reciente. Si ningún
    reporte es anterior al inicio, devuelve ``None`` (no se confirma con un
    reporte posterior al inicio). Solo se consideran reportes del día de la
    jornada cuando ``game_day`` está presente.
    """
    candidates = list(reports)
    if game_day:
        candidates = [
            report
            for report in candidates
            if not report.report_date or str(report.report_date)[:10] == str(game_day)[:10]
        ]
    if game_start_utc is not None:
        start: datetime | None = game_start_utc if isinstance(game_start_utc, datetime) else None
        if start is None:
            text = str(game_start_utc).strip()
            if text.endswith("Z"):
                text = text[:-1] + "+00:00"
            start = datetime.fromisoformat(text)
        if start.tzinfo is None:
            start = start.replace(tzinfo=timezone.utc)
        start_ts = start.timestamp()
        filtered: list[OfficialReport] = []
        for report in candidates:
            published = report.report_published_at
            if not published:
                continue
            text = str(published).strip()
            if text.endswith("Z"):
                text = text[:-1] + "+00:00"
            try:
                ts = datetime.fromisoformat(text).timestamp()
            except ValueError:
                continue
            if ts <= start_ts:
                filtered.append(report)
        candidates = filtered
    if not candidates:
        return None
    candidates.sort(key=lambda report: str(report.report_published_at or ""), reverse=True)
    return candidates[0]
