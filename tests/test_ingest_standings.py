from __future__ import annotations

import sys
import unittest
from datetime import date
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = ROOT_DIR / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

from ingest_standings import (  # noqa: E402
    build_standings_rows,
    parse_record,
)


def source_row(
    team_id: int,
    wins: int,
    losses: int,
    conference: str,
    division: str,
    division_rank: int,
    win_pct: float | None = None,
) -> dict:
    return {
        "TeamID": team_id,
        "Conference": conference,
        "Division": division,
        "DivisionRank": division_rank,
        "WINS": wins,
        "LOSSES": losses,
        "WinPCT": win_pct if win_pct is not None else round(wins / (wins + losses), 4),
        "CurrentStreak": "W 2",
        "HOME": "10-5",
        "ROAD": "6-1",
        "L10": "9-1",
    }


class IngestStandingsTests(unittest.TestCase):
    def test_parse_record(self) -> None:
        self.assertEqual(parse_record("9-1"), (9, 1))
        self.assertEqual(parse_record(" 10 - 2 "), (10, 2))
        self.assertIsNone(parse_record("W 2"))
        self.assertIsNone(parse_record(None))

    def test_build_maps_teams_and_ranks(self) -> None:
        source_rows = [
            source_row(1, 20, 3, "East", "Atlantic", 1),
            source_row(2, 18, 5, "East", "Atlantic", 2),
            source_row(3, 25, 2, "West", "Pacific", 1),
        ]
        rows, errors = build_standings_rows(
            source_rows,
            "2026-27",
            date(2026, 12, 30),
            "2026-12-30T00:00:00+00:00",
            {1: "team-east", 2: "team-east-2", 3: "team-west"},
        )
        self.assertEqual(errors, [])
        self.assertEqual(len(rows), 3)
        by_team = {row["team_id"]: row for row in rows}
        self.assertEqual(by_team["team-east"]["conference_rank"], 1)
        self.assertEqual(by_team["team-east-2"]["conference_rank"], 2)
        self.assertEqual(by_team["team-west"]["conference_rank"], 1)
        self.assertEqual(by_team["team-east"]["wins"], 20)
        self.assertEqual(by_team["team-east"]["losses"], 3)
        self.assertEqual(by_team["team-east"]["last_ten_record"], "9-1")

    def test_missing_team_is_error(self) -> None:
        rows, errors = build_standings_rows(
            [source_row(99, 10, 2, "East", "Atlantic", 1)],
            "2026-27",
            date(2026, 12, 30),
            "2026-12-30T00:00:00+00:00",
            {1: "team-east"},
        )
        self.assertEqual(rows, [])
        self.assertTrue(errors[0].startswith("Fila 1: equipo NBA 99 no mapeado"))


if __name__ == "__main__":
    unittest.main()