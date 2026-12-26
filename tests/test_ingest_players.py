from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

import requests

ROOT_DIR = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = ROOT_DIR / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

from ingest_players import (  # noqa: E402
    PlayersFetchResult,
    _build_name_index,
    _espn_team_abbreviation,
    _is_retriable_http_error,
    _normalize_player_name,
    _normalize_player_name_without_suffix,
    build_espn_source_players,
    build_player_rows,
    fetch_espn_rosters,
    fetch_espn_teams,
    match_espn_athlete,
    players_source,
    validate_player,
)


def espn_team_payload(extra_teams: int = 0) -> dict:
    teams = [
        {"team": {"id": "20", "abbreviation": "TOR", "displayName": "Toronto Raptors"}},
        {"team": {"id": "9", "abbreviation": "GS", "displayName": "Golden State Warriors"}},
        {"team": {"id": "18", "abbreviation": "NY", "displayName": "New York Knicks"}},
    ]
    for index in range(extra_teams):
        teams.append(
            {
                "team": {
                    "id": str(100 + index),
                    "abbreviation": f"X{index}",
                    "displayName": f"Equipo {index}",
                }
            }
        )
    return {"sports": [{"leagues": [{"teams": teams}]}]}


def roster_payload(names: list[str]) -> dict:
    return {
        "athletes": [
            {
                "id": str(1000 + index),
                "fullName": name,
                "firstName": name.split(" ", 1)[0],
                "lastName": name.split(" ", 1)[-1] if " " in name else "",
                "position": {"abbreviation": "G"},
                "height": 76,
                "weight": 190,
                "status": {"name": "Active", "type": "active"},
            }
            for index, name in enumerate(names)
        ]
    }


def athlete(
    full_name: str,
    *,
    team: str = "TOR",
    active: bool = True,
) -> dict:
    parts = full_name.split(" ")
    return {
        "espn_id": "1",
        "full_name": full_name,
        "first_name": parts[0],
        "last_name": " ".join(parts[1:]),
        "position": "G",
        "height_inches": 76,
        "weight_lbs": 190,
        "team_abbreviation": team,
        "active": active,
    }


class PlayerNameNormalizationTests(unittest.TestCase):
    def test_normalize_strips_accents_and_punctuation(self) -> None:
        self.assertEqual(_normalize_player_name("Nikola Jokić"), "nikola jokic")
        self.assertEqual(_normalize_player_name("Luka Dončić"), "luka doncic")
        self.assertEqual(_normalize_player_name("  Dennis   Schröder "), "dennis schroder")
        self.assertEqual(_normalize_player_name("O'Neal, Shaquille"), "o neal shaquille")

    def test_normalize_keeps_suffix(self) -> None:
        self.assertEqual(
            _normalize_player_name("Gary Payton II"),
            "gary payton ii",
        )
        self.assertEqual(
            _normalize_player_name_without_suffix("Gary Payton II"),
            "gary payton",
        )
        self.assertEqual(
            _normalize_player_name_without_suffix("Kevin McCullar Jr."),
            "kevin mccullar",
        )

    def test_espn_team_abbreviation_maps_espn_codes(self) -> None:
        self.assertEqual(_espn_team_abbreviation("GS"), "GSW")
        self.assertEqual(_espn_team_abbreviation("NY"), "NYK")
        self.assertEqual(_espn_team_abbreviation("SA"), "SAS")
        self.assertEqual(_espn_team_abbreviation("NO"), "NOP")
        self.assertEqual(_espn_team_abbreviation("UTAH"), "UTA")
        self.assertEqual(_espn_team_abbreviation("PHO"), "PHX")
        self.assertEqual(_espn_team_abbreviation("WSH"), "WAS")
        self.assertEqual(_espn_team_abbreviation("BKL"), "BKN")
        self.assertEqual(_espn_team_abbreviation("TOR"), "TOR")


class EspnMatchingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.catalog = [
            {"external_id": 2544, "full_name": "LeBron James"},
            {"external_id": 201939, "full_name": "Stephen Curry"},
            {"external_id": 101108, "full_name": "Chris Paul"},
            {"external_id": 203076, "full_name": "Anthony Davis"},
        ]
        self.by_exact, self.by_no_suffix = _build_name_index(self.catalog)

    def test_exact_match(self) -> None:
        result, rule = match_espn_athlete(
            athlete("LeBron James"),
            self.by_exact,
            self.by_no_suffix,
        )
        self.assertEqual(result, 2544)
        self.assertEqual(rule, "exacto")

    def test_match_ignores_accents(self) -> None:
        by_exact, by_no_suffix = _build_name_index(
            [{"external_id": 203999, "full_name": "Nikola Jokić"}]
        )
        result, rule = match_espn_athlete(
            athlete("Nikola Jokic"),
            by_exact,
            by_no_suffix,
        )
        self.assertEqual(result, 203999)
        self.assertEqual(rule, "exacto")

    def test_match_without_suffix_when_unique(self) -> None:
        by_exact, by_no_suffix = _build_name_index(
            [
                {"external_id": 2038, "full_name": "Bobby Portis Jr."},
                {"external_id": 2544, "full_name": "LeBron James"},
            ]
        )
        result, rule = match_espn_athlete(
            athlete("Bobby Portis"),
            by_exact,
            by_no_suffix,
        )
        self.assertEqual(result, 2038)
        self.assertEqual(rule, "sin_sufijo")

    def test_ambiguous_name_is_not_assigned_without_active_signal(self) -> None:
        by_exact, by_no_suffix = _build_name_index(
            [
                {"external_id": 1585, "full_name": "Brandon Williams"},
                {"external_id": 1630314, "full_name": "Brandon Williams"},
            ]
        )
        result, rule = match_espn_athlete(
            athlete("Brandon Williams"),
            by_exact,
            by_no_suffix,
        )
        self.assertIsNone(result)
        self.assertIn("ambiguo", rule)

    def test_ambiguous_name_resolved_by_single_active_candidate(self) -> None:
        by_exact, by_no_suffix = _build_name_index(
            [
                {"external_id": 1585, "full_name": "Brandon Williams"},
                {"external_id": 1630314, "full_name": "Brandon Williams"},
            ]
        )
        result, rule = match_espn_athlete(
            athlete("Brandon Williams"),
            by_exact,
            by_no_suffix,
            known_active_ids={1630314},
        )
        self.assertEqual(result, 1630314)
        self.assertEqual(rule, "exacto+unico_activo")

    def test_unknown_name_is_not_assigned(self) -> None:
        result, rule = match_espn_athlete(
            athlete("Jugador Inexistente"),
            self.by_exact,
            self.by_no_suffix,
        )
        self.assertIsNone(result)
        self.assertIn("no encontrado", rule)


