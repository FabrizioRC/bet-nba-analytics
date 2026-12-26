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
    NBA_TEAM_IDS,
    ScheduleSourceError,
    _apply_existing_game_ids,
    _clean_headers,
    _espn_event_to_source_game,
    _extract_espn_events,
    _extract_espn_season_days,
    _extract_schedule_games,
    _is_retriable_request_error,
    _with_fallback_external_id,
    build_game_rows,
    espn_event_status,
    espn_team_abbreviation,
    fetch_cdn_schedule,
    fetch_espn_schedule,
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


def espn_event(
    event_id: str = "401909097",
    date: str = "2026-12-25T17:00Z",
    home: tuple[str, str] = ("NY", "80"),
    away: tuple[str, str] = ("SA", "81"),
    status_name: str = "STATUS_FINAL",
    state: str = "post",
    completed: bool = True,
) -> dict:
    """Evento con la forma real del scoreboard de ESPN."""

    def competitor(side: str, team: tuple[str, str]) -> dict:
        abbreviation, score = team
        return {
            "id": "18" if side == "home" else "24",
            "type": "team",
            "homeAway": side,
            "score": score,
            "team": {"id": "18" if side == "home" else "24", "abbreviation": abbreviation},
        }

    return {
        "id": event_id,
        "date": date,
        "name": "San Antonio Spurs at New York Knicks",
        "shortName": f"{away[0]} @ {home[0]}",
        "season": {"year": 2027, "type": 2, "slug": "regular-season"},
        "competitions": [
            {
                "id": event_id,
                "date": date,
                "competitors": [
                    competitor("home", home),
                    competitor("away", away),
                ],
                "status": {
                    "clock": 0.0,
                    "period": 4,
                    "type": {
                        "id": "3",
                        "name": status_name,
                        "state": state,
                        "completed": completed,
                    },
                },
            }
        ],
    }


