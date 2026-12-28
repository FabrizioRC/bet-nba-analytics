from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = ROOT_DIR / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import ingest_player_game_stats as pgs  # noqa: E402
import ingest_player_season_stats as pss  # noqa: E402


def espn_summary_payload() -> dict:
    """Resumen con la forma real de ESPN summary (boxscore + labels)."""
    labels = [
        "MIN", "FG", "3PT", "FT", "OREB", "DREB", "REB", "AST", "STL", "BLK",
        "TO", "PF", "+/-", "PTS",
    ]
    return {
        "boxscore": {
            "players": [
                {
                    "team": {"id": "18", "abbreviation": "NY"},
                    "statistics": [
                        {
                            "labels": labels,
                            "athletes": [
                                {
                                    "athlete": {"id": "1966", "displayName": "LeBron James"},
                                    "starter": True,
                                    "didNotPlay": False,
                                    "stats": [
                                        "34:15", "10-20", "2-4", "3-4", "2", "6",
                                        "8", "7", "1", "1", "3", "2", "+8", "25",
                                    ],
                                },
                                {
                                    "athlete": {"id": "9999", "displayName": "Bench Player"},
                                    "starter": False,
                                    "didNotPlay": True,
                                    "stats": ["0:00", "0-0", "0-0", "0-0", "0", "0",
                                              "0", "0", "0", "0", "0", "0", "0", "0"],
                                },
                            ],
                        }
                    ],
                }
            ]
        }
    }


class EspnBoxscoreTests(unittest.TestCase):
    def test_espn_boxscore_converts_to_internal_format(self) -> None:
        players_by_name = {"lebron james": [2544]}
        teams_by_external = {1610612738: "ny-uuid"}
        team_abbrev_to_external = {"NYK": 1610612738}
        with mock.patch("ingest_player_game_stats._espn_json", return_value=espn_summary_payload()):
            rows = pgs.espn_boxscore_player_stats(
                "401909097",
                {2544: "lbj-uuid"},
                players_by_name,
                teams_by_external,
                team_abbrev_to_external,
            )
        self.assertEqual(len(rows), 2)
        lebron = rows[0]
        self.assertEqual(lebron["personId"], 2544)
        self.assertEqual(lebron["teamId"], 1610612738)
        self.assertEqual(lebron["minutes"], "34:15")
        self.assertEqual(lebron["points"], 25)
        self.assertEqual(lebron["reboundsTotal"], 8)
        self.assertEqual(lebron["assists"], 7)
        self.assertEqual(lebron["steals"], 1)
        self.assertEqual(lebron["blocks"], 1)
        self.assertEqual(lebron["turnovers"], 3)
        self.assertEqual(lebron["reboundsOffensive"], 2)
        self.assertEqual(lebron["reboundsDefensive"], 6)
        self.assertEqual(lebron["foulsPersonal"], 2)
        self.assertTrue(lebron["starter"])
        self.assertEqual(lebron["comment"], "")
        bench = rows[1]
        self.assertIsNone(bench["personId"])
        self.assertTrue(bench["comment"])
        self.assertFalse(bench["starter"])
        # DNP normalizado como la fuente oficial: 0 en estadísticas, no null.
        self.assertEqual(bench["points"], 0)
        self.assertEqual(bench["reboundsTotal"], 0)
        self.assertEqual(bench["assists"], 0)
        self.assertIsNone(bench["minutes"])

    def test_espn_rows_pass_through_validation(self) -> None:
        players_by_name = {"lebron james": [2544], "bench player": [1]}
        with mock.patch("ingest_player_game_stats._espn_json", return_value=espn_summary_payload()):
            rows = pgs.espn_boxscore_player_stats(
                "401909097",
                {2544: "lbj-uuid", 1: "bench-uuid"},
                players_by_name,
                {1610612738: "ny-uuid"},
                {"NYK": 1610612738},
            )
        game = {
            "id": "game-uuid",
            "external_id": "0022600001",
            "season": "2026-27",
            "status": "finished",
        }
        out, errors, skipped = pgs.build_player_game_stats_rows(
            game,
            rows,
            {2544: "lbj-uuid", 1: "bench-uuid"},
            {1610612738: "ny-uuid"},
            "2026-12-25T00:00:00+00:00",
        )
        self.assertEqual(errors, [])
        self.assertEqual(skipped, [])
        self.assertEqual(len(out), 2)
        lebron = next(r for r in out if r["player_id"] == "lbj-uuid")
        self.assertEqual(lebron["minutes"], 34.25)
        self.assertTrue(lebron["started"])
        self.assertFalse(lebron["did_not_play"])
        bench = next(r for r in out if r["player_id"] == "bench-uuid")
        self.assertTrue(bench["did_not_play"])
        self.assertFalse(bench["started"])

    def test_unmatched_espn_athlete_is_skipped_not_invented(self) -> None:
        players_by_name = {"lebron james": [2544]}
        with mock.patch("ingest_player_game_stats._espn_json", return_value=espn_summary_payload()):
            rows = pgs.espn_boxscore_player_stats(
                "401909097",
                {},
                players_by_name,
                {1610612738: "ny-uuid"},
                {"NYK": 1610612738},
            )
        game = {"id": "g", "external_id": "0022600001", "season": "2026-27", "status": "finished"}
        out, errors, skipped = pgs.build_player_game_stats_rows(
            game, rows, {2544: "lbj-uuid"}, {1610612738: "ny-uuid"}, "x"
        )
        self.assertEqual(len(out), 1)
        self.assertEqual(errors, [])
        # El atleta sin emparejar (personId None) se omite, no se inventa.
        self.assertTrue(any("sin emparejar" in s for s in skipped))

    def test_espn_unknown_team_raises(self) -> None:
        with mock.patch("ingest_player_game_stats._espn_json", return_value=espn_summary_payload()):
            with self.assertRaises(RuntimeError):
                pgs.espn_boxscore_player_stats(
                    "1", {}, {}, {}, {"LAL": 1610612747}
                )

    def test_espn_duplicate_name_disambiguated_by_current_team(self) -> None:
        # Dos "Bench Player" en players; solo uno pertenece a NYK (bloque ESPN del fixture).
        with mock.patch("ingest_player_game_stats._espn_json", return_value=espn_summary_payload()):
            rows = pgs.espn_boxscore_player_stats(
                "401909097",
                {2544: "lbj-uuid", 1630314: "bp-nyk-uuid"},
                {"lebron james": [2544], "bench player": [1630314, 1585]},
                {1610612738: "ny-uuid", 1610612744: "gsw-uuid"},
                {"NYK": 1610612738, "GSW": 1610612744},
                {1630314: "ny-uuid", 1585: "other-team-uuid"},
            )
        bench = next(r for r in rows if r["displayName"] == "Bench Player")
        self.assertEqual(bench["personId"], 1630314)

    def test_espn_ambiguous_duplicate_name_is_not_guessed(self) -> None:
        # Si ninguno de los homónimos está en el equipo del bloque, no se elige.
        with mock.patch("ingest_player_game_stats._espn_json", return_value=espn_summary_payload()):
            rows = pgs.espn_boxscore_player_stats(
                "401909097",
                {2544: "lbj-uuid"},
                {"lebron james": [2544], "bench player": [1630314, 1585]},
                {1610612738: "ny-uuid"},
                {"NYK": 1610612738},
                {1630314: "gsw-uuid", 1585: "lal-uuid"},
            )
        bench = next(r for r in rows if r["displayName"] == "Bench Player")
        self.assertIsNone(bench["personId"])


