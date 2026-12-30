#!/usr/bin/env python3

from __future__ import annotations

import argparse
import json
import logging
import re
import unicodedata
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from feed_quality import assess_injury_note, clean_scalar
from report_classification import classify_report_type
from ingestion_common import (
    LOGGER,
    create_supabase_client,
    insert_ingestion_log,
    json_safe,
    load_environment,
    retry,
    update_ingestion_log,
    utc_now,
)
from supabase import Client


SOURCE = "espn"
DATASET = "injury_snapshots"
JOB = "injury_snapshots"
URL = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/injuries"
UPSERT_BATCH_SIZE = 100

# Estado para jugadores activos que ESPN no incluye en su reporte de lesiones.
# Ausencia de información NO equivale a "Available": se registra como Unknown
# con reported=False y sin motivo inventado.
UNREPORTED_STATUS = "Unknown"
UNREPORTED_DESIGNATION = "Unknown"

# Marc del texto de la nota para derivar la categoría de disponibilidad.
# Cubren las frases de ESPN ("is questionable", "listed as probable", ...) y
# los plazos ("will be re-evaluated in ...", "week-to-week").
_DESIGNATION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("Doubtful", re.compile(r"\bdoubtful\b", re.I)),
    ("Probable", re.compile(r"\bprobable\b", re.I)),
    ("Questionable", re.compile(r"\bquestionable\b", re.I)),
    (
        "Day-To-Day",
        re.compile(r"\b(day[- ]to[- ]day|game[- ]time decision|gtd)\b", re.I),
    ),
)
_OUT_IN_TEXT = re.compile(
    r"\b(ruled out|will not play|won['’]t play|will miss|expected to miss|is out|are out|"
    r"listed as out|remains out|out indefinitely|out for the (?:season|year)|"
    r"season-ending|will be sidelined|has been sidelined|stepping away)\b",
    re.I,
)
_AVAILABLE_IN_TEXT = re.compile(r"\b(available|active|will play|cleared to play)\b", re.I)


def normalize_name(value: str) -> str:
    normalized = unicodedata.normalize("NFKD", value)
    ascii_text = normalized.encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", "", ascii_text.lower())


def fetch_report() -> dict[str, Any]:
    request = urllib.request.Request(
        URL,
        headers={
            "User-Agent": "BET-NBA-Analytics/1.0",
            "Accept": "application/json",
        },
    )

    def request_report() -> dict[str, Any]:
        with urllib.request.urlopen(request, timeout=30) as response:
            payload = json.loads(response.read().decode("utf-8"))
        if not isinstance(payload, dict):
            raise RuntimeError("ESPN devolvió una respuesta inválida")
        return payload

    return retry(request_report, "consulta de lesiones ESPN")


def fetch_active_players(client: Client) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    start = 0
    while True:
        end = start + 999

        def request() -> Any:
            return (
                client.table("players")
                .select("id,full_name,team_id")
                .eq("is_active", True)
                .order("full_name")
                .range(start, end)
                .execute()
            )

        page = retry(request, f"consulta jugadores activos {start}-{end}").data or []
        rows.extend(page)
        if len(page) < 1000:
            break
        start += 1000
    return rows


