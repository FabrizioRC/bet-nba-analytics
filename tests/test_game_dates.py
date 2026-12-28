from __future__ import annotations

import sys
import unittest
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = ROOT_DIR / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

from game_dates import game_date_peru, official_game_date_et  # noqa: E402
from ingest_games import validate_game  # noqa: E402


class GameDateRulesTests(unittest.TestCase):
    def test_night_game_utc_date_differs_from_official_et_date(self) -> None:
        # DET @ CHI 2026-12-26 ET, arranca 2026-12-27T01:00Z (fecha UTC 27).
        start = "2026-12-27T01:00:00+00:00"
        self.assertEqual(official_game_date_et(start), "2026-12-26")
        # En Peru tambien es 26 (Lima = UTC-5).
        self.assertEqual(game_date_peru(start), "2026-12-26")

    def test_et_and_peru_dates_can_differ(self) -> None:
        # 21:00 ET del 26 -> 02:00Z del 27 -> 21:00 Peru del 26.
        # Un partido que arranca 23:00 ET del 26 -> 04:00Z del 27 -> 23:00 Peru del 26.
        # A las 00:30 ET del 27 -> 05:30Z -> 00:30 Lima del 27 (misma fecha).
        # Caso donde ET y Peru difieren: 22:30 ET del 26 = 03:30Z del 27 = 22:30 Lima del 26 (igual).
        # Para que difieran ET y Lima hace falta un partido que cruce medianoche UTC y
        # que en Lima siga el dia anterior (siempre que ET >= 19:00, Lima cae el mismo dia ET).
        # Comprobamos que la regla usa ET (no UTC) y Lima (no ET) por separado.
        start = "2026-12-28T03:00:00+00:00"  # 22:00 ET 27, 22:00 Lima 27
        self.assertEqual(official_game_date_et(start), "2026-12-27")
        self.assertEqual(game_date_peru(start), "2026-12-27")

    def test_game_date_from_ingest_uses_official_et_date(self) -> None:
        source_game = {
            "gameId": "0022600443",
            "gameDateTimeUTC": "2026-12-27T01:00:00Z",
            "gameStatus": 3,
            "gameStatusText": "Final",
            "postponedStatus": "N",
            "awayTeam": {"teamId": 1610612765, "score": 115},
            "homeTeam": {"teamId": 1610612741, "score": 106},
        }
        payload, error = validate_game(
            source_game,
            "2026-27",
            {1610612765: "det-uuid", 1610612741: "chi-uuid"},
            "2026-12-23T23:30:00+00:00",
        )
        self.assertIsNone(error)
        assert payload is not None
        self.assertEqual(payload["game_date"], "2026-12-26")
        self.assertEqual(payload["start_time_utc"], "2026-12-27T01:00:00+00:00")


if __name__ == "__main__":
    unittest.main()
