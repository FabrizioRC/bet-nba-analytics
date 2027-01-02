from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT_DIR / "scripts"))

import injury_sources as src  # noqa: E402

GAME_DAY = "2027-01-01"
NOW = "2027-01-02T12:00:00+00:00"


def game(**overrides):
    payload = {
        "game_id": "g1",
        "status": "scheduled",
        "start_time_utc": "2027-01-02T02:30:00+00:00",  # BOS@UTA 9:30 PM ET
        "away": {"abbreviation": "BOS", "name": "Boston Celtics"},
        "home": {"abbreviation": "UTA", "name": "Utah Jazz"},
    }
    payload.update(overrides)
    return payload


def player(**overrides):
    payload = {
        "player_id": 1,
        "name": "Alex Sarr",
        "game_id": "g1",
        "team": {"abbreviation": "BOS", "name": "Boston Celtics"},
        "availability": {"status": "Unknown"},
    }
    payload.update(overrides)
    return payload


def official_row(**overrides):
    payload = {
        "player_name": "Sarr, Alex",
        "team": "Boston Celtics",
        "status": "Available",
        "reason": "Injury/Illness - Right Thumb Sprain",
        "game_date": "2027-01-01",
        "game_time_et": "09:30",
        "matchup": "BOS@UTA",
        "away_abbr": "BOS",
        "home_abbr": "UTA",
        "report_published_at": "2027-01-01T22:00:00+00:00",  # 5:00 PM ET, pre-juego
        "source_url": "https://ak-static.cms.nba.com/referee/injury/Injury-Report_2027-01-01_05_00PM.pdf",
    }
    payload.update(overrides)
    return payload


def espn_unknown(**overrides):
    payload = {"status": "Unknown", "reported": False, "freshness": None, "reliability": None}
    payload.update(overrides)
    return payload


class ValidationTests(unittest.TestCase):
    def test_valid_official_row_passes(self) -> None:
        result = src.validate_official_row(
            official_row(),
            player=player(),
            game=game(),
            game_day=GAME_DAY,
            now_utc=NOW,
        )
        self.assertTrue(result["valid"], result["reasons"])
        self.assertEqual(result["matchup"], "BOS@UTA")
        self.assertEqual(result["note_published_at"], "2027-01-01T22:00:00+00:00")

    def test_wrong_game_date_fails(self) -> None:
        result = src.validate_official_row(
            official_row(game_date="2027-01-02"),
            player=player(),
            game=game(),
            game_day=GAME_DAY,
            now_utc=NOW,
        )
        self.assertFalse(result["valid"])
        self.assertTrue(any(reason.startswith("fecha_distinta") for reason in result["reasons"]))

    def test_wrong_matchup_fails(self) -> None:
        result = src.validate_official_row(
            official_row(matchup="LAL@GSW"),
            player=player(),
            game=game(),
            game_day=GAME_DAY,
            now_utc=NOW,
        )
        self.assertFalse(result["valid"])
        self.assertTrue(any(reason.startswith("partido_distinto") for reason in result["reasons"]))

    def test_wrong_team_fails(self) -> None:
        result = src.validate_official_row(
            official_row(team="Los Angeles Lakers"),
            player=player(),
            game=game(),
            game_day=GAME_DAY,
            now_utc=NOW,
        )
        self.assertFalse(result["valid"])
        self.assertTrue(any(reason.startswith("equipo_distinto") for reason in result["reasons"]))

    def test_wrong_start_time_fails(self) -> None:
        result = src.validate_official_row(
            official_row(game_time_et="05:00"),  # 5 PM en vez de 9:30 PM
            player=player(),
            game=game(),
            game_day=GAME_DAY,
            now_utc=NOW,
        )
        self.assertFalse(result["valid"])
        self.assertTrue(any(reason.startswith("hora_partido_distinta") for reason in result["reasons"]))

    def test_report_published_after_game_start_fails(self) -> None:
        result = src.validate_official_row(
            official_row(report_published_at="2027-01-02T03:00:00+00:00"),  # después de 02:30 UTC
            player=player(),
            game=game(),
            game_day=GAME_DAY,
            now_utc=NOW,
        )
        self.assertFalse(result["valid"])
        self.assertTrue(any(reason.startswith("reporte_posterior_al_inicio") for reason in result["reasons"]))

    def test_report_published_in_future_fails(self) -> None:
        result = src.validate_official_row(
            official_row(report_published_at="2027-01-03T12:00:00+00:00"),
            player=player(),
            game=game(),
            game_day=GAME_DAY,
            now_utc=NOW,
        )
        self.assertFalse(result["valid"])
        self.assertTrue(any(reason.startswith("reporte_con_fecha_futura") for reason in result["reasons"]))


