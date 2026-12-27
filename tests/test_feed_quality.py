from __future__ import annotations

import json
import math
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = ROOT_DIR / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import generar_datos_nba as generator
from claude_feed import (
    build_availability,
    build_injuries_section,
    build_summary,
    game_log_entry,
)
from feed_quality import (
    assess_injury_note,
    availability_label,
    build_profile_index,
    clean_profile,
    clean_scalar,
    find_invalid_values,
    parse_timestamp,
    resolve_log_team,
    strip_redundant_profiles,
    team_search_tokens,
)

FIXTURE = json.loads((ROOT_DIR / "tests" / "fixtures" / "injury_assessment_cases.json").read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# 1. Limpieza de valores inválidos y perfiles
# ---------------------------------------------------------------------------


class CleanValuesTests(unittest.TestCase):
    def test_invalid_scalars_become_none(self) -> None:
        for value in ("nan", "NaN", " None ", "null", "", "   ", "N/A", "<NA>", float("nan"), float("inf"), None):
            with self.subTest(value=value):
                self.assertIsNone(clean_scalar(value))

    def test_valid_scalars_are_kept(self) -> None:
        self.assertEqual(clean_scalar(" 6-7 "), "6-7")
        self.assertEqual(clean_scalar("Providence"), "Providence")
        self.assertEqual(clean_scalar(0), 0)
        self.assertEqual(clean_scalar(11), 11)
        self.assertIs(clean_scalar(False), False)

    def test_clean_profile_normalizes_without_inventing_fields(self) -> None:
        profile = {
            "position": "F",
            "jersey_number": "nan",
            "height": "6-7",
            "weight": "None",
            "college": "",
            "country": "USA",
            "draft_year": "2019",
            "draft_round": 2.0,
            "draft_number": float("nan"),
        }
        cleaned = clean_profile(profile)
        self.assertEqual(
            cleaned,
            {
                "position": "F",
                "jersey_number": None,
                "height": "6-7",
                "weight": None,
                "college": None,
                "country": "USA",
                "draft_year": 2019,
                "draft_round": 2,
                "draft_number": None,
            },
        )
        self.assertEqual(set(cleaned), set(profile))
        self.assertIsNone(clean_profile(None))
        self.assertIsNone(clean_profile("nan"))

    def test_find_invalid_values_reports_paths(self) -> None:
        payload = {"a": {"b": ["ok", "nan"]}, "c": "", "d": float("nan")}
        found = find_invalid_values(payload)
        self.assertEqual(len(found), 3)
        without_empty = find_invalid_values(payload, include_empty=False)
        self.assertEqual(len(without_empty), 2)
        self.assertEqual(find_invalid_values({"a": "valor"}), [])

    def test_enrich_players_cleans_nba_api_values(self) -> None:
        teams = {"t1": {"id": "t1", "external_id": 1, "abbreviation": "DEN", "name": "Denver Nuggets"}}
        players = {"p1": {"id": "p1", "external_id": 7, "full_name": "Alpha Diallo", "team_id": "t1", "position": "F"}}
        nba_players = {7: {"jersey_number": "nan", "height": "6-7", "weight": "None", "college": "", "country": "USA"}}
        enriched = generator.enrich_players(players, nba_players, teams)
        profile = enriched["p1"]["profile"]
        self.assertIsNone(profile["jersey_number"])
        self.assertIsNone(profile["weight"])
        self.assertIsNone(profile["college"])
        self.assertEqual(profile["height"], "6-7")

    def test_load_saved_profiles_cleans_old_invalid_values(self) -> None:
        saved = {
            "7": {
                "name": "Alpha Diallo",
                "position": "F",
                "profile": {"position": "F", "jersey_number": "nan", "height": "6-7", "weight": "nan"},
            }
        }
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "jugadores_perfil.json"
            path.write_text(json.dumps(saved), encoding="utf-8")
            with mock.patch.object(generator, "PROFILES_PATH", path):
                loaded = generator.load_saved_profiles()
        self.assertIsNone(loaded[7]["jersey_number"])
        self.assertIsNone(loaded[7]["weight"])
        self.assertEqual(loaded[7]["height"], "6-7")
        self.assertEqual(loaded[7]["position"], "F")


class ProfileDeduplicationTests(unittest.TestCase):
    def players(self) -> list[dict]:
        return [
            {"player_id": 1, "name": "A", "position": "F", "profile": {"position": "F", "jersey_number": "nan"}, "x": 1},
            {"player_id": 2, "name": "B", "position": "G", "profile": None},
        ]

    def test_profile_removed_only_when_fully_covered(self) -> None:
        players = self.players()
        index = build_profile_index(players)
        stripped, warnings = strip_redundant_profiles(players, index)
        self.assertEqual(warnings, [])
        for player in stripped:
            self.assertNotIn("profile", player)
        # Se conservan las estadísticas y demás campos.
        self.assertEqual(stripped[0]["x"], 1)
        self.assertEqual(stripped[0]["position"], "F")
        self.assertIsNone(index["1"]["profile"]["jersey_number"])
        # El original no se muta.
        self.assertIn("profile", players[0])

    def test_profile_kept_and_reported_when_not_in_index(self) -> None:
        players = self.players()
        stripped, warnings = strip_redundant_profiles(players, {})
        self.assertIn("profile", stripped[0])
        self.assertEqual(len(warnings), 2)

    def test_profile_kept_when_index_differs(self) -> None:
        players = self.players()
        index = build_profile_index(players)
        index["1"]["profile"]["jersey_number"] = "99"
        stripped, warnings = strip_redundant_profiles(players, index)
        self.assertIn("profile", stripped[0])
        self.assertEqual(len(warnings), 1)

    def test_main_flow_keeps_profiles_file_complete(self) -> None:
        data = {"players": self.players(), "warnings": [], "games": [], "generated_at_utc": "x"}
        profiles = build_profile_index(data["players"])
        data["players"], warnings = strip_redundant_profiles(data["players"], profiles)
        self.assertEqual(set(profiles), {"1", "2"})
        self.assertEqual(warnings, [])


# ---------------------------------------------------------------------------
# 2. Equipo real de cada partido
# ---------------------------------------------------------------------------

TEAMS = {
    "t-lac": {"id": "t-lac", "abbreviation": "LAC", "name": "LA Clippers"},
    "t-den": {"id": "t-den", "abbreviation": "DEN", "name": "Denver Nuggets"},
    "t-min": {"id": "t-min", "abbreviation": "MIN", "name": "Minnesota Timberwolves"},
    "t-hou": {"id": "t-hou", "abbreviation": "HOU", "name": "Houston Rockets"},
}


def stat_row(team_id: object, game_id: str = "g1", player_id: str = "p1", **overrides) -> dict:
    row = {
        "game_id": game_id,
        "player_id": player_id,
        "team_id": team_id,
        "started": True,
        "did_not_play": False,
        "minutes": 30.0,
        "points": 10,
        "rebounds": 5,
        "assists": 2,
        "steals": 1,
        "blocks": 0,
        "turnovers": 1,
    }
    row.update(overrides)
    return row


def finished_game(game_id: str, date: str, away: str, home: str, away_score: int, home_score: int) -> dict:
    return {
        "id": game_id,
        "external_id": f"002260{game_id[-4:]}",
        "game_date": date,
        "away_team_id": away,
        "home_team_id": home,
        "away_score": away_score,
        "home_score": home_score,
    }


class GameLogTeamTests(unittest.TestCase):
    def test_resolve_log_team(self) -> None:
        self.assertEqual(resolve_log_team("t-lac", TEAMS), "LAC")
        self.assertIsNone(resolve_log_team(None, TEAMS))
        self.assertIsNone(resolve_log_team("None", TEAMS))
        self.assertIsNone(resolve_log_team("desconocido", TEAMS))
        self.assertIsNone(resolve_log_team("t-lac", {"t-lac": {"abbreviation": "nan"}}))

    def test_game_log_entry_always_has_team_key(self) -> None:
        entry = game_log_entry(
            game_id="1",
            game_date="2026-12-01",
            team="LAC",
            opponent="MIN",
            is_home=True,
            result="W",
            row=stat_row("t-lac"),
        )
        self.assertEqual(entry["team"], "LAC")
        without_team = game_log_entry(
            game_id="1", game_date="2026-12-01", opponent="MIN", is_home=True, result="W", row=stat_row("t-lac")
        )
        self.assertIn("team", without_team)
        self.assertIsNone(without_team["team"])

    def test_traded_player_keeps_the_team_of_each_game(self) -> None:
        games = [
            finished_game("g-0001", "2026-12-03", "t-min", "t-lac", 100, 110),  # LAC local
            finished_game("g-0002", "2026-12-20", "t-den", "t-hou", 120, 100),  # DEN visitante
        ]
        rows = [
            stat_row("t-lac", game_id="g-0001"),
            stat_row("t-den", game_id="g-0002"),
        ]
        logs = generator.build_game_logs(games, rows, TEAMS)["p1"]
        by_date = {entry["date"]: entry for entry in logs}
        self.assertEqual(by_date["2026-12-03"]["team"], "LAC")
        self.assertEqual(by_date["2026-12-03"]["opponent"], "MIN")
        self.assertEqual(by_date["2026-12-03"]["result"], "W")
        self.assertEqual(by_date["2026-12-20"]["team"], "DEN")
        self.assertEqual(by_date["2026-12-20"]["opponent"], "HOU")
        self.assertEqual(by_date["2026-12-20"]["result"], "W")
        self.assertEqual({entry["team"] for entry in logs}, {"LAC", "DEN"})

    def test_unknown_team_is_never_inferred(self) -> None:
        games = [finished_game("g-0003", "2026-12-05", "t-min", "t-lac", 100, 110)]
        # team_id ausente y team_id de un equipo que no jugó ese partido.
        for team_id in (None, "t-hou"):
            with self.subTest(team_id=team_id):
                logs = generator.build_game_logs(games, [stat_row(team_id, game_id="g-0003")], TEAMS)["p1"]
                self.assertEqual(len(logs), 1)
                self.assertIsNone(logs[0]["home"])
                self.assertIsNone(logs[0]["opponent"])
                self.assertIsNone(logs[0]["result"])  # antes se calculaba como si fuera visitante
        no_catalog = generator.build_game_logs(games, [stat_row("t-lac", game_id="g-0003")], {})["p1"]
        self.assertIsNone(no_catalog[0]["team"])

    def test_history_is_not_reduced(self) -> None:
        games = [finished_game(f"g-{i:04d}", f"2026-12-{i:02d}", "t-min", "t-lac", 90, 100) for i in range(1, 21)]
        rows = [stat_row("t-lac", game_id=f"g-{i:04d}") for i in range(1, 21)]
        logs = generator.build_game_logs(games, rows, TEAMS)["p1"]
        self.assertEqual(len(logs), 15)
        self.assertEqual(logs[0]["date"], "2026-12-20")
        for entry in logs:
            for key in ("minutes", "points", "rebounds", "assists", "steals", "blocks", "turnovers", "PRA", "PR", "PA", "RA"):
                self.assertIn(key, entry)


# ---------------------------------------------------------------------------
# 3. Evaluación de notas de lesión
# ---------------------------------------------------------------------------


class InjuryAssessmentTests(unittest.TestCase):
    def test_shared_cases(self) -> None:
        for case in FIXTURE["cases"]:
            with self.subTest(case=case["id"]):
                result = assess_injury_note(**case["input"], teams=FIXTURE["teams"])
                for key, expected in case["expected"].items():
                    self.assertEqual(result[key], expected, f"{case['id']} → {key}")

    def test_note_is_never_turned_into_a_definitive_status(self) -> None:
        for case in FIXTURE["cases"]:
            result = assess_injury_note(**case["input"], teams=FIXTURE["teams"])
            if result["reliability"] != "confirmado":
                self.assertIsNone(result["status_confirmed"], case["id"])
            # El estado original de ESPN nunca se reescribe.
            self.assertEqual(result["status_espn"], clean_scalar(case["input"]["status"]))

    def test_contradiction_is_never_confirmed(self) -> None:
        for case in FIXTURE["cases"]:
            result = assess_injury_note(**case["input"], teams=FIXTURE["teams"])
            if result["consistency"] in {"contradiccion", "mixto"}:
                self.assertNotEqual(result["reliability"], "confirmado", case["id"])

    def test_mixed_signals_are_uncertain(self) -> None:
        result = assess_injury_note(
            status="Out",
            reason="Smith is questionable but could be ruled out for Friday's game against the Nuggets.",
            now_utc="2026-12-25T23:00:00Z",
            game_day="2026-12-25",
            team_abbreviation="GSW",
            upcoming_opponent="DEN",
            teams=FIXTURE["teams"],
        )
        self.assertEqual(result["consistency"], "mixto")
        self.assertEqual(result["reliability"], "incierto")

    def test_parse_timestamp(self) -> None:
        self.assertEqual(parse_timestamp("2026-12-25T10:00:00Z").hour, 10)
        self.assertEqual(parse_timestamp("2026-12-25T10:00:00").tzinfo.utcoffset(None).total_seconds(), 0)
        self.assertIsNone(parse_timestamp("no es fecha"))
        self.assertIsNone(parse_timestamp(None))
        self.assertIsNone(parse_timestamp("nan"))

    def test_team_tokens_include_city_without_city_column(self) -> None:
        tokens = team_search_tokens(FIXTURE["teams"])
        self.assertIn("golden state", tokens["GSW"])
        self.assertIn("oklahoma city", tokens["OKC"])
        self.assertIn("warriors", tokens["GSW"])
        # Ciudades ambiguas no identifican a un equipo concreto.
        self.assertNotIn("los angeles", tokens.get("LAC", set()))

    def test_availability_available_player_has_no_assessment(self) -> None:
        injury = {"status": "Available", "reason": "Sin lesión reportada por ESPN", "snapshot_at": "2026-12-25T10:00:00Z"}
        availability = build_availability(injury, now_utc="2026-12-25T11:00:00Z")
        self.assertIsNone(availability["assessment"])
        self.assertIs(availability["available"], True)

    def test_availability_out_player_keeps_original_flag_and_adds_confirmation(self) -> None:
        injury = {
            "status": "Out",
            "reason": "Smith (ankle) has been ruled out for Friday's game against the Nuggets.",
            "snapshot_at": "2026-12-25T10:00:00Z",
            "note_published_at": "2026-12-25T09:00:00Z",
        }
        context = {"game_day": "2026-12-25", "team_abbreviation": "GSW", "upcoming_opponent": "DEN", "teams": FIXTURE["teams"]}
        confirmed = build_availability(injury, now_utc="2026-12-25T11:00:00Z", assessment_context=context)
        self.assertIs(confirmed["available"], False)
        self.assertIs(confirmed["available_confirmed"], False)
        self.assertEqual(confirmed["assessment"]["reliability"], "confirmado")

        contradicted = dict(injury, reason="Smith (ankle) is probable for Friday's game against the Nuggets.")
        uncertain = build_availability(contradicted, now_utc="2026-12-25T11:00:00Z", assessment_context=context)
        self.assertIs(uncertain["available"], False)  # el campo original no cambia
        self.assertIsNone(uncertain["available_confirmed"])  # pero no se afirma
        self.assertEqual(uncertain["assessment"]["reliability"], "incierto")

    def test_injuries_section_contains_assessment_and_note_date(self) -> None:
        rows = [
            {
                "player_id": "p1",
                "name": "Draymond Green",
                "external_id": 1,
                "team_abbreviation": "GSW",
                "status": "Out",
                "reason": "Green (abdomen) is probable for Friday's game against the Nuggets.",
                "snapshot_at": "2026-12-25T10:00:00Z",
                "note_published_at": "2026-12-25T09:00:00Z",
                "source": "espn",
            }
        ]
        section = build_injuries_section(
            rows,
            now_utc="2026-12-25T11:00:00Z",
            game_day="2026-12-25",
            teams=FIXTURE["teams"],
            upcoming_opponents={"GSW": "DEN"},
        )
        self.assertEqual(section[0]["assessment"]["reliability"], "incierto")
        self.assertEqual(section[0]["assessment"]["consistency"], "contradiccion")
        self.assertEqual(section[0]["assessment"]["note_published_at"], "2026-12-25T09:00:00+00:00")
        self.assertEqual(section[0]["status"], "Out")  # estado original intacto

    def test_fetch_injuries_requests_real_note_date(self) -> None:
        self.assertIn("note_published_at:raw_payload->>date", generator.INJURY_COLUMNS)
        client = mock.Mock()
        client.select.return_value = []
        generator.fetch_injuries(client)
        self.assertEqual(client.select.call_args.args[1], generator.INJURY_COLUMNS)

    def test_availability_label_marks_unconfirmed(self) -> None:
        self.assertEqual(availability_label("baja (out)", {"reliability": "confirmado"}), "baja (out)")
        self.assertEqual(availability_label("baja (out)", {"reliability": "incierto"}), "baja (out) [INCIERTO]")
        self.assertEqual(availability_label("baja (out)", {"reliability": "desactualizado"}), "baja (out) [DESACTUALIZADO]")
        self.assertEqual(availability_label("disponible", None), "disponible")


# ---------------------------------------------------------------------------
# 4. Resumen, validación y escritura
# ---------------------------------------------------------------------------


def sample_data() -> dict:
    log = game_log_entry(
        game_id="1",
        game_date="2026-12-11",
        team="LAC",
        opponent="MIN",
        is_home=True,
        result="W",
        row=stat_row("t-lac"),
    )
    return {
        "generated_at_utc": "2026-12-25T23:00:00+00:00",
        "date": "2026-12-25",
        "timezone": "America/New_York",
        "status": "ok",
        "games": [{"game_id": "g", "away": {"abbreviation": "GSW"}, "home": {"abbreviation": "DEN"}, "context": {}, "status": "scheduled"}],
        "injuries": [
            {
                "name": "Draymond Green",
                "team": "GSW",
                "detail": "baja (out)",
                "reason": "Green is probable",
                "updated_at": "x",
                "assessment": {"reliability": "incierto", "reasons": ["texto_indica_probable_y_estado_es_out"], "note_published_at": None},
            }
        ],
        "players": [
            {
                "player_id": 1,
                "name": "Derrick Jones Jr.",
                "plays_today": True,
                "team": {"abbreviation": "DEN"},
                "opponent": {"abbreviation": "GSW"},
                "home": False,
                "availability": {"detail": "baja (out)", "assessment": {"reliability": "desactualizado"}},
                "season": None,
                "last_5": None,
                "last_10": None,
                "last_15": None,
                "last_15_games": [log],
            }
        ],
        "warnings": [],
    }


class SummaryAndValidationTests(unittest.TestCase):
    def test_summary_shows_team_of_each_game_and_reliability(self) -> None:
        text = build_summary(sample_data())
        self.assertIn("2026-12-11 [LAC] vs MIN (L)", text)
        self.assertIn("baja (out) [DESACTUALIZADO]", text)
        self.assertIn("fiabilidad: incierto (texto_indica_probable_y_estado_es_out)", text)
        self.assertIn("nota publicada: fecha n/d", text)

    def test_validate_flags_logs_without_team_key(self) -> None:
        data = sample_data()
        self.assertEqual(generator.validate_data(data), [])
        del data["players"][0]["last_15_games"][0]["team"]
        errors = generator.validate_data(data)
        self.assertTrue(any("sin campo team" in error for error in errors))

    def test_validate_flags_invalid_strings(self) -> None:
        data = sample_data()
        data["players"][0]["position"] = "nan"
        profiles = {"1": {"name": "x", "position": "F", "profile": {"weight": ""}}}
        errors = generator.validate_data(data, profiles)
        self.assertTrue(any("datos" in error for error in errors))
        self.assertTrue(any("perfiles" in error for error in errors))

    def test_write_outputs_rejects_nan_instead_of_writing_invalid_json(self) -> None:
        data = sample_data()
        data["players"][0]["season"] = {"points": math.nan}
        with tempfile.TemporaryDirectory() as folder:
            public = Path(folder)
            with (
                mock.patch.object(generator, "PUBLIC_DIR", public),
                mock.patch.object(generator, "DATA_PATH", public / "datos.json"),
                mock.patch.object(generator, "SUMMARY_PATH", public / "resumen.txt"),
                mock.patch.object(generator, "PROFILES_PATH", public / "jugadores_perfil.json"),
            ):
                with self.assertRaises(ValueError):
                    generator.write_outputs(data, profiles={})
                self.assertFalse((public / "datos.json").exists())

    def test_write_outputs_writes_valid_json(self) -> None:
        data = sample_data()
        with tempfile.TemporaryDirectory() as folder:
            public = Path(folder)
            with (
                mock.patch.object(generator, "PUBLIC_DIR", public),
                mock.patch.object(generator, "DATA_PATH", public / "datos.json"),
                mock.patch.object(generator, "SUMMARY_PATH", public / "resumen.txt"),
                mock.patch.object(generator, "PROFILES_PATH", public / "jugadores_perfil.json"),
            ):
                generator.write_outputs(data, profiles={"1": {"name": "x", "position": "F", "profile": None}})
                loaded = json.loads((public / "datos.json").read_text(encoding="utf-8"))
                self.assertEqual(loaded["players"][0]["last_15_games"][0]["team"], "LAC")
                self.assertTrue((public / "resumen.txt").read_text(encoding="utf-8").startswith("BET NBA"))


# ---------------------------------------------------------------------------
# 5. Verificación con los datos reales publicados en el repositorio
# ---------------------------------------------------------------------------

REAL_DATA_PATH = ROOT_DIR / "public" / "datos.json"
REAL_PROFILES_PATH = ROOT_DIR / "public" / "jugadores_perfil.json"


@unittest.skipUnless(REAL_DATA_PATH.exists() and REAL_PROFILES_PATH.exists(), "faltan los JSON públicos")
class RealPublishedDataTests(unittest.TestCase):
    """Invariantes sobre los JSON reales (no dependen de la fecha de la jornada)."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.data = json.loads(REAL_DATA_PATH.read_text(encoding="utf-8"))
        cls.profiles = json.loads(REAL_PROFILES_PATH.read_text(encoding="utf-8"))

    def test_published_profiles_clean_without_losing_players(self) -> None:
        index = {key: {**value, "profile": clean_profile(value.get("profile"))} for key, value in self.profiles.items()}
        self.assertEqual(len(index), len(self.profiles))
        self.assertEqual(find_invalid_values(index), [])
        for key, original in self.profiles.items():
            raw = original.get("profile") or {}
            for field, value in raw.items():
                if clean_scalar(value) is not None:
                    self.assertEqual(index[key]["profile"][field], clean_scalar(value))

    def test_profiles_can_be_removed_from_published_players(self) -> None:
        profiles = build_profile_index(self.data["players"])
        stripped, warnings = strip_redundant_profiles(self.data["players"], profiles)
        self.assertEqual(warnings, [])
        self.assertEqual(len(stripped), len(self.data["players"]))
        self.assertTrue(all("profile" not in player for player in stripped))
        for original, player in zip(self.data["players"], stripped):
            self.assertEqual(player["last_15_games"], original["last_15_games"])
            self.assertEqual(player["last_5"], original["last_5"])
            self.assertEqual(player["last_10"], original["last_10"])
            self.assertEqual(player["season"], original["season"])
        self.assertEqual(set(profiles), {str(player["player_id"]) for player in self.data["players"]})

    def test_assessment_of_published_injuries(self) -> None:
        teams = [{"abbreviation": t["abbreviation"], "name": t["name"], "city": None} for t in self.data["teams"]]
        opponents: dict[str, str] = {}
        for game in self.data["games"]:
            away, home = game["away"]["abbreviation"], game["home"]["abbreviation"]
            opponents[away], opponents[home] = home, away
        self.assertTrue(self.data["injuries"])
        for injury in self.data["injuries"]:
            result = assess_injury_note(
                status=injury["status"],
                reason=injury["reason"],
                now_utc=self.data["generated_at_utc"],
                game_day=self.data["date"],
                team_abbreviation=injury["team"],
                upcoming_opponent=opponents.get(injury["team"]),
                teams=teams,
            )
            self.assertIn(result["reliability"], {"confirmado", "incierto", "desactualizado"})
            reason = (injury["reason"] or "").lower()
            if injury["status"].lower() == "out" and "questionable" in reason:
                self.assertNotEqual(result["reliability"], "confirmado", injury["name"])
            if "preseason" in reason:
                self.assertEqual(result["reliability"], "desactualizado", injury["name"])
            # Sin fecha de publicación nunca puede declararse vigente por antigüedad.
            self.assertIsNone(result["note_published_at"])


if __name__ == "__main__":
    unittest.main()