class EspnCatalogTests(unittest.TestCase):
    def test_build_catalog_returns_only_active_players(self) -> None:
        static_players = [
            {"id": 2544, "full_name": "LeBron James", "first_name": "LeBron", "last_name": "James"},
            {"id": 201939, "full_name": "Stephen Curry", "first_name": "Stephen", "last_name": "Curry"},
            {"id": 101108, "full_name": "Chris Paul", "first_name": "Chris", "last_name": "Paul"},
            {"id": 999999, "full_name": "Jugador Historico", "first_name": "Jugador", "last_name": "Historico"},
        ]
        existing = [
            {"external_id": 2544, "full_name": "LeBron James", "first_name": "LeBron", "last_name": "James", "is_active": True},
            {"external_id": 201939, "full_name": "Stephen Curry", "first_name": "Stephen", "last_name": "Curry", "is_active": True},
            {"external_id": 999999, "full_name": "Jugador Historico", "first_name": "Jugador", "last_name": "Historico", "is_active": False},
        ]
        athletes = [
            athlete("LeBron James", team="LAL"),
            athlete("Stephen Curry", team="GSW"),
            athlete("Chris Paul", team="LAC"),
        ]

        players, active_ids, errors = build_espn_source_players(
            athletes,
            static_players,
            existing,
        )
        self.assertEqual(errors, [])
        self.assertEqual(active_ids, {2544, 201939, 101108})
        by_id = {p["id"]: p for p in players}
        # Solo jugadores activos: el histórico 999999 NO aparece en la salida.
        self.assertEqual(set(by_id), {2544, 201939, 101108})
        self.assertNotIn(999999, by_id)
        self.assertEqual(by_id[2544]["team_abbreviation"], "LAL")

    def test_historical_supabase_player_is_not_returned_or_processed(self) -> None:
        existing = [
            {"external_id": 1, "full_name": "Jugador Antiguo", "is_active": False},
            {"external_id": 2, "full_name": "Jugador Actual", "is_active": True},
        ]
        players, active_ids, errors = build_espn_source_players(
            [athlete("Jugador Actual", team="TOR")],
            [{"id": 1, "full_name": "Jugador Antiguo"}, {"id": 2, "full_name": "Jugador Actual"}],
            existing,
        )
        self.assertEqual(errors, [])
        self.assertEqual([p["id"] for p in players], [2])
        self.assertEqual(active_ids, {2})

    def test_build_catalog_keeps_existing_names_with_diacritics(self) -> None:
        static_players = [
            {"id": 203999, "full_name": "Nikola Jokic", "first_name": "Nikola", "last_name": "Jokic"},
        ]
        existing = [
            {"external_id": 203999, "full_name": "Nikola Jokić", "first_name": "Nikola", "last_name": "Jokić", "is_active": True},
        ]
        players, active_ids, errors = build_espn_source_players(
            [athlete("Nikola Jokic", team="DEN")],
            static_players,
            existing,
        )
        self.assertEqual(errors, [])
        self.assertEqual(active_ids, {203999})
        by_id = {p["id"]: p for p in players}
        self.assertEqual(by_id[203999]["full_name"], "Nikola Jokić")
        self.assertEqual(by_id[203999]["last_name"], "Jokić")

    def test_players_missing_from_static_but_in_supabase_are_kept(self) -> None:
        existing = [
            {"external_id": 1643022, "full_name": "Jaden Akins", "first_name": "Jaden", "last_name": "Akins", "is_active": True},
        ]
        players, active_ids, errors = build_espn_source_players(
            [athlete("Jaden Akins", team="DET")],
            [],
            existing,
        )
        self.assertEqual(errors, [])
        self.assertEqual(active_ids, {1643022})
        by_id = {p["id"]: p for p in players}
        self.assertEqual(by_id[1643022]["full_name"], "Jaden Akins")

    def test_unmatched_athlete_is_reported_not_invented(self) -> None:
        players, active_ids, errors = build_espn_source_players(
            [
                athlete("Otro Jugador", team="TOR"),
                athlete("Fantasmita Perez", team="TOR"),
            ],
            [{"id": 1, "full_name": "Otro Jugador"}],
            None,
        )
        self.assertEqual(active_ids, {1})
        self.assertEqual(len(errors), 1)
        self.assertIn("no encontrado", errors[0])

    def test_incomplete_espn_catalog_is_rejected(self) -> None:
        existing = [
            {"external_id": index, "full_name": f"Jugador {index}", "is_active": True}
            for index in range(1, 21)
        ]
        static_players = [
            {"id": index, "full_name": f"Jugador {index}"} for index in range(1, 21)
        ]
        with self.assertRaises(RuntimeError) as context:
            build_espn_source_players(
                [athlete("Jugador 1")],
                static_players,
                existing,
            )
        self.assertIn("incompleto", str(context.exception))


class EspnFetchTests(unittest.TestCase):
    def test_fetch_espn_teams_requires_all_thirty(self) -> None:
        with mock.patch(
            "ingest_players._fetch_json",
            return_value=espn_team_payload(),
        ):
            with self.assertRaises(RuntimeError):
                fetch_espn_teams()

    def test_fetch_espn_teams_maps_abbreviations(self) -> None:
        payload = espn_team_payload(extra_teams=27)
        with mock.patch("ingest_players._fetch_json", return_value=payload):
            teams = fetch_espn_teams()
        self.assertEqual(len(teams), 30)
        self.assertEqual(teams["GSW"], 9)
        self.assertEqual(teams["NYK"], 18)
        self.assertEqual(teams["TOR"], 20)

    def test_fetch_espn_rosters_parses_athletes(self) -> None:
        with mock.patch("ingest_players.ESPN_MIN_ROSTER_PLAYERS", 1):
            with mock.patch(
                "ingest_players._fetch_json",
                return_value=roster_payload(["LeBron James", "Stephen Curry"]),
            ) as fetch_json:
                athletes = fetch_espn_rosters({"LAL": 13, "GSW": 9})
        self.assertEqual(len(athletes), 4)
        self.assertEqual({a["team_abbreviation"] for a in athletes}, {"LAL", "GSW"})
        self.assertEqual(athletes[0]["full_name"], "LeBron James")
        self.assertEqual(athletes[0]["active"], True)
        self.assertEqual(fetch_json.call_count, 2)

    def test_fetch_espn_rosters_retries_failed_team_sequentially(self) -> None:
        calls = {"count": 0}

        def fake_fetch(url: str, params=None) -> dict:
            calls["count"] += 1
            # El primer intento concurrente de un equipo falla; el reintento
            # secuencial posterior sí devuelve el roster.
            if "teams/9/roster" in url and calls["count"] <= 2:
                raise requests.ConnectionError("corte")
            return roster_payload(["Un Jugador"])

        with mock.patch("ingest_players.ESPN_MIN_ROSTER_PLAYERS", 1):
            with mock.patch("ingest_players._fetch_json", side_effect=fake_fetch):
                athletes = fetch_espn_rosters({"LAL": 13, "GSW": 9})
        self.assertEqual(len(athletes), 2)

    def test_fetch_espn_rosters_fails_when_too_few_players(self) -> None:
        with mock.patch(
            "ingest_players._fetch_json",
            return_value=roster_payload(["Solo Uno"]),
        ):
            with self.assertRaises(RuntimeError):
                fetch_espn_rosters({"TOR": 20})

    def test_retriable_http_errors(self) -> None:
        self.assertTrue(_is_retriable_http_error(requests.Timeout("timeout")))
        response = requests.Response()
        response.status_code = 503
        self.assertTrue(_is_retriable_http_error(requests.HTTPError(response=response)))
        response.status_code = 403
        self.assertFalse(_is_retriable_http_error(requests.HTTPError(response=response)))