class FreshnessTests(unittest.TestCase):
    def test_same_day_pregame_report_is_fresh_confirmed(self) -> None:
        result = src.assess_official_freshness(
            status="Available",
            reason="Injury/Illness - Right Thumb Sprain",
            report_published_at="2027-01-01T22:00:00+00:00",
            now_utc=NOW,
            game_day=GAME_DAY,
            game_start_utc="2027-01-02T02:30:00+00:00",
        )
        self.assertEqual(result["freshness"], "vigente")
        self.assertEqual(result["reliability"], "confirmado")

    def test_report_from_another_day_is_stale(self) -> None:
        result = src.assess_official_freshness(
            status="Available",
            reason="Injury/Illness - Right Thumb Sprain",
            report_published_at="2026-12-30T22:00:00+00:00",
            now_utc=NOW,
            game_day=GAME_DAY,
            game_start_utc="2027-01-02T02:30:00+00:00",
        )
        self.assertEqual(result["freshness"], "desactualizada")
        self.assertEqual(result["reliability"], "desactualizado")

    def test_report_after_game_start_is_stale(self) -> None:
        result = src.assess_official_freshness(
            status="Available",
            reason="Injury/Illness - Right Thumb Sprain",
            report_published_at="2027-01-02T03:00:00+00:00",
            now_utc=NOW,
            game_day=GAME_DAY,
            game_start_utc="2027-01-02T02:30:00+00:00",
        )
        self.assertEqual(result["freshness"], "desactualizada")


class CombinedAvailabilityTests(unittest.TestCase):
    def _combine(self, **kwargs):
        defaults = dict(
            espn=espn_unknown(),
            official=official_row(),
            player=player(),
            game=game(),
            game_day=GAME_DAY,
            now_utc=NOW,
        )
        defaults.update(kwargs)
        return src.build_combined_availability(**defaults)

    def test_unknown_lists_not_available(self) -> None:
        result = self._combine(official=None)
        self.assertEqual(result["status"], "Unknown")
        self.assertFalse(result["available_confirmed"])
        self.assertFalse(result["pick_eligible"])
        self.assertEqual(result["confidence"], "sin_confirmacion")
        self.assertEqual(result["presence"], "unknown")

    def test_official_available_confirms_high_confidence(self) -> None:
        result = self._combine()
        self.assertEqual(result["status"], "Available")
        self.assertTrue(result["available_confirmed"])
        self.assertTrue(result["pick_eligible"])
        self.assertFalse(result["conflict"])
        self.assertEqual(result["confidence"], "alta")
        official = next(item for item in result["sources"] if item["source"] == "nba_official")
        self.assertEqual(official["source_url"], official_row()["source_url"])
        self.assertEqual(official["snapshot_at"], "2027-01-01T22:00:00+00:00")
        self.assertEqual(official["freshness"], "vigente")
        self.assertTrue(official["valid_for_game"])

    def test_official_out_unknown_espn_is_out(self) -> None:
        result = self._combine(official=official_row(status="Out", reason="Injury/Illness - Ankle"))
        self.assertEqual(result["status"], "Out")
        self.assertFalse(result["available_confirmed"])
        self.assertFalse(result["pick_eligible"])

    def test_conflict_official_available_vs_espn_out_is_uncertain(self) -> None:
        result = self._combine(
            espn=espn_unknown(status="Out", reported=True, freshness="vigente", reliability="confirmado"),
            official=official_row(status="Available"),
        )
        self.assertTrue(result["conflict"])
        self.assertEqual(result["status"], "Unknown")
        self.assertFalse(result["available_confirmed"])
        self.assertFalse(result["pick_eligible"])
        self.assertEqual(result["confidence"], "baja")
        self.assertIn("nba_official=Available", result["conflict_reason"])
        self.assertIn("espn=Out", result["conflict_reason"])

    def test_conflict_questionable_vs_available_keeps_uncertain(self) -> None:
        result = self._combine(
            espn=espn_unknown(),
            official=official_row(status="Questionable"),
        )
        # Sin conflicto (ESPN Unknown no cuenta), pero Questionable no es Available.
        self.assertFalse(result["conflict"])
        self.assertEqual(result["status"], "Questionable")
        self.assertFalse(result["available_confirmed"])
        self.assertFalse(result["pick_eligible"])

    def test_stale_official_never_confirms(self) -> None:
        result = self._combine(official=official_row(report_published_at="2026-12-30T22:00:00+00:00"))
        self.assertFalse(result["available_confirmed"])
        self.assertFalse(result["pick_eligible"])
        self.assertNotEqual(result["confidence"], "alta")

    def test_official_row_for_other_matchup_is_not_valid(self) -> None:
        result = self._combine(official=official_row(matchup="LAL@GSW"))
        self.assertEqual(result["status"], "Unknown")
        self.assertFalse(result["available_confirmed"])
        self.assertFalse(result["pick_eligible"])

    def test_official_questionable_with_espn_available_is_conflict(self) -> None:
        result = self._combine(
            espn=espn_unknown(status="Available", reported=True, freshness="vigente", reliability="confirmado"),
            official=official_row(status="Questionable"),
        )
        self.assertTrue(result["conflict"])
        self.assertFalse(result["available_confirmed"])
        self.assertFalse(result["pick_eligible"])

    def test_espn_available_alone_is_medium_confidence(self) -> None:
        result = self._combine(
            espn=espn_unknown(status="Available", reported=True, freshness="vigente", reliability="confirmado"),
            official=None,
        )
        self.assertEqual(result["status"], "Available")
        self.assertTrue(result["available_confirmed"])
        self.assertEqual(result["confidence"], "media")
        self.assertTrue(result["pick_eligible"])

    def test_sources_keep_provenance(self) -> None:
        result = self._combine(
            espn=espn_unknown(
                status="Out",
                reported=True,
                freshness="vigente",
                reliability="confirmado",
                source_url="https://www.espn.com/nba/injuries",
                snapshot_at="2027-01-01T21:00:00+00:00",
            )
        )
        sources = {item["source"]: item for item in result["sources"]}
        self.assertIn("espn", sources)
        self.assertIn("nba_official", sources)
        self.assertEqual(sources["espn"]["source_url"], "https://www.espn.com/nba/injuries")
        self.assertEqual(sources["espn"]["snapshot_at"], "2027-01-01T21:00:00+00:00")
        self.assertEqual(sources["nba_official"]["status"], "Available")
        self.assertIsNotNone(sources["nba_official"]["source_url"])


