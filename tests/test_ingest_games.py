from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

import requests


ROOT_DIR = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = ROOT_DIR / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

from ingest_games import (  # noqa: E402
    ScheduleSourceError,
    _clean_headers,
    _extract_schedule_games,
    _is_retriable_request_error,
    build_game_rows,
    fetch_cdn_schedule,
    normalize_game_status,
    parse_game_datetime,
    source_games,
    validate_game,
)
from ingestion_common import retry, retry_delay_seconds  # noqa: E402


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


def schedule_payload(season: str = "2026-27", games: list[dict] | None = None) -> dict:
    return {
        "leagueSchedule": {
            "seasonYear": season,
            "gameDates": [
                {"gameDate": "2026-12-23T00:00:00", "games": games or [source_game()]}
            ],
        }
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

    def test_extract_schedule_games_validates_season_and_games(self) -> None:
        games = _extract_schedule_games(schedule_payload(), "2026-27", "test")
        self.assertEqual(len(games), 1)
        self.assertEqual(games[0]["gameId"], "0022600001")

        with self.assertRaises(ScheduleSourceError):
            _extract_schedule_games(schedule_payload(season="2025-26"), "2026-27", "test")

        with self.assertRaises(ScheduleSourceError):
            _extract_schedule_games({"leagueSchedule": {}}, "2026-27", "test")

    def test_clean_headers_drops_host_and_origin_for_cdn(self) -> None:
        cleaned = _clean_headers({"Host": "stats.nba.com", "Origin": "https://nba.com", "Accept": "*/*"})
        self.assertNotIn("Host", cleaned)
        self.assertNotIn("Origin", cleaned)
        self.assertEqual(cleaned["Accept"], "*/*")

    def test_retry_uses_exponential_backoff(self) -> None:
        self.assertEqual(retry_delay_seconds(1), 2.0)
        self.assertEqual(retry_delay_seconds(2), 4.0)
        self.assertEqual(retry_delay_seconds(3), 8.0)
        self.assertEqual(retry_delay_seconds(4), 16.0)
        self.assertEqual(retry_delay_seconds(10), 30.0)

        attempts = []
        sleeps = []

        def action() -> str:
            attempts.append(1)
            if len(attempts) < 3:
                raise TimeoutError("read timed out")
            return "ok"

        with mock.patch("ingestion_common.time.sleep", side_effect=sleeps.append):
            result = retry(action, "test", max_attempts=5)

        self.assertEqual(result, "ok")
        self.assertEqual(sleeps, [2.0, 4.0])
        self.assertEqual(len(attempts), 3)

    def test_retry_stops_on_non_retriable_error(self) -> None:
        calls = []

        def action() -> str:
            calls.append(1)
            raise ScheduleSourceError("no reintentable")

        with mock.patch("ingestion_common.time.sleep") as sleep:
            with self.assertRaises(ScheduleSourceError):
                retry(
                    action,
                    "test",
                    max_attempts=5,
                    should_retry=_is_retriable_request_error,
                )
        self.assertEqual(len(calls), 1)
        sleep.assert_not_called()

    def test_retriable_request_errors(self) -> None:
        self.assertTrue(_is_retriable_request_error(requests.Timeout("timeout")))
        self.assertTrue(_is_retriable_request_error(requests.ConnectionError("conn")))
        response = requests.Response()
        response.status_code = 503
        self.assertTrue(_is_retriable_request_error(requests.HTTPError(response=response)))
        response.status_code = 403
        self.assertFalse(_is_retriable_request_error(requests.HTTPError(response=response)))
        self.assertFalse(_is_retriable_request_error(ScheduleSourceError("bad payload")))

    def test_source_games_uses_stats_when_available(self) -> None:
        result = mock.Mock(games=[source_game()], source="stats.nba.com")
        with mock.patch("ingest_games.fetch_stats_schedule", return_value=result) as stats:
            with mock.patch("ingest_games.fetch_cdn_schedule") as cdn:
                fetched = source_games("2026-27")
        stats.assert_called_once_with("2026-27")
        cdn.assert_not_called()
        self.assertEqual(fetched.source, "stats.nba.com")

    def test_source_games_falls_back_to_cdn_on_stats_failure(self) -> None:
        fallback = mock.Mock(games=[source_game()], source="cdn.nba.com")
        with mock.patch(
            "ingest_games.fetch_stats_schedule",
            side_effect=ScheduleSourceError("Read timed out"),
        ):
            with mock.patch("ingest_games.fetch_cdn_schedule", return_value=fallback) as cdn:
                fetched = source_games("2026-27")
        cdn.assert_called_once_with("2026-27")
        self.assertEqual(fetched.source, "cdn.nba.com")

    def test_source_games_raises_when_both_sources_fail(self) -> None:
        with mock.patch(
            "ingest_games.fetch_stats_schedule",
            side_effect=ScheduleSourceError("Read timed out"),
        ):
            with mock.patch(
                "ingest_games.fetch_cdn_schedule",
                side_effect=ScheduleSourceError("CDN caído"),
            ):
                with self.assertRaises(ScheduleSourceError):
                    source_games("2026-27")

    def test_cdn_schedule_uses_validated_payload(self) -> None:
        response = mock.Mock()
        response.content = b"{}"
        response.json.return_value = schedule_payload()
        response.raise_for_status.return_value = None

        with mock.patch("ingest_games.requests.Session") as session_cls:
            session = session_cls.return_value.__enter__.return_value
            session.get.return_value = response
            fetched = fetch_cdn_schedule("2026-27")

        self.assertEqual(fetched.source, "cdn.nba.com")
        self.assertEqual(len(fetched.games), 1)
        _, kwargs = session.get.call_args
        self.assertFalse(kwargs["allow_redirects"])
        self.assertNotIn("Host", kwargs["headers"])
        self.assertEqual(kwargs["timeout"], (15.0, 30.0))


if __name__ == "__main__":
    unittest.main()