def extract_injuries(report: dict[str, Any]) -> list[dict[str, Any]]:
    """Extrae las lesiones reales del reporte de ESPN (sin inventar estado).

    Para cada lesión conserva la fila original completa en ``raw_payload`` y
    añade campos derivados (``fantasy_status``, ``injury_type``, ``return_date``,
    ``note_published_at``) que provienen de ESPN sin reinterpretarlos.
    """
    result: list[dict[str, Any]] = []
    for team in report.get("injuries") or []:
        if not isinstance(team, dict):
            continue
        team_name = str(team.get("displayName") or "").strip() or None
        for injury in team.get("injuries") or []:
            if not isinstance(injury, dict):
                continue
            athlete = injury.get("athlete")
            if not isinstance(athlete, dict):
                continue
            name = str(athlete.get("displayName") or "").strip()
            if not name:
                continue
            links = athlete.get("links") or []
            source_url = None
            if isinstance(links, list):
                source_url = next(
                    (
                        str(link.get("href"))
                        for link in links
                        if isinstance(link, dict)
                        and "playercard" in (link.get("rel") or [])
                        and link.get("href")
                    ),
                    None,
                )
            details = injury.get("details") if isinstance(injury.get("details"), dict) else {}
            fantasy = details.get("fantasyStatus") if isinstance(details.get("fantasyStatus"), dict) else {}
            fantasy_status = clean_scalar(
                fantasy.get("abbreviation") or fantasy.get("description")
            )
            injury_type = clean_scalar(details.get("type") or injury.get("type"))
            return_date = clean_scalar(details.get("returnDate"))
            note_published_at = clean_scalar(injury.get("date"))
            result.append(
                {
                    "name": name,
                    "team_name": team_name,
                    "status": str(injury.get("status") or "Unknown").strip(),
                    "reason": str(
                        injury.get("shortComment")
                        or injury.get("longComment")
                        or ""
                    ).strip()
                    or None,
                    "source_url": source_url,
                    "raw_payload": injury,
                    "fantasy_status": fantasy_status,
                    "injury_type": injury_type,
                    "return_date": return_date,
                    "note_published_at": note_published_at,
                }
            )
    return result


def _text_signals(reason: str | None) -> list[str]:
    """Señales de disponibilidad encontradas en el texto (mismo orden):
    doubtful, probable, questionable, day_to_day, out, available."""
    if not reason:
        return []
    signals: list[str] = []
    for label, pattern in _DESIGNATION_PATTERNS:
        if pattern.search(reason):
            signals.append(label)
    if _OUT_IN_TEXT.search(reason):
        signals.append("Out")
    if _AVAILABLE_IN_TEXT.search(reason):
        signals.append("Available")
    return signals


def derive_designation(
    status: str,
    reason: str | None,
    fantasy_status: str | None,
) -> str:
    """Categoría de disponibilidad derivada (sin sobrescribir ``status``).

    Prioridad:
    1. Señales fuertes de duda/parad. en el texto (doubtful/probable/questionable)
       o ``fantasyStatus == GTD``: una nota que dice "questionable" no debe
       seguir reportándose como "Out" (caso Jalen Duren).
    2. ``fantasyStatus == OUT`` → Out.
    3. Texto "day-to-day" / "game-time decision" → Day-To-Day.
    4. Texto "ruled out"/"will miss"... → Out.
    5. Status ESPN: Out / Day-To-Day / Available.
    6. Sin evidencia → Unknown (no se inventa estado).
    """
    normalized_status = str(status or "").strip().lower()
    normalized_fantasy = str(fantasy_status or "").strip().upper()
    signals = _text_signals(reason)

    # Señales de duda en texto: la más grave primero (Doubtful > Probable >
    # Questionable). Se aplican aunque ESPN marque `status=Out`: una nota que
    # dice "questionable for Wednesday's game" (Jalen Duren) significa que el
    # jugador está en duda, no definitivamente fuera; el `status` original se
    # conserva aparte sin sobrescribirlo.
    for candidate in ("Doubtful", "Probable", "Questionable"):
        if candidate in signals:
            return candidate
    if normalized_fantasy == "GTD":
        return "Day-To-Day"
    if normalized_fantasy == "OUT":
        return "Out"
    if "Day-To-Day" in signals:
        return "Day-To-Day"
    if "Out" in signals:
        return "Out"
    if normalized_status == "out":
        return "Out"
    if normalized_status in {"day-to-day", "day to day", "day_to_day"}:
        return "Day-To-Day"
    if normalized_status in {"available", "active"}:
        return "Available"
    if normalized_fantasy == "OFS":
        return "Out" if normalized_status == "out" else "Day-To-Day"
    return "Unknown"


