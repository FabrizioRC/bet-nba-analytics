from __future__ import annotations

import sys
import unittest
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = ROOT_DIR / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

from ingest_player_game_stats import (  # noqa: E402
    build_player_game_stats_rows,
    parse_minutes,
    validate_player_game_stat,
)


def source_stat() -> dict:
    return {
        "gameId": "0022600001",
        "teamId": 1610612737,
        "personId": 203500,
        "comment": "",
        "minutes": "33:15",
        "points": 11,
        "reboundsTotal": 7,
        "reboundsOffensive": 2,
        "reboundsDefensive": 5,
        "assists": 4,
        "steals": 1,
        "blocks": 2,
        "turnovers": 3,
        "fieldGoalsMade": 4,
        "fieldGoalsAttempted": 8,
        "fieldGoalsPercentage": 0.5,
        "freeThrowsMade": 3,
        "freeThrowsAttempted": 4,
        "freeThrowsPercentage": 0.75,
        "foulsPersonal": 2,
    }


def game() -> dict:
    return {
        "id": "game-uuid",
        "external_id": "0022600001",
        "season": "2026-27",
        "status": "finished",
    }


class IngestPlayerGameStatsTests(unittest.TestCase):
    def test_parse_minutes_formats(self) -> None:
        self.assertEqual(parse_minutes("33:15"), 33.25)
        self.assertEqual(parse_minutes("PT33M15.00S"), 33.25)
        self.assertEqual(parse_minutes("15:60"), 16.0)
        self.assertIsNone(parse_minutes(""))

    def test_validate_maps_internal_ids_and_raw_payload(self) -> None:
        row, error = validate_player_game_stat(
            source_stat(),
            game(),
            {203500: "player-uuid"},
            {1610612737: "team-uuid"},
            "2026-12-23T23:30:00+00:00",
        )
        self.assertIsNone(error)
        assert row is not None
        self.assertEqual(row["game_id"], "game-uuid")
        self.assertEqual(row["player_id"], "player-uuid")
        self.assertEqual(row["team_id"], "team-uuid")
        self.assertEqual(row["minutes"], 33.25)
        self.assertEqual(row["points"], 11)
        self.assertEqual(row["raw_payload"]["personal_fouls"], 2)
        self.assertEqual(row["raw_payload"]["field_goal_pct"], 0.5)
        self.assertEqual(row["raw_payload"]["free_throw_pct"], 0.75)

    def test_dnp_comment_sets_did_not_play(self) -> None:
        stat = source_stat()
        stat["comment"] = "DNP - Coach's Decision"
        stat["minutes"] = ""
        row, error = validate_player_game_stat(
            stat,
            game(),
            {203500: "player-uuid"},
            {1610612737: "team-uuid"},
            "2026-12-23T23:30:00+00:00",
        )
        self.assertIsNone(error)
        assert row is not None
        self.assertTrue(row["did_not_play"])
        self.assertIsNone(row["minutes"])

    def test_duplicate_player_in_game_is_rejected(self) -> None:
        rows, errors, skipped = build_player_game_stats_rows(
            game(),
            [source_stat(), source_stat()],
            {203500: "player-uuid"},
            {1610612737: "team-uuid"},
            "2026-12-23T23:30:00+00:00",
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(len(errors), 1)
        self.assertIn("jugador externo duplicado", errors[0])
        self.assertEqual(skipped, [])

    def test_missing_player_is_rejected(self) -> None:
        row, error = validate_player_game_stat(
            source_stat(),
            game(),
            {},
            {1610612737: "team-uuid"},
            "2026-12-23T23:30:00+00:00",
        )
        self.assertIsNone(row)
        self.assertIn("no existe en players", error)
        self.assertTrue(error.startswith("SKIP_MISSING_PLAYER"))


if __name__ == "__main__":
    unittest.main()