class PlayersSourceTests(unittest.TestCase):
    def test_players_source_uses_espn_as_primary(self) -> None:
        existing = [{"external_id": 1, "full_name": "Jugador", "is_active": True}]
        with mock.patch(
            "ingest_players._fetch_espn_players",
            return_value=(
                [{"id": 1, "full_name": "Jugador", "team_abbreviation": "TOR"}],
                {1},
                "espn",
                [],
            ),
        ) as espn, mock.patch("ingest_players.source_players") as primary:
            fetched = players_source(existing)
        espn.assert_called_once_with(existing)
        primary.assert_not_called()
        self.assertEqual(fetched.source, "espn")
        self.assertEqual(fetched.active_ids, {1})

    def test_players_source_falls_back_to_stats_nba_on_espn_failure(self) -> None:
        with mock.patch(
            "ingest_players._fetch_espn_players",
            side_effect=RuntimeError("ESPN no disponible"),
        ):
            with mock.patch(
                "ingest_players.source_players",
                return_value=([{"id": 1, "full_name": "Jugador"}], {1}),
            ) as primary:
                fetched = players_source()
        primary.assert_called_once_with()
        self.assertEqual(fetched.source, "stats.nba.com")
        self.assertEqual(fetched.active_ids, {1})

    def test_players_source_raises_when_both_sources_fail(self) -> None:
        with mock.patch(
            "ingest_players._fetch_espn_players",
            side_effect=RuntimeError("ESPN no disponible"),
        ):
            with mock.patch(
                "ingest_players.source_players",
                side_effect=Exception("Read timed out"),
            ):
                with self.assertRaises(Exception):
                    players_source()


class ValidateEspnPlayerTests(unittest.TestCase):
    def test_active_player_resolves_team_by_abbreviation(self) -> None:
        row, error = validate_player(
            {
                "id": 1643022,
                "full_name": "Jaden Akins",
                "first_name": "Jaden",
                "last_name": "Akins",
                "team_abbreviation": "DET",
            },
            active_ids={1643022},
            teams_by_external_id={},
            ingested_at="2026-12-25T00:00:00+00:00",
            teams_by_abbreviation={"DET": "det-uuid"},
        )
        self.assertIsNone(error)
        assert row is not None
        self.assertEqual(row["team_id"], "det-uuid")
        self.assertTrue(row["is_active"])
        self.assertEqual(row["external_id"], 1643022)

    def test_active_player_with_unknown_team_is_an_error(self) -> None:
        row, error = validate_player(
            {
                "id": 1643022,
                "full_name": "Jaden Akins",
                "team_abbreviation": "ZZZ",
            },
            active_ids={1643022},
            teams_by_external_id={},
            ingested_at="2026-12-25T00:00:00+00:00",
            teams_by_abbreviation={"DET": "det-uuid"},
        )
        self.assertIsNone(row)
        self.assertIn("equipo ESPN", error or "")

    def test_inactive_historical_player_keeps_no_team_and_is_inactive(self) -> None:
        row, error = validate_player(
            {"id": 999999, "full_name": "Jugador Historico"},
            active_ids=set(),
            teams_by_external_id={},
            ingested_at="2026-12-25T00:00:00+00:00",
            teams_by_abbreviation={"DET": "det-uuid"},
        )
        self.assertIsNone(error)
        assert row is not None
        self.assertFalse(row["is_active"])
        self.assertIsNone(row["team_id"])

    def test_espn_rows_pass_through_build_player_rows(self) -> None:
        players = [
            {
                "id": 1643022,
                "full_name": "Jaden Akins",
                "first_name": "Jaden",
                "last_name": "Akins",
                "team_abbreviation": "DET",
            },
            {"id": 999999, "full_name": "Jugador Historico"},
        ]
        rows, errors, active_count, inactive_count = build_player_rows(
            players,
            active_ids={1643022},
            teams_by_external_id={},
            ingested_at="2026-12-25T00:00:00+00:00",
            teams_by_abbreviation={"DET": "det-uuid"},
        )
        self.assertEqual(errors, [])
        self.assertEqual(active_count, 1)
        self.assertEqual(inactive_count, 1)
        by_id = {row["external_id"]: row for row in rows}
        self.assertEqual(by_id[1643022]["team_id"], "det-uuid")
        self.assertTrue(by_id[1643022]["is_active"])
        self.assertFalse(by_id[999999]["is_active"])