def assess_row_freshness(
    *,
    status: str,
    reason: str | None,
    note_published_at: str | None,
    now_utc: str,
    game_day: str | None = None,
) -> dict[str, Any]:
    """Frescura/fiabilidad de una nota reutilizando ``feed_quality``.

    - Si hay ``note_published_at`` (``raw_payload.date``), se usa tal cual y
      ``assess_injury_note`` calcula ``note_age_hours``, ``freshness``
      (vigente/desactualizada/no_verificable) y ``reliability``.
    - Si no hay fecha de nota pero sí texto, no se puede afirmar vigencia: se
      conserva el resultado de ``feed_quality`` (``no_verificable``) y la
      fiabilidad queda ``incierto``.
    - Sin nota (``reason`` None) la fiabilidad es ``incierto``.
    """
    assessment = assess_injury_note(
        status=status,
        reason=reason,
        now_utc=now_utc,
        note_published_at=note_published_at,
        game_day=game_day,
    )
    return {
        "freshness": assessment["freshness"],
        "reliability": assessment["reliability"],
        "note_age_hours": assessment["note_age_hours"],
        "freshness_reasons": list(assessment["reasons"]),
        "freshness_basis": assessment["freshness_basis"],
        "text_signals": assessment["text_signals"],
        "consistency": assessment["consistency"],
    }


