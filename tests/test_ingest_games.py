from __future__ import annotations

import sys
import unittest
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = ROOT_DIR / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

from ingest_games import (  # noqa: E402
    build_game_rows,
    normalize_game_status,
    parse_game_datetime,
    validate_game,
)


def source_game(game_id: str = "0022600001") -> dict:
    return {
        "gameId": game_id,
        "gameDateTimeUTC": "2026-12-23T23:00:00Z",
        "gameStatus": 3,
        "gameStatusText": "Final",
        "postponedStatus": "N",
        "awayTeam": {"teamId": 1610612737, "score": 101},
        "homeTeam": {"teamId": 1610612738, "score": 99},
    }


class IngestGamesTests(unittest.TestCase):
    def test_normalize_game_status(self) -> None:
        self.assertEqual(normalize_game_status(1, "Scheduled", "N"), "scheduled")
        self.assertEqual(normalize_game_status(2, "Q2 5:14", "N"), "in_progress")
        self.assertEqual(normalize_game_status(3, "Final", "N"), "finished")
        self.assertEqual(
            normalize_game_status(1, "Postponed", "N"),
            "postponed",
        )
        self.assertEqual(
            normalize_game_status(1, "Canceled", "N"),
            "cancelled",
        )

    def test_parse_game_datetime_to_utc(self) -> None:
        parsed = parse_game_datetime("2026-12-23T23:00:00Z")
        self.assertEqual(parsed.date().isoformat(), "2026-12-23")
        self.assertEqual(parsed.tzinfo.utcoffset(parsed).total_seconds(), 0)

    def test_validate_final_game_maps_team_uuids(self) -> None:
        row, error = validate_game(
            source_game(),
            "2026-27",
            {
                1610612737: "away-uuid",
                1610612738: "home-uuid",
            },
            "2026-12-23T23:30:00+00:00",
        )
        self.assertIsNone(error)
        self.assertIsNotNone(row)
        assert row is not None
        self.assertEqual(row["external_id"], "0022600001")
        self.assertEqual(row["away_team_id"], "away-uuid")
        self.assertEqual(row["home_team_id"], "home-uuid")
        self.assertEqual(row["away_score"], 101)
        self.assertEqual(row["home_score"], 99)
        self.assertEqual(row["status"], "finished")

    def test_scheduled_game_has_no_scores(self) -> None:
        game = source_game()
        game["gameStatus"] = 1
        game["gameStatusText"] = "Scheduled"
        game["awayTeam"]["score"] = 0
        game["homeTeam"]["score"] = 0
        row, error = validate_game(
            game,
            "2026-27",
            {
                1610612737: "away-uuid",
                1610612738: "home-uuid",
            },
            "2026-12-23T23:30:00+00:00",
        )
        self.assertIsNone(error)
        assert row is not None
        self.assertEqual(row["status"], "scheduled")
        self.assertIsNone(row["away_score"])
        self.assertIsNone(row["home_score"])

    def test_duplicate_external_id_is_rejected(self) -> None:
        rows, errors, status_counts, skipped = build_game_rows(
            [source_game(), source_game()],
            "2026-27",
            {
                1610612737: "away-uuid",
                1610612738: "home-uuid",
            },
            "2026-12-23T23:30:00+00:00",
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(len(errors), 1)
        self.assertIn("gameId duplicado", errors[0])
        self.assertEqual(status_counts["finished"], 1)
        self.assertEqual(skipped, [])

    def test_non_nba_team_is_skipped_not_treated_as_error(self) -> None:
        game = source_game()
        game["awayTeam"]["teamId"] = 50015
        rows, errors, status_counts, skipped = build_game_rows(
            [game],
            "2026-27",
            {1610612738: "home-uuid"},
            "2026-12-23T23:30:00+00:00",
        )
        self.assertEqual(rows, [])
        self.assertEqual(errors, [])
        self.assertEqual(status_counts["finished"], 0)
        self.assertEqual(len(skipped), 1)
        self.assertIn("NON_NBA_TEAM", skipped[0])


if __name__ == "__main__":
    unittest.main()