class SeasonFallbackTests(unittest.TestCase):
    def test_aggregates_real_game_logs_into_season_stats(self) -> None:
        class FakeQuery:
            def __init__(self, data):
                self._data = data

            def select(self, *args, **kwargs):
                return self

            def eq(self, *args, **kwargs):
                return self

            def order(self, *args, **kwargs):
                return self

            def range(self, *args, **kwargs):
                return self

            def execute(self):
                return mock.Mock(data=self._data)

        games = [
            {"id": "g1", "external_id": "0022600001"},
            {"id": "g2", "external_id": "0022600002"},
            {"id": "g3", "external_id": "0012600001"},  # pretemporada -> se excluye
        ]
        stats = [
            {
                "player_id": "p1", "team_id": "t1", "game_id": "g1",
                "minutes": 30.0, "points": 20, "rebounds": 5, "assists": 4,
                "steals": 1, "blocks": 0, "turnovers": 2, "field_goals_made": 8,
                "field_goals_attempted": 16, "free_throws_made": 4,
                "free_throws_attempted": 4, "offensive_rebounds": 1,
                "defensive_rebounds": 4, "did_not_play": False,
            },
            {
                "player_id": "p1", "team_id": "t1", "game_id": "g2",
                "minutes": 34.0, "points": 30, "rebounds": 7, "assists": 6,
                "steals": 2, "blocks": 1, "turnovers": 1, "field_goals_made": 10,
                "field_goals_attempted": 20, "free_throws_made": 8,
                "free_throws_attempted": 8, "offensive_rebounds": 2,
                "defensive_rebounds": 5, "did_not_play": False,
            },
            {
                "player_id": "p1", "team_id": "t1", "game_id": "g3",
                "minutes": 40.0, "points": 99, "rebounds": 99, "assists": 99,
                "steals": 9, "blocks": 9, "turnovers": 9, "field_goals_made": 9,
                "field_goals_attempted": 9, "free_throws_made": 9,
                "free_throws_attempted": 9, "offensive_rebounds": 9,
                "defensive_rebounds": 9, "did_not_play": False,
            },
        ]
        calls = []

        class FakeClient:
            def table(self, name):
                calls.append(name)
                if name == "games":
                    return FakeQuery(games)
                return FakeQuery(stats)

        totals, per_game = pss.source_season_stats_from_game_logs(
            FakeClient(),
            "2026-27",
            {2544: "p1"},
            {1610612738: "t1"},
        )
        self.assertEqual(len(totals), 1)
        self.assertEqual(totals[0]["PLAYER_ID"], 2544)
        self.assertEqual(totals[0]["GP"], 2)
        self.assertEqual(totals[0]["PTS"], 50)
        self.assertEqual(per_game[0]["PTS"], 25.0)
        self.assertEqual(per_game[0]["MIN"], 32.0)
        self.assertEqual(totals[0]["FG_PCT"], 0.5)


if __name__ == "__main__":
    unittest.main()