def build_rows(
    report: dict[str, Any],
    players: list[dict[str, Any]],
    *,
    now_utc: str | None = None,
    game_day: str | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    snapshot_at = str(report.get("timestamp") or utc_now())
    if snapshot_at.endswith("Z"):
        snapshot_at = snapshot_at[:-1] + "+00:00"
    parsed_snapshot = datetime.fromisoformat(snapshot_at)
    if parsed_snapshot.tzinfo is None:
        parsed_snapshot = parsed_snapshot.replace(tzinfo=timezone.utc)
    snapshot_at = parsed_snapshot.astimezone(timezone.utc).isoformat()
    now_utc = now_utc or snapshot_at
    if game_day is None:
        game_day = parsed_snapshot.astimezone(timezone(timedelta(hours=-5))).date().isoformat()

    injured = extract_injuries(report)
    injured_by_name = {
        normalize_name(item["name"]): item
        for item in injured
    }
    rows: list[dict[str, Any]] = []
    unmatched_report = [item for item in injured if normalize_name(item["name"]) not in {
        normalize_name(str(player["full_name"])) for player in players
    }]
    stats = {
        "reported": 0,
        "unreported": 0,
        "designation": {},
        "freshness": {},
        "stale": 0,
        "errores": 0,
        "sin_matching": [item["name"] for item in unmatched_report],
    }
    for player in players:
        player_id = str(player["id"])
        item = injured_by_name.get(normalize_name(str(player["full_name"])))
        if item:
            status = item["status"]
            reason = item["reason"]
            source_url = item["source_url"]
            raw_payload = item["raw_payload"]
            reported = True
            designation = derive_designation(
                status=status,
                reason=reason,
                fantasy_status=item.get("fantasy_status"),
            )
            freshness_info = assess_row_freshness(
                status=status,
                reason=reason,
                note_published_at=item.get("note_published_at"),
                now_utc=now_utc,
                game_day=game_day,
            )
            derived = {
                "reported": True,
                "designation": designation,
                "fantasy_status": item.get("fantasy_status"),
                "injury_type": item.get("injury_type"),
                "return_date": item.get("return_date"),
                "note_published_at": item.get("note_published_at"),
                "note_age_hours": freshness_info["note_age_hours"],
                "freshness": freshness_info["freshness"],
                "reliability": freshness_info["reliability"],
                "freshness_basis": freshness_info["freshness_basis"],
                "text_signals": freshness_info["text_signals"],
                "consistency": freshness_info["consistency"],
                "team_name": item.get("team_name"),
            }
            stats["reported"] += 1
            stats["designation"][designation] = stats["designation"].get(designation, 0) + 1
            stats["freshness"][freshness_info["freshness"]] = stats["freshness"].get(freshness_info["freshness"], 0) + 1
            if freshness_info["freshness"] == "desactualizada" or freshness_info["reliability"] == "desactualizado":
                stats["stale"] += 1
        else:
            # Sin fila en ESPN: NO es "Available". Es información ausente.
            status = UNREPORTED_STATUS
            designation = UNREPORTED_DESIGNATION
            reason = None
            source_url = None
            raw_payload = None
            reported = False
            derived = {
                "reported": False,
                "designation": designation,
                "note_published_at": None,
                "note_age_hours": None,
                "freshness": None,
                "reliability": None,
                "freshness_basis": "sin_reporte_espn",
                "team_name": None,
            }
            stats["unreported"] += 1
            stats["designation"][designation] = stats["designation"].get(designation, 0) + 1
        rows.append(
            {
                "player_id": player_id,
                "team_id": player.get("team_id"),
                "snapshot_at": snapshot_at,
                "status": status,
                "designation": designation,
                "reason": reason,
                "source": SOURCE,
                "source_url": source_url,
                "raw_payload": json_safe(raw_payload) if raw_payload is not None else None,
            }
        )
        # Campos derivados que no tienen columna propia se conservan en
        # raw_payload.derived (historial intacto, sin migración). Para jugadores
        # sin reporte se guarda un payload mínimo con reported=false.
        row = rows[-1]
        if reported:
            base = dict(row["raw_payload"] or {}) if isinstance(row["raw_payload"], dict) else {}
            base["derived"] = derived
            row["raw_payload"] = json_safe(base)
        else:
            row["raw_payload"] = json_safe({"derived": derived})
    return rows, stats


def upsert_rows(client: Client, rows: list[dict[str, Any]]) -> tuple[int, int]:
    upserted = 0
    failed = 0
    for start in range(0, len(rows), UPSERT_BATCH_SIZE):
        batch = rows[start : start + UPSERT_BATCH_SIZE]

        def request() -> Any:
            return (
                client.table("injury_snapshots")
                .upsert(
                    batch,
                    on_conflict="player_id,snapshot_at,source",
                )
                .execute()
            )

        try:
            retry(request, f"upsert lesiones {start}-{start + len(batch)}")
            upserted += len(batch)
        except Exception:
            failed += len(batch)
            LOGGER.exception("No se pudo guardar el lote de lesiones")
    return upserted, failed


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    parser = argparse.ArgumentParser(
        description="Ingesta lesiones actuales desde ESPN hacia Supabase",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Descarga y valida sin escribir",
    )
    parser.add_argument(
        "--game-day",
        default=None,
        help="Día de jornada ET (YYYY-MM-DD) para evaluar frescura de notas",
    )
    args = parser.parse_args()
    load_environment()

    run_id = str(uuid.uuid4())
    started_at = utc_now()
    client = create_supabase_client(not args.dry_run)
    if not args.dry_run:
        insert_ingestion_log(
            client,
            run_id,
            started_at,
            SOURCE,
            DATASET,
            JOB,
        )

    try:
        report = fetch_report()
        players = fetch_active_players(client)
        now_utc = utc_now()
        rows, stats = build_rows(report, players, now_utc=now_utc, game_day=args.game_day)
        LOGGER.info(
            "Lesiones: jugadores_activos=%s reportados=%s sin_reporte=%s designaciones=%s "
            "frescura=%s stale=%s sin_matching=%s",
            len(players),
            stats["reported"],
            stats["unreported"],
            stats["designation"],
            stats["freshness"],
            stats["stale"],
            len(stats["sin_matching"]),
        )
        if args.dry_run:
            LOGGER.info(
                "Dry-run: jugadores_activos=%s lesiones_reportadas=%s",
                len(players),
                stats["reported"],
            )
            return 0

        upserted, failed = upsert_rows(client, rows)
        status = "success" if failed == 0 else "partial"
        update_ingestion_log(
            client,
            run_id,
            status,
            utc_now(),
            len(rows),
            upserted,
            failed,
            None if failed == 0 else "Algunos registros no se pudieron guardar",
            {
                "reported": stats["reported"],
                "unreported": stats["unreported"],
                "designation": stats["designation"],
                "freshness": stats["freshness"],
                "stale": stats["stale"],
                "sin_matching": stats["sin_matching"][:20],
            },
        )
        return 0 if failed == 0 else 1
    except Exception as error:
        LOGGER.exception("Ingesta de lesiones falló")
        if not args.dry_run:
            update_ingestion_log(
                client,
                run_id,
                "failed",
                utc_now(),
                0,
                0,
                1,
                str(error),
                {"phase": "failed"},
            )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
