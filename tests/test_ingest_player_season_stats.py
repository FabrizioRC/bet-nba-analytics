from __future__ import annotations

import sys
import unittest
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = ROOT_DIR / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

from ingest_player_season_stats import (  # noqa: E402
    build_season_rows,
    validate_season_stat,
)


def totals_row() -> dict:
    return {
        "PLAYER_ID": 203500,
        "TEAM_ID": 1610612737,
        "GP": 30,
        "MIN": 1000.5,
        "PTS": 450,
        "REB": 210,
        "OREB": 50,
        "DREB": 160,
        "AST": 120,
        "STL": 30,
        "BLK": 15,
        "TOV": 60,
        "PF": 75,
        "FGM": 160,
        "FGA": 340,
        "FG_PCT": 0.4706,
        "FG3M": 40,
        "FG3A": 100,
        "FG3_PCT": 0.4,
        "FTM": 90,
        "FTA": 110,
        "FT_PCT": 0.8182,
        "PLUS_MINUS": -25,
    }


def per_game_row() -> dict:
    return {
        "PLAYER_ID": 203500,
        "TEAM_ID": 1610612737,
        "GP": 30,
        "MIN": 33.35,
        "PTS": 15.0,
        "REB": 7.0,
        "OREB": 1.67,
        "DREB": 5.33,
        "AST": 4.0,
        "STL": 1.0,
        "BLK": 0.5,
        "TOV": 2.0,
        "PF": 2.5,
        "PLUS_MINUS": -0.83,
    }


class IngestPlayerSeasonStatsTests(unittest.TestCase):
    def test_validate_maps_internal_ids_and_negative_plus_minus(self) -> None:
        row, error = validate_season_stat(
            totals_row(),
            per_game_row(),
            "2026-27",
            "Regular Season",
            {203500: "player-uuid"},
            {1610612737: "team-uuid"},
            "2026-12-23T23:30:00+00:00",
        )
        self.assertIsNone(error)
        assert row is not None
        self.assertEqual(row["player_id"], "player-uuid")
        self.assertEqual(row["team_id"], "team-uuid")
        self.assertEqual(row["games_played"], 30)
        self.assertEqual(row["points_total"], 450)
        self.assertEqual(row["points_per_game"], 15.0)
        self.assertEqual(row["plus_minus_total"], -25)
        self.assertEqual(row["plus_minus_per_game"], -0.83)
        self.assertEqual(row["raw_payload"]["totals"]["PTS"], 450)

    def test_team_zero_is_skipped(self) -> None:
        totals = totals_row()
        totals["TEAM_ID"] = 0
        per_game = per_game_row()
        per_game["TEAM_ID"] = 0
        row, error = validate_season_stat(
            totals,
            per_game,
            "2026-27",
            "Regular Season",
            {203500: "player-uuid"},
            {},
            "2026-12-23T23:30:00+00:00",
        )
        self.assertIsNone(row)
        self.assertTrue(error.startswith("SKIP_NO_TEAM"))

    def test_missing_per_game_row_is_error(self) -> None:
        rows, errors, skipped = build_season_rows(
            [totals_row()],
            [],
            "2026-27",
            "Regular Season",
            {203500: "player-uuid"},
            {1610612737: "team-uuid"},
            "2026-12-23T23:30:00+00:00",
        )
        self.assertEqual(rows, [])
        self.assertEqual(skipped, [])
        self.assertIn("Sin datos por partido", errors[0])

    def test_duplicate_source_key_is_error(self) -> None:
        rows, errors, skipped = build_season_rows(
            [totals_row(), totals_row()],
            [per_game_row()],
            "2026-27",
            "Regular Season",
            {203500: "player-uuid"},
            {1610612737: "team-uuid"},
            "2026-12-23T23:30:00+00:00",
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(skipped, [])
        self.assertIn("Fila fuente duplicada", errors[0])


if __name__ == "__main__":
    unittest.main()
