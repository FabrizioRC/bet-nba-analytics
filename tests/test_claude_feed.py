from __future__ import annotations

import sys
import unittest
from datetime import date
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = ROOT_DIR / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

from claude_feed import (  # noqa: E402
    build_availability,
    build_injuries_section,
    build_player_section,
    game_log_entry,
    hit_rates,
    latest_injury_by_player,
    summarize_last_games,
)
from generar_datos_nba import (  # noqa: E402
    game_day_window,
    normalize_odds,
    validate_data,
)


def stat_row(**overrides):
    row = {
        "minutes": 34.5,
        "points": 27,
        "rebounds": 8,
        "assists": 6,
        "steals": 1,
        "blocks": 1,
        "turnovers": 2,
        "did_not_play": False,
    }
    row.update(overrides)
    return row


class ClaudeFeedTests(unittest.TestCase):
    def test_game_day_window_uses_eastern_day(self) -> None:
        start, end = game_day_window(date(2026, 12, 25))
        # 00:00 ET del 25 = 05:00 UTC (EST = UTC-5)
        self.assertEqual(start, "2026-12-25T05:00:00+00:00")
        self.assertEqual(end, "2026-12-26T05:00:00+00:00")

    def test_normalize_odds_uses_spread_team(self) -> None:
        # ESPN: `spread` es la línea del local y LAL es el favorito en casa.
        odds = normalize_odds(
            {"spread": -4.5, "total": 224.5, "spread_team": "LAL", "details": "LAL -4.5"},
            "GSW",
            "LAL",
        )
        assert odds is not None
        self.assertEqual(odds["spread_team"], "LAL")
        self.assertEqual(odds["spread"], -4.5)
        self.assertEqual(odds["home_spread"], -4.5)
        self.assertEqual(odds["away_spread"], 4.5)
        self.assertEqual(odds["total"], 224.5)

    def test_normalize_odds_handles_away_favourite(self) -> None:
        # ESPN: local NYK recibe +5.5 cuando el visitante SAS es favorito (SA -5.5).
        odds = normalize_odds(
            {"spread": 5.5, "total": 210.0, "spread_team": "SAS", "details": "SAS -5.5"},
            "SAS",
            "NYK",
        )
        assert odds is not None
        self.assertEqual(odds["spread_team"], "SAS")
        self.assertEqual(odds["spread"], -5.5)
        self.assertEqual(odds["away_spread"], -5.5)
        self.assertEqual(odds["home_spread"], 5.5)

    def test_game_log_entry_computes_combos(self) -> None:
        entry = game_log_entry(
            game_id="0022600420",
            game_date="2026-12-24T00:00:00+00:00",
            opponent="LAL",
            is_home=True,
            result="W",
            row=stat_row(points=27, rebounds=8, assists=6),
        )
        self.assertEqual(entry["PRA"], 41)
        self.assertEqual(entry["PR"], 35)
        self.assertEqual(entry["PA"], 33)
        self.assertEqual(entry["RA"], 14)
        self.assertEqual(entry["date"], "2026-12-24")
        self.assertNotIn("did_not_play", entry)

    def test_dnp_game_flagged_and_skipped_from_window(self) -> None:
        played = game_log_entry(
            game_id="g1", game_date="2026-12-20", opponent="BOS", is_home=True, result="W", row=stat_row()
        )
        dnp = game_log_entry(
            game_id="g2",
            game_date="2026-12-22",
            opponent="MIA",
            is_home=False,
            result="L",
            row=stat_row(minutes=None, points=None, rebounds=None, assists=None, did_not_play=True),
        )
        summary, dnp_count = summarize_last_games([dnp, played], 5)
        self.assertEqual(dnp_count, 1)
        assert summary is not None
        self.assertEqual(summary["games"], 1)
        self.assertEqual(summary["points"], 27)
        self.assertEqual(summary["PRA"], 41)

    def test_hit_rates_count_games_over_line(self) -> None:
        games = [
            game_log_entry(
                game_id=f"g{i}", game_date=f"2026-12-{10 + i}", opponent="BOS", is_home=True, result="W",
                row=stat_row(points=value),
            )
            for i, value in enumerate([30, 25, 20, 10, 5, 30])
        ]
        rates = hit_rates(games, 20.5)
        assert rates is not None
        self.assertEqual(rates["PTS"]["last_5"], "2/5")

    def test_availability_describes_spanish_and_staleness(self) -> None:
        availability = build_availability(
            {"status": "Out", "snapshot_at": "2026-12-25T00:00:00+00:00", "source": "espn"},
            now_utc="2026-12-25T06:00:00+00:00",
        )
        self.assertEqual(availability["detail"], "baja (out)")
        self.assertFalse(availability["available"])
        self.assertFalse(availability["stale"])
        stale = build_availability(
            {"status": "Questionable", "snapshot_at": "2026-12-23T00:00:00+00:00", "source": "espn"},
            now_utc="2026-12-25T06:00:00+00:00",
        )
        self.assertTrue(stale["stale"])

    def test_latest_injury_by_player_keeps_previous_status(self) -> None:
        rows = [
            {"player_id": "p1", "status": "Questionable", "snapshot_at": "2026-12-24T20:00:00+00:00"},
            {"player_id": "p1", "status": "Out", "snapshot_at": "2026-12-25T18:00:00+00:00"},
        ]
        latest = latest_injury_by_player(rows)
        self.assertEqual(latest["p1"]["status"], "Out")
        self.assertEqual(latest["p1"]["previous_status"], "Questionable")

    def test_injuries_section_excludes_available(self) -> None:
        rows = [
            {"player_id": "p1", "status": "Available", "snapshot_at": "2026-12-25T18:00:00+00:00", "name": "A", "external_id": 1, "team_abbreviation": "LAL"},
            {"player_id": "p2", "status": "Out", "snapshot_at": "2026-12-25T18:00:00+00:00", "name": "B", "external_id": 2, "team_abbreviation": "BOS"},
        ]
        section = build_injuries_section(rows)
        self.assertEqual([item["name"] for item in section], ["B"])

    def test_player_section_has_all_windows_and_log(self) -> None:
        games = [
            game_log_entry(
                game_id=f"g{i}", game_date="2026-12-20", opponent="BOS", is_home=True, result="W",
                row=stat_row(points=20 + i),
            )
            for i in range(18)
        ]
        section = build_player_section(
            player={"external_id": 2544, "full_name": "LeBron James"},
            team={"external_id": 1610612747, "name": "Los Angeles Lakers", "abbreviation": "LAL"},
            opponent={"external_id": 1610612738, "name": "Boston Celtics", "abbreviation": "BOS"},
            is_home=True,
            game_id="0022600500",
            season_row={"games_played": 30, "points_per_game": 25.1, "rebounds_per_game": 7.5, "assists_per_game": 8.0},
            season_type="Regular Season",
            recent_games=games[:15],
            injury=None,
            now_utc="2026-12-25T06:00:00+00:00",
        )
        self.assertEqual(len(section["last_15_games"]), 15)
        self.assertEqual(section["last_15"]["games"], 15)
        self.assertEqual(section["last_5"]["games"], 5)
        self.assertEqual(section["season"]["PTS"] if "PTS" in section["season"] else section["season"]["points"], 25.1)
        self.assertEqual(section["availability"]["status"], "unknown")

    def test_validate_data_flags_incomplete_game(self) -> None:
        errors = validate_data(
            {
                "generated_at_utc": None,
                "games": [{"game_id": "", "away": {}, "home": {}}],
                "players": [{"name": "", "player_id": 0}],
            }
        )
        self.assertEqual(len(errors), 3)


if __name__ == "__main__":
    unittest.main()