def espn_scoreboard_payload(
    business_date: str = "20261225",
    events: list[dict] | None = None,
    season_name: str = "2026-27",
    calendar: list[str] | None = None,
) -> dict:
    return {
        "leagues": [
            {
                "season": {"year": 2027, "displayName": season_name},
                "calendar": calendar
                if calendar is not None
                else [
                    "2026-10-03T07:00Z",
                    "2026-12-25T08:00Z",
                ],
            }
        ],
        "events": events if events is not None else [espn_event()],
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
                with mock.patch("ingest_games.fetch_espn_schedule") as espn:
                    fetched = source_games("2026-27")
        stats.assert_called_once_with("2026-27")
        cdn.assert_not_called()
        espn.assert_not_called()
        self.assertEqual(fetched.source, "stats.nba.com")

    def test_source_games_falls_back_to_cdn_on_stats_failure(self) -> None:
        fallback = mock.Mock(games=[source_game()], source="cdn.nba.com")
        with mock.patch(
            "ingest_games.fetch_stats_schedule",
            side_effect=ScheduleSourceError("Read timed out"),
        ):
            with mock.patch("ingest_games.fetch_cdn_schedule", return_value=fallback) as cdn:
                with mock.patch("ingest_games.fetch_espn_schedule") as espn:
                    fetched = source_games("2026-27")
        cdn.assert_called_once_with("2026-27")
        espn.assert_not_called()
        self.assertEqual(fetched.source, "cdn.nba.com")

    def test_source_games_falls_back_to_espn_when_stats_and_cdn_fail(self) -> None:
        fallback = mock.Mock(games=[source_game()], source="espn")
        existing = [
            {
                "id": "uuid",
                "external_id": "0022600001",
                "start_time_utc": "2026-12-23T23:00:00+00:00",
                "away_team_external_id": 1610612737,
                "home_team_external_id": 1610612738,
            }
        ]
        with mock.patch(
            "ingest_games.fetch_stats_schedule",
            side_effect=ScheduleSourceError("Read timed out"),
        ):
            with mock.patch(
                "ingest_games.fetch_cdn_schedule",
                side_effect=ScheduleSourceError("403 Forbidden"),
            ):
                with mock.patch(
                    "ingest_games.fetch_espn_schedule",
                    return_value=fallback,
                ) as espn:
                    fetched = source_games("2026-27", existing)
        espn.assert_called_once_with("2026-27", existing, days=None)
        self.assertEqual(fetched.source, "espn")

    def test_source_games_raises_when_all_sources_fail(self) -> None:
        with mock.patch(
            "ingest_games.fetch_stats_schedule",
            side_effect=ScheduleSourceError("Read timed out"),
        ):
            with mock.patch(
                "ingest_games.fetch_cdn_schedule",
                side_effect=ScheduleSourceError("CDN caído"),
            ):
                with mock.patch(
                    "ingest_games.fetch_espn_schedule",
                    side_effect=ScheduleSourceError("ESPN caído"),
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


class EspnSourceTests(unittest.TestCase):
    def test_espn_team_abbreviation_maps_espn_codes(self) -> None:
        self.assertEqual(espn_team_abbreviation("GS"), "GSW")
        self.assertEqual(espn_team_abbreviation("NY"), "NYK")
        self.assertEqual(espn_team_abbreviation("SA"), "SAS")
        self.assertEqual(espn_team_abbreviation("NO"), "NOP")
        self.assertEqual(espn_team_abbreviation("UTAH"), "UTA")
        self.assertEqual(espn_team_abbreviation("PHX"), "PHX")
        self.assertEqual(espn_team_abbreviation("atl"), "ATL")

    def test_nba_team_ids_cover_all_thirty_franchises(self) -> None:
        self.assertEqual(len(NBA_TEAM_IDS), 30)
        self.assertEqual(len(set(NBA_TEAM_IDS.values())), 30)
        self.assertEqual(NBA_TEAM_IDS["ATL"], 1610612737)
        self.assertEqual(NBA_TEAM_IDS["WAS"], 1610612764)

    def test_espn_event_status_maps_states(self) -> None:
        self.assertEqual(
            espn_event_status(espn_event(status_name="STATUS_SCHEDULED", state="pre", completed=False)),
            "scheduled",
        )
        self.assertEqual(
            espn_event_status(espn_event(status_name="STATUS_IN_PROGRESS", state="in", completed=False)),
            "in_progress",
        )
        self.assertEqual(
            espn_event_status(espn_event(status_name="STATUS_FINAL", state="post", completed=True)),
            "finished",
        )
        self.assertEqual(
            espn_event_status(espn_event(status_name="STATUS_POSTPONED", state="post", completed=False)),
            "postponed",
        )
        self.assertEqual(
            espn_event_status(espn_event(status_name="STATUS_CANCELED", state="post", completed=False)),
            "cancelled",
        )

    def test_espn_postponed_event_is_validated_as_postponed(self) -> None:
        event = espn_event(
            status_name="STATUS_POSTPONED",
            state="post",
            completed=False,
        )
        converted = _espn_event_to_source_game(event)
        row, error = validate_game(
            converted,
            "2026-27",
            {
                NBA_TEAM_IDS["SAS"]: "away-uuid",
                NBA_TEAM_IDS["NYK"]: "home-uuid",
            },
            "2026-12-25T20:00:00+00:00",
        )
        self.assertIsNone(error)
        assert row is not None
        self.assertEqual(row["status"], "postponed")
        self.assertIsNone(row["away_score"])
        self.assertIsNone(row["home_score"])

    def test_espn_in_progress_event_keeps_partial_score(self) -> None:
        event = espn_event(
            date="2026-12-25T19:30Z",
            status_name="STATUS_IN_PROGRESS",
            state="in",
            completed=False,
            home=("BOS", "27"),
            away=("MIA", "18"),
        )
        converted = _espn_event_to_source_game(event)
        row, error = validate_game(
            converted,
            "2026-27",
            {
                NBA_TEAM_IDS["MIA"]: "away-uuid",
                NBA_TEAM_IDS["BOS"]: "home-uuid",
            },
            "2026-12-25T20:00:00+00:00",
        )
        self.assertIsNone(error)
        assert row is not None
        self.assertEqual(row["status"], "in_progress")
        self.assertEqual((row["away_score"], row["home_score"]), (18, 27))

    def test_espn_in_progress_without_score_is_treated_as_scheduled(self) -> None:
        event = espn_event(
            date="2026-12-25T19:30Z",
            status_name="STATUS_IN_PROGRESS",
            state="in",
            completed=False,
            home=("BOS", "0"),
            away=("MIA", "0"),
        )
        # ESPN a veces omite el marcador al arrancar el partido.
        del event["competitions"][0]["competitors"][0]["score"]
        del event["competitions"][0]["competitors"][1]["score"]
        converted = _espn_event_to_source_game(event)
        self.assertEqual(converted["gameStatus"], 1)
        self.assertEqual(converted["gameStatusText"], "scheduled")

    def test_espn_event_status_rejects_unknown_state(self) -> None:
        with self.assertRaises(ValueError):
            espn_event_status(espn_event(status_name="STATUS_WEIRD", state="weird", completed=False))

    def test_espn_event_converts_to_validated_nba_game(self) -> None:
        converted = _espn_event_to_source_game(espn_event())
        self.assertEqual(converted["gameId"], "401909097")
        self.assertEqual(converted["gameStatus"], 3)
        self.assertEqual(converted["awayTeam"]["teamId"], NBA_TEAM_IDS["SAS"])
        self.assertEqual(converted["homeTeam"]["teamId"], NBA_TEAM_IDS["NYK"])

        row, error = validate_game(
            converted,
            "2026-27",
            {
                NBA_TEAM_IDS["SAS"]: "away-uuid",
                NBA_TEAM_IDS["NYK"]: "home-uuid",
            },
            "2026-12-25T20:00:00+00:00",
        )
        self.assertIsNone(error)
        assert row is not None
        self.assertEqual(row["status"], "finished")
        self.assertEqual((row["away_score"], row["home_score"]), (81, 80))
        self.assertEqual(row["start_time_utc"], "2026-12-25T17:00:00+00:00")

    def test_espn_scheduled_game_has_no_scores(self) -> None:
        event = espn_event(
            status_name="STATUS_SCHEDULED",
            state="pre",
            completed=False,
            home=("NY", "0"),
            away=("SA", "0"),
        )
        converted = _espn_event_to_source_game(event)
        row, error = validate_game(
            converted,
            "2026-27",
            {
                NBA_TEAM_IDS["SAS"]: "away-uuid",
                NBA_TEAM_IDS["NYK"]: "home-uuid",
            },
            "2026-12-25T20:00:00+00:00",
        )
        self.assertIsNone(error)
        assert row is not None
        self.assertEqual(row["status"], "scheduled")
        self.assertIsNone(row["away_score"])
        self.assertIsNone(row["home_score"])

    def test_espn_non_nba_opponent_is_skipped_not_error(self) -> None:
        # London Lions (NBA Global Games): abreviatura LON -> teamId 0.
        event = espn_event(
            event_id="401914130",
            home=("POR", "110"),
            away=("LON", "90"),
        )
        converted = _espn_event_to_source_game(event)
        rows, errors, _, skipped = build_game_rows(
            [converted],
            "2026-27",
            {NBA_TEAM_IDS["POR"]: "por-uuid"},
            "2026-12-25T20:00:00+00:00",
        )
        self.assertEqual(rows, [])
        self.assertEqual(errors, [])
        self.assertEqual(len(skipped), 1)
        self.assertIn("NON_NBA_TEAM", skipped[0])

    def test_fallback_external_id_is_prefixed_and_stable(self) -> None:
        converted = _espn_event_to_source_game(espn_event())
        first = _with_fallback_external_id(converted)
        second = _with_fallback_external_id(converted)
        self.assertEqual(first["gameId"], "ESPN-401909097")
        self.assertEqual(second["gameId"], "ESPN-401909097")
        # No ids numéricos de NBA -> no colisiona con los existentes.
        self.assertFalse(first["gameId"].isdigit())

    def test_existing_game_id_is_reused_on_exact_time(self) -> None:
        existing = [
            {
                "id": "uuid-existing",
                "external_id": "0022600010",
                "start_time_utc": "2026-12-25T17:00:00+00:00",
                "away_team_external_id": NBA_TEAM_IDS["SAS"],
                "home_team_external_id": NBA_TEAM_IDS["NYK"],
            }
        ]
        source = [_espn_event_to_source_game(espn_event())]
        adapted = _apply_existing_game_ids(source, existing)
        self.assertEqual(len(adapted), 1)
        self.assertEqual(adapted[0]["gameId"], "0022600010")

    def test_existing_game_id_is_reused_with_delayed_tipoff(self) -> None:
        existing = [
            {
                "id": "uuid-existing",
                "external_id": "0022600380",
                "start_time_utc": "2026-12-17T02:30:00+00:00",
                "away_team_external_id": NBA_TEAM_IDS["LAL"],
                "home_team_external_id": NBA_TEAM_IDS["MIN"],
            }
        ]
        # ESPN publicó el salto inicial 17 minutos más tarde que stats.nba.com.
        event = espn_event(
            event_id="401910129",
            date="2026-12-17T02:47Z",
            home=("MIN", "118"),
            away=("LAL", "121"),
        )
        source = [_espn_event_to_source_game(event)]
        adapted = _apply_existing_game_ids(source, existing)
        self.assertEqual(adapted[0]["gameId"], "0022600380")

    def test_new_game_keeps_espn_id_without_duplicating(self) -> None:
        existing = [
            {
                "id": "uuid-existing",
                "external_id": "0022600011",
                "start_time_utc": "2026-12-25T19:30:00+00:00",
                "away_team_external_id": NBA_TEAM_IDS["MIA"],
                "home_team_external_id": NBA_TEAM_IDS["BOS"],
            }
        ]
        source = [_espn_event_to_source_game(espn_event())]
        adapted = _apply_existing_game_ids(source, existing)
        self.assertEqual(adapted[0]["gameId"], "ESPN-401909097")
        # El partido existente no se reutiliza para un choque distinto.
        self.assertNotEqual(adapted[0]["gameId"], "0022600011")

    def test_existing_ids_are_not_reused_twice(self) -> None:
        existing = [
            {
                "id": "uuid-existing",
                "external_id": "0022600010",
                "start_time_utc": "2026-12-25T17:00:00+00:00",
                "away_team_external_id": NBA_TEAM_IDS["SAS"],
                "home_team_external_id": NBA_TEAM_IDS["NYK"],
            }
        ]
        source = [
            _espn_event_to_source_game(espn_event(event_id="1")),
            _espn_event_to_source_game(espn_event(event_id="2")),
        ]
        adapted = _apply_existing_game_ids(source, existing)
        ids = [game["gameId"] for game in adapted]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(ids[0], "0022600010")
        self.assertEqual(ids[1], "ESPN-2")

    def test_extract_espn_events_raises_without_events(self) -> None:
        with self.assertRaises(ScheduleSourceError):
            _extract_espn_events({}, "test")
        events = _extract_espn_events({"events": [espn_event(), "basura"]}, "test")
        self.assertEqual(len(events), 1)

    def test_extract_espn_season_days_uses_eastern_days(self) -> None:
        days = _extract_espn_season_days(
            espn_scoreboard_payload(
                calendar=["2026-10-03T07:00Z", "2026-12-25T08:00Z"],
            )
        )
        self.assertEqual(days, ["20261003", "20261225"])
        with self.assertRaises(ScheduleSourceError):
            _extract_espn_season_days({"leagues": [{}]})

    def test_fetch_espn_schedule_uses_payload_and_validates(self) -> None:
        payload = espn_scoreboard_payload(
            events=[espn_event()],
            calendar=["2026-12-25T08:00Z"],
        )
        with mock.patch(
            "ingest_games._fetch_espn_payload",
            return_value=payload,
        ) as fetch_payload:
            fetched = fetch_espn_schedule("2026-27")
        fetch_payload.assert_any_call("20261115")
        self.assertEqual(fetched.source, "espn")
        self.assertEqual(len(fetched.games), 1)
        self.assertEqual(fetched.games[0]["gameId"], "ESPN-401909097")

    def test_fetch_espn_schedule_uses_existing_ids(self) -> None:
        payload = espn_scoreboard_payload(
            events=[espn_event()],
            calendar=["2026-12-25T08:00Z"],
        )
        existing = [
            {
                "id": "uuid-existing",
                "external_id": "0022600010",
                "start_time_utc": "2026-12-25T17:00:00+00:00",
                "away_team_external_id": NBA_TEAM_IDS["SAS"],
                "home_team_external_id": NBA_TEAM_IDS["NYK"],
            }
        ]
        with mock.patch(
            "ingest_games._fetch_espn_payload",
            return_value=payload,
        ):
            fetched = fetch_espn_schedule("2026-27", existing)
        self.assertEqual(fetched.games[0]["gameId"], "0022600010")

    def test_fetch_espn_schedule_rejects_other_season(self) -> None:
        payload = espn_scoreboard_payload(season_name="2025-26")
        with mock.patch(
            "ingest_games._fetch_espn_payload",
            return_value=payload,
        ):
            with self.assertRaises(ScheduleSourceError):
                fetch_espn_schedule("2026-27")

    def test_fetch_espn_schedule_fails_when_a_day_cannot_be_downloaded(self) -> None:
        probe = espn_scoreboard_payload(
            events=[espn_event()],
            calendar=["2026-10-03T07:00Z", "2026-12-25T08:00Z"],
        )

        def fake_fetch(day: str) -> dict:
            if day == "20261225":
                raise ScheduleSourceError("HTTP 503")
            return probe

        with mock.patch("ingest_games._fetch_espn_payload", side_effect=fake_fetch):
            with self.assertRaises(ScheduleSourceError) as context:
                fetch_espn_schedule("2026-27")
        self.assertIn("20261225", str(context.exception))

    def test_fetch_espn_schedule_raises_without_events(self) -> None:
        payload = espn_scoreboard_payload(
            events=[],
            calendar=["2026-12-25T08:00Z"],
        )
        with mock.patch(
            "ingest_games._fetch_espn_payload",
            return_value=payload,
        ):
            with self.assertRaises(ScheduleSourceError):
                fetch_espn_schedule("2026-27")


if __name__ == "__main__":
    unittest.main()