class FeedViewsTests(unittest.TestCase):
    def _report(self, rows, *, published="2027-01-01T22:00:00+00:00", date_day="2027-01-01", matchups=None):
        return {
            "report_date": date_day,
            "report_time_et": "17:00",
            "report_published_at": published,
            "source_url": "https://ak-static.cms.nba.com/referee/injury/Injury-Report_2027-01-01_05_00PM.pdf",
            "rows": rows,
            "not_yet_submitted": [],
            "matchups": matchups
            or [{"matchup": "BOS@UTA", "away_abbr": "BOS", "home_abbr": "UTA", "game_date": date_day, "game_time_et": "09:30"}],
        }

    def test_unknown_not_listed_stays_unknown(self) -> None:
        feed_player = player(name="Not Listed Player")
        views = src.build_feed_views(
            [feed_player],
            {"g1": game()},
            [self._report([official_row()])],
            game_day=GAME_DAY,
            now_utc=NOW,
        )
        view = views["1"]
        self.assertEqual(view["status"], "Unknown")
        self.assertFalse(view["available_confirmed"])
        self.assertFalse(view["pick_eligible"])

    def test_listed_available_confirms(self) -> None:
        feed_player = player()
        views = src.build_feed_views(
            [feed_player],
            {"g1": game()},
            [self._report([official_row()])],
            game_day=GAME_DAY,
            now_utc=NOW,
        )
        view = views["1"]
        self.assertEqual(view["status"], "Available")
        self.assertTrue(view["available_confirmed"])
        self.assertTrue(view["pick_eligible"])
        self.assertEqual(view["confidence"], "alta")

    def test_report_after_game_start_not_used(self) -> None:
        feed_player = player()
        views = src.build_feed_views(
            [feed_player],
            {"g1": game()},
            [self._report([official_row()], published="2027-01-02T03:00:00+00:00")],
            game_day=GAME_DAY,
            now_utc=NOW,
        )
        view = views["1"]
        self.assertEqual(view["status"], "Unknown")
        self.assertFalse(view["available_confirmed"])

    def test_older_valid_report_used_when_latest_is_postgame(self) -> None:
        feed_player = player()
        reports = [
            self._report([official_row(status="Available")], published="2027-01-02T03:00:00+00:00"),  # post-inicio
            self._report([official_row(status="Out")], published="2027-01-01T22:00:00+00:00"),  # pre-inicio
        ]
        views = src.build_feed_views([feed_player], {"g1": game()}, reports, game_day=GAME_DAY, now_utc=NOW)
        view = views["1"]
        self.assertEqual(view["status"], "Out")
        self.assertFalse(view["available_confirmed"])

    def test_not_yet_submitted_team_rows_do_not_confirm(self) -> None:
        report = self._report([], matchups=[])
        report["not_yet_submitted"] = [
            {"team": "Boston Celtics", "matchup": "BOS@UTA", "game_date": GAME_DAY, "game_time_et": "09:30"}
        ]
        views = src.build_feed_views([player()], {"g1": game()}, [report], game_day=GAME_DAY, now_utc=NOW)
        self.assertEqual(views["1"]["status"], "Unknown")
        self.assertFalse(views["1"]["available_confirmed"])

    def test_summarize_views_counts(self) -> None:
        views = {
            "1": {"status": "Available", "confidence": "alta", "conflict": False, "available_confirmed": True, "pick_eligible": True},
            "2": {"status": "Unknown", "confidence": "sin_confirmacion", "conflict": False, "available_confirmed": False, "pick_eligible": False},
            "3": {"status": "Unknown", "confidence": "baja", "conflict": True, "available_confirmed": False, "pick_eligible": False},
        }
        summary = src.summarize_views(views)
        self.assertEqual(summary["total"], 3)
        self.assertEqual(summary["available_confirmed"], 1)
        self.assertEqual(summary["pick_eligible"], 1)
        self.assertEqual(summary["conflicts"], 1)
        self.assertEqual(summary["unknown"], 2)
        self.assertEqual(summary["by_confidence"]["alta"], 1)


if __name__ == "__main__":
    unittest.main()
