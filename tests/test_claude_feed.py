from __future__ import annotations

import sys
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = ROOT_DIR / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

from claude_feed import (  # noqa: E402
    build_availability,
    build_injuries_section,
    build_player_section,
    combine_availability,
    game_log_entry,
    hit_rates,
    latest_injury_by_player,
    summarize_last_games,
)
from generar_datos_nba import (  # noqa: E402
    game_day_window,
    official_injuries_by_player,
    official_injuries_for_player,
    resolve_date,
    resolve_jornada,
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
    def test_resolve_date_uses_peru_timezone(self) -> None:
        with mock.patch("generar_datos_nba.datetime") as mocked_datetime:
            mocked_datetime.now.return_value = datetime(
                2027, 1, 1, 22, 30, tzinfo=timezone(timedelta(hours=-5))
            )
            resolved = resolve_date(None)
        self.assertEqual(resolved, date(2027, 1, 1))

    def test_game_day_window_uses_eastern_day(self) -> None:
        start, end = game_day_window(date(2026, 12, 25))
        # 00:00 ET del 25 = 05:00 UTC (EST = UTC-5)
        self.assertEqual(start, "2026-12-25T05:00:00+00:00")
        self.assertEqual(end, "2026-12-26T05:00:00+00:00")

    def test_resolve_jornada_diurna_analiza_solo_partidos_no_iniciados(self) -> None:
        class FakeClient:
            def select(self, table, columns, params):
                if params.get("game_date"):
                    day = params["game_date"].removeprefix("eq.")
                    if day == "2027-01-01":
                        return [
                            {"external_id": "0022600486", "status": "finished", "start_time_utc": "2027-01-01T22:00:00+00:00"},
                            {"external_id": "0022600487", "status": "scheduled", "start_time_utc": "2027-01-01T23:00:00+00:00"},
                        ]
                start = params.get("start_time_utc", "")
                if "2027-01-01T" in start:
                    return [
                        {"external_id": "0022600486", "status": "finished", "start_time_utc": "2027-01-01T22:00:00+00:00"},
                        {"external_id": "0022600487", "status": "scheduled", "start_time_utc": "2027-01-01T23:00:00+00:00"},
                    ]
                if "2027-01-02T" in start:
                    return [
                        {"external_id": "0022600492", "status": "scheduled", "start_time_utc": "2027-01-03T00:00:00+00:00"},
                    ]
                return []

        jornada, games, status, warnings = resolve_jornada(
            FakeClient(),
            date(2027, 1, 1),
            now_utc=datetime(2027, 1, 1, 21, 0, tzinfo=timezone.utc),
        )
        self.assertEqual(jornada, date(2027, 1, 1))
        self.assertEqual(status, "hoy")
        self.assertEqual([game["external_id"] for game in games], ["0022600487"])
        self.assertTrue(any("excluyen" in warning for warning in warnings))

    def test_resolve_jornada_nocturna_busca_siguiente_jornada_pendiente(self) -> None:
        class FakeClient:
            def select(self, table, columns, params):
                if "2027-01-01T" in params.get("start_time_utc", ""):
                    return [
                        {"external_id": "0022600486", "status": "finished", "start_time_utc": "2027-01-01T22:00:00+00:00"},
                        {"external_id": "0022600487", "status": "in_progress", "start_time_utc": "2027-01-01T23:00:00+00:00"},
                    ]
                if "2027-01-02T" in params.get("start_time_utc", ""):
                    return [
                        {"external_id": "0022600492", "status": "scheduled", "start_time_utc": "2027-01-03T00:00:00+00:00"},
                        {"external_id": "0022600493", "status": "finished", "start_time_utc": "2027-01-02T23:00:00+00:00"},
                    ]
                return []

        jornada, games, status, warnings = resolve_jornada(
            FakeClient(),
            date(2027, 1, 1),
            now_utc=datetime(2027, 1, 2, 3, 36, tzinfo=timezone.utc),
        )
        self.assertEqual(jornada, date(2027, 1, 2))
        self.assertEqual(status, "siguiente")
        self.assertEqual([game["external_id"] for game in games], ["0022600492"])
        self.assertTrue(any("ya comenzaron" in warning for warning in warnings))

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

    def test_combine_availability_adds_combined_fields_and_keeps_legacy(self) -> None:
        official_row = {
            "player_id": "p1",
            "source": "nba_official",
            "snapshot_at": "2027-01-01T22:00:00+00:00",
            "status": "Available",
            "reason": "Injury/Illness - Thumb",
            "source_url": "https://ak-static.cms.nba.com/referee/injury/Injury-Report_2027-01-01_05_00PM.pdf",
            "raw_payload": {
                "report": {
                    "report_time_et": "17:00",
                    "report_published_at": "2027-01-01T22:00:00+00:00",
                    "source_url": "https://example.test/report.pdf",
                },
                "row": {
                    "player_name": "Sarr, Alex",
                    "team": "Boston Celtics",
                    "status": "Available",
                    "reason": "Injury/Illness - Thumb",
                    "game_date": "2027-01-01",
                    "game_time_et": "09:30",
                    "matchup": "BOS@UTA",
                    "away_abbr": "BOS",
                    "home_abbr": "UTA",
                },
            },
        }
        combined = combine_availability(
            {"status": "Unknown", "snapshot_at": "2027-01-01T21:00:00+00:00", "source": "espn"},
            [official_row],
            player={"team": {"abbreviation": "BOS", "name": "Boston Celtics"}, "opponent": {"abbreviation": "UTA"}},
            game={
                "game_id": "g1",
                "away": {"abbreviation": "BOS"},
                "home": {"abbreviation": "UTA"},
                "start_time_utc": "2027-01-02T02:30:00+00:00",
            },
            game_day="2027-01-01",
            now_utc="2027-01-02T12:00:00+00:00",
        )
        self.assertEqual(combined["availability_status"], "Available")
        self.assertTrue(combined["available_confirmed"])
        self.assertTrue(combined["pick_eligible"])
        self.assertEqual(combined["confidence"], "alta")
        self.assertFalse(combined["conflict"])
        self.assertTrue(any(s["source"] == "nba_official" for s in combined["sources"]))
        # Campos legacy siguen presentes.
        for key in ("status", "available", "detail", "source", "updated_at", "assessment"):
            self.assertIn(key, combined)

    def test_combine_availability_conflict_is_unknown_not_available(self) -> None:
        official_row = {
            "player_id": "p1",
            "source": "nba_official",
            "snapshot_at": "2027-01-01T22:00:00+00:00",
            "status": "Available",
            "raw_payload": {
                "report": {"report_published_at": "2027-01-01T22:00:00+00:00", "source_url": "u"},
                "row": {
                    "player_name": "Sarr, Alex",
                    "team": "Boston Celtics",
                    "status": "Available",
                    "game_date": "2027-01-01",
                    "game_time_et": "09:30",
                    "matchup": "BOS@UTA",
                },
            },
        }
        combined = combine_availability(
            {
                "status": "Out",
                "designation": "Out",
                "snapshot_at": "2027-01-01T21:00:00+00:00",
                "source": "espn",
                "reason": "Smith (knee) has been ruled out for Wednesday's game against the Utah Jazz.",
                "note_published_at": "2027-01-01T20:00:00+00:00",
            },
            [official_row],
            player={"team": {"abbreviation": "BOS", "name": "Boston Celtics"}},
            game={
                "game_id": "g1",
                "away": {"abbreviation": "BOS"},
                "home": {"abbreviation": "UTA"},
                "start_time_utc": "2027-01-02T02:30:00+00:00",
            },
            game_day="2027-01-01",
            now_utc="2027-01-02T12:00:00+00:00",
        )
        self.assertTrue(combined["conflict"])
        self.assertEqual(combined["availability_status"], "Unknown")
        self.assertFalse(combined["available_confirmed"])
        self.assertFalse(combined["pick_eligible"])
        self.assertIn("nba_official=Available", combined["conflict_reason"])

    def test_official_injuries_for_player_filters_by_matchup_and_day(self) -> None:
        official_row = {
            "player_id": "p1",
            "source": "nba_official",
            "snapshot_at": "2027-01-01T22:00:00+00:00",
            "status": "Available",
            "raw_payload": {
                "row": {
                    "player_name": "Sarr, Alex",
                    "team": "Boston Celtics",
                    "status": "Available",
                    "game_date": "2027-01-01",
                    "matchup": "BOS@UTA",
                },
            },
        }
        grouped = official_injuries_by_player([official_row, {"player_id": "p2", "source": "espn"}])
        self.assertEqual(list(grouped.keys()), ["p1"])
        matched = official_injuries_for_player(grouped, "p1", game_day="2027-01-01", matchup="BOS@UTA", team_name="Boston Celtics")
        self.assertEqual(len(matched), 1)
        self.assertEqual(official_injuries_for_player(grouped, "p1", game_day="2027-01-01", matchup="LAL@GSW"), [])
        self.assertEqual(official_injuries_for_player(grouped, "p1", game_day="2027-01-02"), [])


if __name__ == "__main__":
    unittest.main()
