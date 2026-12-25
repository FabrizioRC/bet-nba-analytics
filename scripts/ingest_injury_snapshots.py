#!/usr/bin/env python3

from __future__ import annotations

import argparse
import json
import logging
import re
import unicodedata
import urllib.request
import uuid
from datetime import datetime, timezone
from typing import Any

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
    result: list[dict[str, Any]] = []
    for team in report.get("injuries") or []:
        if not isinstance(team, dict):
            continue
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
            result.append(
                {
                    "name": name,
                    "status": str(injury.get("status") or "Unknown").strip(),
                    "reason": str(
                        injury.get("shortComment")
                        or injury.get("longComment")
                        or ""
                    ).strip()
                    or None,
                    "source_url": source_url,
                    "raw_payload": injury,
                }
            )
    return result


def build_rows(
    report: dict[str, Any],
    players: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], int]:
    snapshot_at = str(report.get("timestamp") or utc_now())
    if snapshot_at.endswith("Z"):
        snapshot_at = snapshot_at[:-1] + "+00:00"
    parsed_snapshot = datetime.fromisoformat(snapshot_at)
    if parsed_snapshot.tzinfo is None:
        parsed_snapshot = parsed_snapshot.replace(tzinfo=timezone.utc)
    snapshot_at = parsed_snapshot.astimezone(timezone.utc).isoformat()

    injured = extract_injuries(report)
    injured_by_name = {
        normalize_name(item["name"]): item
        for item in injured
    }
    rows: list[dict[str, Any]] = []
    for player in players:
        player_id = str(player["id"])
        item = injured_by_name.get(normalize_name(str(player["full_name"])))
        if item:
            status = item["status"]
            reason = item["reason"]
            source_url = item["source_url"]
            raw_payload = item["raw_payload"]
        else:
            status = "Available"
            reason = "Sin lesión reportada por ESPN"
            source_url = None
            raw_payload = None
        rows.append(
            {
                "player_id": player_id,
                "team_id": player.get("team_id"),
                "snapshot_at": snapshot_at,
                "status": status,
                "designation": status,
                "reason": reason,
                "source": SOURCE,
                "source_url": source_url,
                "raw_payload": json_safe(raw_payload),
            }
        )
    return rows, len(injured)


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
    args = parser.parse_args()
    load_environment()

    run_id = str(uuid.uuid4())
    started_at = utc_now()
    client = create_supabase_client(not args.dry_run)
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
        rows, injured_count = build_rows(report, players)
        if args.dry_run:
            LOGGER.info(
                "Dry-run: jugadores_activos=%s lesiones_reportadas=%s",
                len(players),
                injured_count,
            )
            update_ingestion_log(
                client,
                run_id,
                "success",
                utc_now(),
                len(rows),
                0,
                0,
                None,
                {"phase": "dry-run", "injured": injured_count},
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
            {"injured": injured_count, "available": len(rows) - injured_count},
        )
        return 0 if failed == 0 else 1
    except Exception as error:
        LOGGER.exception("Ingesta de lesiones falló")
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
