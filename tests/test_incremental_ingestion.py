from __future__ import annotations

import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = ROOT_DIR / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

from ingest_games import (  # noqa: E402
    incremental_espn_days,
    is_counting_game,
)
from ingest_players import deactivate_stale_active_players  # noqa: E402


class CountingGameTests(unittest.TestCase):
    def test_regular_season_and_playoffs_count(self) -> None:
        self.assertTrue(is_counting_game("0022600001"))
        self.assertTrue(is_counting_game("0042600001"))
        self.assertTrue(is_counting_game("0062600001"))

    def test_preseason_and_all_star_are_excluded(self) -> None:
        self.assertFalse(is_counting_game("0012600001"))
        self.assertFalse(is_counting_game("0032600001"))

    def test_espn_ids_are_accepted(self) -> None:
        self.assertTrue(is_counting_game("ESPN-401909097"))
        # Evento ESPN sin prefijo ESPN- (formato de la fuente) también.
        self.assertTrue(is_counting_game("401909097"))


class IncrementalDaysTests(unittest.TestCase):
    def test_returns_none_without_existing_games(self) -> None:
        self.assertIsNone(incremental_espn_days("2026-27", None))
        self.assertIsNone(incremental_espn_days("2026-27", []))

    def test_only_recent_days_and_unfinished_past_games(self) -> None:
        now = datetime.now(timezone.utc)
        recent_day = now.strftime("%Y-%m-%dT17:00:00+00:00")
        old_scheduled_day = (now - timedelta(days=30)).strftime(
            "%Y-%m-%dT17:00:00+00:00"
        )
        old_in_progress_day = (now - timedelta(days=20)).strftime(
            "%Y-%m-%dT18:00:00+00:00"
        )
        old_finished_day = (now - timedelta(days=40)).strftime(
            "%Y-%m-%dT19:00:00+00:00"
        )
        existing = [
            {
                "external_id": "0022600500",
                "status": "scheduled",
                "start_time_utc": recent_day,
            },
            {
                "external_id": "0022600001",
                "status": "scheduled",
                "start_time_utc": old_scheduled_day,
            },
            {
                "external_id": "0022600002",
                "status": "in_progress",
                "start_time_utc": old_in_progress_day,
            },
            {
                "external_id": "0022600003",
                "status": "finished",
                "start_time_utc": old_finished_day,
            },
        ]
        days = incremental_espn_days("2026-27", existing)
        assert days is not None
        # Días recientes siempre incluidos (~5 días).
        self.assertLessEqual(len(days), 12)
        # El partido en curso antiguo sí se consulta (día y vecinos).
        in_progress_day = datetime.fromisoformat(old_in_progress_day).date()
        self.assertIn(
            (in_progress_day - timedelta(hours=5)).strftime("%Y%m%d"),
            days,
        )
        # Un partido programado antiguo y uno finalizado NO se re-descargan.
        old_scheduled_dt = datetime.fromisoformat(old_scheduled_day).astimezone(
            timezone(timedelta(hours=-5))
        ).date()
        self.assertNotIn(old_scheduled_dt.strftime("%Y%m%d"), days)


class DeactivateStalePlayersTests(unittest.TestCase):
    def test_only_previous_active_missing_from_roster_are_deactivated(self) -> None:
        existing = [
            {"external_id": 1, "is_active": True},
            {"external_id": 2, "is_active": True},
            {"external_id": 3, "is_active": False},
            {"external_id": 4, "is_active": True},
        ]
        updated: list[int] = []
        calls: list[dict] = []

        class Query:
            def update(self, payload):
                calls.append(payload)
                return self

            def in_(self, field, values):
                updated.extend(values)
                return self

            def execute(self):
                return mock.Mock(data=[])

        client = mock.Mock()
        client.table.return_value = Query()
        count, errors = deactivate_stale_active_players(
            client,
            existing,
            active_ids={2},
            ingested_at="2026-12-25T00:00:00+00:00",
        )
        self.assertEqual(errors, [])
        self.assertEqual(count, 2)
        self.assertEqual(sorted(updated), [1, 4])
        self.assertEqual(calls[0]["is_active"], False)
        self.assertIsNone(calls[0]["team_id"])

    def test_no_stale_players_no_writes(self) -> None:
        existing = [{"external_id": 1, "is_active": True}]
        client = mock.Mock()
        count, errors = deactivate_stale_active_players(
            client, existing, active_ids={1}, ingested_at="x"
        )
        self.assertEqual((count, errors), (0, []))
        client.table.assert_not_called()


if __name__ == "__main__":
    unittest.main()