class RunIngestionTests(unittest.TestCase):
    """Flujo completo de `run_ingestion` cuando la primaria falla y entra ESPN."""

    def test_run_ingestion_uses_espn_fallback_and_upserts(self) -> None:
        import ingest_players as ip

        upserted_rows: list[dict] = []
        logs: list[tuple] = []

        def fake_upsert(client, rows):
            upserted_rows.extend(rows)
            return len(rows), [], 0

        fetched = PlayersFetchResult(
            players=[
                {
                    "id": 1643022,
                    "full_name": "Jaden Akins",
                    "first_name": "Jaden",
                    "last_name": "Akins",
                    "team_abbreviation": "DET",
                },
                {"id": 999999, "full_name": "Jugador Historico"},
            ],
            active_ids={1643022},
            source="espn",
            match_errors=[],
        )

        with mock.patch("ingest_players.insert_ingestion_log") as insert_log:
            with mock.patch("ingest_players.update_ingestion_log", side_effect=lambda *a, **k: logs.append((a, k))):
                with mock.patch("ingest_players.fetch_teams", return_value={}):
                    with mock.patch(
                        "ingest_players._fetch_team_abbreviations",
                        return_value={"DET": "det-uuid"},
                    ):
                        with mock.patch(
                            "ingest_players.fetch_existing_players",
                            return_value=[],
                        ):
                            with mock.patch(
                                "ingest_players.players_source",
                                return_value=fetched,
                            ):
                                with mock.patch(
                                    "ingest_players.upsert_players",
                                    side_effect=fake_upsert,
                                ):
                                    exit_code = ip.run_ingestion(mock.Mock())

        insert_log.assert_called_once()
        self.assertEqual(exit_code, 0)
        self.assertEqual(len(upserted_rows), 2)
        by_id = {row["external_id"]: row for row in upserted_rows}
        self.assertTrue(by_id[1643022]["is_active"])
        self.assertEqual(by_id[1643022]["team_id"], "det-uuid")
        self.assertFalse(by_id[999999]["is_active"])
        self.assertTrue(logs)
        status, metadata = logs[0][0][2], logs[0][0][8]
        self.assertEqual(status, "success")
        self.assertEqual(metadata["source"], "espn")

    def test_run_ingestion_marks_partial_with_match_errors(self) -> None:
        import ingest_players as ip

        fetched = PlayersFetchResult(
            players=[{"id": 1, "full_name": "Jugador", "team_abbreviation": "DET"}],
            active_ids={1},
            source="espn",
            match_errors=["Atleta ESPN 'X': nombre no encontrado"],
        )
        logs: list[tuple] = []

        with mock.patch("ingest_players.insert_ingestion_log"):
            with mock.patch("ingest_players.update_ingestion_log", side_effect=lambda *a, **k: logs.append(a)):
                with mock.patch("ingest_players.fetch_teams", return_value={}):
                    with mock.patch(
                        "ingest_players._fetch_team_abbreviations",
                        return_value={"DET": "det-uuid"},
                    ):
                        with mock.patch("ingest_players.fetch_existing_players", return_value=[]):
                            with mock.patch("ingest_players.players_source", return_value=fetched):
                                with mock.patch(
                                    "ingest_players.upsert_players",
                                    return_value=(1, [], 0),
                                ):
                                    exit_code = ip.run_ingestion(mock.Mock())

        self.assertEqual(exit_code, 0)
        status = logs[0][2]
        self.assertEqual(status, "partial")


if __name__ == "__main__":
    unittest.main()
