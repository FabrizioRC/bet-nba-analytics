import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import bet_nba_analyst  # noqa: E402
import propline_client  # noqa: E402

ENV_KEYS = (
    "BET_NBA_ANALYST_ROOT",
    "BET_CONFIG_PATH",
    "BET_DATA_PATH",
    "BET_REPORTS_DIR",
    "BET_HISTORY_PATH",
)


class FakePropLineClient:
    def __init__(self, events, odds):
        self.events = events
        self.odds = odds
        self.event_calls = 0
        self.odds_calls = 0

    def fetch_events(self, timeout=30):
        self.event_calls += 1
        return self.events

    def fetch_odds(self, event_id, timeout=30):
        self.odds_calls += 1
        return self.odds[event_id]

    @staticmethod
    def normalize_odds(payload):
        return propline_client.normalize_odds(payload)


def recent_games(played=10, starts=7, **overrides):
    games = []
    for index in range(played):
        game = {"did_not_play": False, "started": index < starts}
        game.update(overrides)
        games.append(game)
    return games


def eligible_player(player_id=1, name="LeBron James", status="Available", **overrides):
    player = {
        "player_id": player_id,
        "name": name,
        "plays_today": True,
        "availability": {"status": status, "available": status.lower() in {"available", "active"}},
        "last_15_games": recent_games(),
        "season": {"games": 20, "points": 24.5},
        "last_5": {"games": 5},
        "last_10": {"games": 10},
        "last_15": {"games": 15},
        "team": {"name": "Los Angeles Lakers", "abbreviation": "LAL"},
        "opponent": {"name": "Boston Celtics", "abbreviation": "BOS"},
        "game_id": "g1",
        "home": True,
    }
    player.update(overrides)
    return player


class EnvMixin:
    def setUp(self):
        self._saved = {key: os.environ.get(key) for key in ENV_KEYS}
        for key in ENV_KEYS:
            os.environ.pop(key, None)

    def tearDown(self):
        for key, value in self._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def set_env(self, **values):
        for key, value in values.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = str(value)


class PathsTests(EnvMixin, unittest.TestCase):
    def test_resolve_root_override(self):
        with tempfile.TemporaryDirectory() as temp:
            self.set_env(BET_NBA_ANALYST_ROOT=temp)
            self.assertEqual(bet_nba_analyst.resolve_root(), Path(temp).resolve())

    def test_default_paths_are_under_root(self):
        with tempfile.TemporaryDirectory() as temp:
            self.set_env(BET_NBA_ANALYST_ROOT=temp)
            paths = bet_nba_analyst.resolve_paths()
            self.assertEqual(paths["config"], Path(temp).resolve() / "bet_config.json")
            self.assertEqual(paths["data"], Path(temp).resolve() / "public" / "datos.json")
            self.assertEqual(paths["reports_dir"], Path(temp).resolve() / "reports")
            self.assertEqual(paths["history"], Path(temp).resolve() / "reports" / "history.jsonl")
            self.assertEqual(paths["lock"], Path(temp).resolve() / "reports" / ".bet-nba-analyst.lock")

    def test_env_overrides_apply_and_history_governs_reports_dir(self):
        with tempfile.TemporaryDirectory() as temp:
            self.set_env(
                BET_NBA_ANALYST_ROOT=temp,
                BET_CONFIG_PATH=Path(temp) / "custom" / "config.json",
                BET_DATA_PATH=Path(temp) / "feed" / "datos.json",
                BET_HISTORY_PATH=Path(temp) / "audit" / "history.jsonl",
            )
            paths = bet_nba_analyst.resolve_paths()
            self.assertEqual(paths["config"], Path(temp).resolve() / "custom" / "config.json")
            self.assertEqual(paths["data"], Path(temp).resolve() / "feed" / "datos.json")
            self.assertEqual(paths["history"], Path(temp).resolve() / "audit" / "history.jsonl")
            self.assertEqual(paths["reports_dir"], Path(temp).resolve() / "audit")
            self.assertEqual(paths["candidates"], Path(temp).resolve() / "audit" / "bet-candidates.json")

    def test_home_and_repo_root_without_override(self):
        expected = Path(bet_nba_analyst.__file__).resolve().parents[1]
        self.assertEqual(bet_nba_analyst.resolve_root(), expected)
        paths = bet_nba_analyst.resolve_paths()
        self.assertTrue(str(paths["config"]).startswith(str(expected)))


class ConfigTests(EnvMixin, unittest.TestCase):
    def test_default_config_is_created(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "bet_config.json"
            config, created = bet_nba_analyst.load_or_create_config(path)
            self.assertTrue(created)
            self.assertTrue(path.exists())
            self.assertTrue(config["conservative"])
            self.assertIsNone(config["max_candidates"])
            self.assertTrue(config["require_known_availability"])

    def test_missing_config_in_read_only_dir_uses_defaults(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "missing" / "bet_config.json"
            with mock.patch.object(Path, "write_text", side_effect=PermissionError("read-only")):
                config, created = bet_nba_analyst.load_or_create_config(path)
            self.assertTrue(created)
            self.assertEqual(config["min_recent_games"], bet_nba_analyst.DEFAULT_CONFIG["min_recent_games"])
            self.assertTrue(config["conservative"])

    def test_invalid_config_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "bet_config.json"
            path.write_text("{esto no es json", encoding="utf-8")
            config, created = bet_nba_analyst.load_or_create_config(path)
            self.assertFalse(created)
            self.assertEqual(path.read_text(encoding="utf-8"), "{esto no es json")
            self.assertTrue(config["conservative"])
            self.assertEqual(bet_nba_analyst.config_file_status(path), "invalid")

    def test_partial_config_merges_defaults(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "bet_config.json"
            path.write_text(json.dumps({"min_recent_games": 3}), encoding="utf-8")
            config, created = bet_nba_analyst.load_or_create_config(path)
            self.assertFalse(created)
            self.assertEqual(config["min_recent_games"], 3)
            self.assertTrue(config["require_known_availability"])
            self.assertIn("PTS", config["markets"])


class EvaluatePlayersTests(unittest.TestCase):
    def test_all_players_are_logged_with_exclusion_reasons(self):
        data = {
            "games": [
                {
                    "game_id": "g1",
                    "away": {"name": "Lakers", "abbreviation": "LAL"},
                    "home": {"name": "Celtics", "abbreviation": "BOS"},
                    "status": "scheduled",
                }
            ],
            "players": [
                eligible_player(1, "A"),
                eligible_player(2, "B", plays_today=False, availability={"status": "Available", "available": True}),
                eligible_player(3, "C", status="Out"),
                eligible_player(4, "D", status="Day-To-Day"),
            ],
        }
        result = bet_nba_analyst.evaluate_players(data, bet_nba_analyst.DEFAULT_CONFIG)
        self.assertEqual(len(result["evaluated"]), 4)
        self.assertEqual(len(result["candidates"]), 1)
        reasons = {item["name"]: item["exclusion_reason"] for item in result["evaluated"]}
        self.assertIsNone(reasons["A"])
        self.assertEqual(reasons["B"], "sin partido hoy")
        self.assertEqual(reasons["C"], "no disponible por estado de lesión/suspensión")
        self.assertEqual(reasons["D"], "estado de disponibilidad no conservador")
        self.assertEqual(result["game_summary"][0]["players"], 4)
        self.assertEqual(result["game_summary"][0]["evaluated"], 4)
        self.assertEqual(result["game_summary"][0]["eligible"], 1)

    def test_unknown_without_track_record_is_not_eligible(self):
        data = {
            "games": [{"game_id": "g1"}],
            "players": [
                eligible_player(
                    1,
                    "NoReport",
                    status="Unknown",
                    availability={"status": "Unknown", "available": False},
                    last_15_games=recent_games(played=4, starts=0),
                ),
                eligible_player(2, "Questionable", status="Questionable"),
                eligible_player(3, "Available", status="Available"),
            ],
        }
        result = bet_nba_analyst.evaluate_players(data, bet_nba_analyst.DEFAULT_CONFIG)
        reasons = {item["name"]: item["exclusion_reason"] for item in result["evaluated"]}
        self.assertEqual(
            reasons["NoReport"],
            "disponibilidad desconocida (sin reporte): muestra reciente insuficiente",
        )
        self.assertEqual(reasons["Questionable"], "estado de disponibilidad no conservador")
        self.assertIsNone(reasons["Available"])
        self.assertEqual([candidate["name"] for candidate in result["candidates"]], ["Available"])

    def test_unknown_verified_conservatively_does_not_become_available(self):
        data = {
            "games": [{"game_id": "g1"}],
            "players": [
                eligible_player(
                    1,
                    "StarterNoReport",
                    status="Unknown",
                    availability={"status": "Unknown", "available": False},
                    last_15_games=recent_games(played=10, starts=10),
                ),
                eligible_player(
                    2,
                    "SixthManNoReport",
                    status="Unknown",
                    availability={"status": "Unknown", "available": False},
                    last_15_games=recent_games(played=10, starts=1),
                ),
            ],
        }
        result = bet_nba_analyst.evaluate_players(data, bet_nba_analyst.DEFAULT_CONFIG)
        reasons = {item["name"]: item for item in result["evaluated"]}
        self.assertIsNone(reasons["StarterNoReport"]["exclusion_reason"])
        self.assertEqual(reasons["StarterNoReport"]["availability_basis"], "unknown_verificado_por_uso_reciente")
        self.assertIs(reasons["StarterNoReport"]["availability_available"], False)
        self.assertIn("disputó 10/10", reasons["StarterNoReport"]["availability_note"])
        self.assertEqual(
            reasons["SixthManNoReport"]["exclusion_reason"],
            "disponibilidad desconocida (sin reporte): titularidad reciente insuficiente",
        )
        self.assertIn("titular en 1/10", reasons["SixthManNoReport"]["availability_note"])
        names = [candidate["name"] for candidate in result["candidates"]]
        self.assertEqual(names, ["StarterNoReport"])
        candidate = result["candidates"][0]
        self.assertEqual(candidate["availability_basis"], "unknown_verificado_por_uso_reciente")
        self.assertEqual(candidate["availability"]["status"], "Unknown")
        # Separación oficial/pendiente: Unknown verificado nunca es pick oficial.
        self.assertEqual(candidate["availability_status"], "unknown")
        self.assertEqual(candidate["candidate_status"], "pending_verification")
        self.assertFalse(candidate["pick_official"])
        self.assertFalse(candidate["bet_recommendation"])
        self.assertTrue(candidate["verification_required"])
        self.assertIn("estado Unknown", candidate["verification_reason"])
        self.assertEqual(result["candidates_pending_verification"], [candidate])
        self.assertEqual(result["candidates_confirmed"], [])
        self.assertEqual(result["candidate_summary"]["official_picks"], 0)
        self.assertEqual(result["candidate_summary"]["pending_verification"], 1)

    def test_confirmed_candidate_is_official_pick(self):
        data = {
            "games": [{"game_id": "g1"}],
            "players": [
                eligible_player(1, "Available", status="Available"),
                eligible_player(
                    2,
                    "StarterNoReport",
                    status="Unknown",
                    availability={"status": "Unknown", "available": False},
                    last_15_games=recent_games(played=10, starts=10),
                ),
            ],
        }
        result = bet_nba_analyst.evaluate_players(data, bet_nba_analyst.DEFAULT_CONFIG)
        self.assertEqual(result["candidate_summary"], {
            "total": 2,
            "confirmed": 1,
            "pending_verification": 1,
            "official_picks": 1,
            "recommendable_bets": 1,
        })
        confirmed = result["candidates_confirmed"][0]
        self.assertEqual(confirmed["name"], "Available")
        self.assertEqual(confirmed["candidate_status"], "confirmed")
        self.assertTrue(confirmed["pick_official"])
        self.assertTrue(confirmed["bet_recommendation"])
        self.assertFalse(confirmed["verification_required"])
        self.assertIsNone(confirmed["verification_reason"])
        pending = result["candidates_pending_verification"][0]
        self.assertEqual(pending["name"], "StarterNoReport")
        self.assertEqual(pending["candidate_status"], "pending_verification")
        self.assertEqual(pending["availability_status"], "unknown")
        self.assertNotEqual(pending["availability_status"], "available")

    def test_source_conflict_keeps_unknown_and_excludes_pick(self):
        data = {
            "games": [{"game_id": "g1"}],
            "players": [
                eligible_player(
                    1,
                    "ConflictPlayer",
                    status="Unknown",
                    availability={
                        "status": "Unknown",
                        "available": False,
                        "availability_status": "Unknown",
                        "available_confirmed": False,
                        "pick_eligible": False,
                        "conflict": True,
                        "conflict_reason": "nba_official=Available | espn=Out",
                        "sources": [
                            {"source": "espn", "status": "Out"},
                            {"source": "nba_official", "status": "Available"},
                        ],
                    },
                    last_15_games=recent_games(played=10, starts=10),
                ),
            ],
        }
        result = bet_nba_analyst.evaluate_players(data, bet_nba_analyst.DEFAULT_CONFIG)
        self.assertEqual(result["candidates"], [])
        item = result["evaluated"][0]
        self.assertFalse(item["eligible"])
        self.assertEqual(item["exclusion_reason"], "conflicto de fuentes de disponibilidad")
        self.assertEqual(item["availability_basis"], "conflicto")
        self.assertTrue(item["source_conflict"])
        self.assertIn("nba_official=Available", item["availability_note"])
        self.assertEqual(result["candidate_summary"]["official_picks"], 0)

    def test_conflict_reason_is_not_overwritten_by_stats_exclusion(self):
        data = {
            "games": [{"game_id": "g1"}],
            "players": [
                eligible_player(
                    1,
                    "Hepburn",
                    status="Day-To-Day",
                    season=None,
                    last_5=None,
                    last_10=None,
                    last_15=None,
                    last_15_games=[],
                    availability={
                        "status": "Day-To-Day",
                        "available": False,
                        "availability_status": "Unknown",
                        "available_confirmed": False,
                        "pick_eligible": False,
                        "conflict": True,
                        "conflict_reason": "espn=Day-To-Day | nba_official=Available",
                        "sources": [
                            {"source": "espn", "status": "Day-To-Day"},
                            {"source": "nba_official", "status": "Available"},
                        ],
                    },
                ),
            ],
        }
        result = bet_nba_analyst.evaluate_players(data, bet_nba_analyst.DEFAULT_CONFIG)
        item = result["evaluated"][0]
        self.assertFalse(item["eligible"])
        self.assertEqual(item["exclusion_reason"], "conflicto de fuentes de disponibilidad")
        self.assertEqual(item["availability_basis"], "conflicto")
        self.assertEqual(result["candidates"], [])

    def test_official_available_confirms_official_pick(self):
        data = {
            "games": [{"game_id": "g1"}],
            "players": [
                eligible_player(
                    1,
                    "Alex Sarr",
                    status="Available",
                    availability={
                        "status": "Available",
                        "available": True,
                        "availability_status": "Available",
                        "available_confirmed": True,
                        "pick_eligible": True,
                        "conflict": False,
                        "sources": [
                            {"source": "espn", "status": "Unknown"},
                            {"source": "nba_official", "status": "Available"},
                        ],
                    },
                ),
            ],
        }
        result = bet_nba_analyst.evaluate_players(data, bet_nba_analyst.DEFAULT_CONFIG)
        self.assertEqual(len(result["candidates_confirmed"]), 1)
        candidate = result["candidates"][0]
        self.assertEqual(candidate["candidate_status"], "confirmed")
        self.assertTrue(candidate["pick_official"])
        self.assertTrue(candidate["bet_recommendation"])
        self.assertEqual(candidate["availability_basis"], "official")
        self.assertEqual(candidate["availability_status"], "available")
        self.assertEqual(result["candidate_summary"]["official_picks"], 1)

    def test_combined_unknown_verified_stays_pending(self):
        data = {
            "games": [{"game_id": "g1"}],
            "players": [
                eligible_player(
                    1,
                    "UnknownVerified",
                    status="Unknown",
                    availability={
                        "status": "Unknown",
                        "available": False,
                        "availability_status": "Unknown",
                        "available_confirmed": False,
                        "pick_eligible": False,
                        "conflict": False,
                    },
                    last_15_games=recent_games(played=10, starts=10),
                ),
            ],
        }
        result = bet_nba_analyst.evaluate_players(data, bet_nba_analyst.DEFAULT_CONFIG)
        self.assertEqual(result["candidate_summary"]["official_picks"], 0)
        candidate = result["candidates"][0]
        self.assertEqual(candidate["candidate_status"], "pending_verification")
        self.assertFalse(candidate["pick_official"])
        self.assertFalse(candidate["bet_recommendation"])
        self.assertEqual(candidate["availability_status"], "unknown")

    def test_verified_unknown_can_be_disabled(self):
        config = {**bet_nba_analyst.DEFAULT_CONFIG, "allow_verified_unknown": False}
        data = {
            "games": [{"game_id": "g1"}],
            "players": [
                eligible_player(
                    1,
                    "StarterNoReport",
                    status="Unknown",
                    availability={"status": "Unknown", "available": False},
                    last_15_games=recent_games(played=10, starts=10),
                )
            ],
        }
        result = bet_nba_analyst.evaluate_players(data, config)
        self.assertEqual(result["candidates"], [])
        self.assertEqual(result["evaluated"][0]["exclusion_reason"], "disponibilidad desconocida (sin reporte)")

    def test_uncertain_and_missing_stats_are_excluded(self):
        data = {
            "games": [{"game_id": "g1"}],
            "players": [
                eligible_player(1, "Questionable", status="Questionable"),
                eligible_player(2, "NoStats", season=None, last_5=None, last_10=None, last_15=None),
                eligible_player(3, "ShortSample", last_15_games=[{}] * 2),
            ],
        }
        result = bet_nba_analyst.evaluate_players(data, bet_nba_analyst.DEFAULT_CONFIG)
        self.assertEqual(result["candidates"], [])
        reasons = {item["name"]: item["exclusion_reason"] for item in result["evaluated"]}
        self.assertEqual(reasons["Questionable"], "estado de disponibilidad no conservador")
        self.assertEqual(reasons["NoStats"], "sin estadísticas de temporada")
        self.assertEqual(reasons["ShortSample"], "muestra insuficiente de partidos recientes")

    def test_all_games_and_players_are_covered_without_odds(self):
        games = [
            {"game_id": f"g{index}", "away": {"name": f"Away {index}"}, "home": {"name": f"Home {index}"}}
            for index in range(4)
        ]
        players = [
            eligible_player(
                game_id=f"g{index}",
                player_id=index * 2 + side,
                name=f"Player {index}-{side}",
                team={"name": f"Away {index}" if side == 0 else f"Home {index}", "abbreviation": "T"},
            )
            for index in range(4)
            for side in range(2)
        ]
        result = bet_nba_analyst.evaluate_players({"games": games, "players": players}, bet_nba_analyst.DEFAULT_CONFIG)
        self.assertEqual(len(result["games"]), 4)
        self.assertEqual(len(result["evaluated"]), 8)
        self.assertEqual(len(result["candidates"]), 8)
        self.assertTrue(all(candidate["odds"] is None for candidate in result["candidates"]))
        self.assertEqual(sum(game["eligible"] for game in result["game_summary"]), 8)


class PropLineTests(EnvMixin, unittest.TestCase):
    def _client(self, **overrides):
        odds = {
            "e1": {
                "away_team": "Los Angeles Lakers",
                "home_team": "Boston Celtics",
                "bookmakers": [
                    {
                        "key": "book",
                        "markets": [
                            {
                                "key": "player_points",
                                "last_update": "2027-01-01T00:00:00Z",
                                "outcomes": [
                                    {
                                        "description": "LeBron James",
                                        "player_id": "1",
                                        "player_team": "Los Angeles Lakers",
                                        "point": 24.5,
                                        "name": "Over",
                                        "price": -110,
                                    },
                                    {
                                        "description": "LeBron James",
                                        "player_id": "1",
                                        "player_team": "Los Angeles Lakers",
                                        "point": 24.5,
                                        "name": "Under",
                                        "price": -110,
                                    },
                                ],
                            },
                            {
                                "key": "player_points_rebounds_assists",
                                "last_update": "2027-01-01T00:00:00Z",
                                "outcomes": [
                                    {
                                        "description": "LeBron James",
                                        "player_id": "1",
                                        "player_team": "Los Angeles Lakers",
                                        "point": 40.5,
                                        "name": "Over",
                                        "price": +100,
                                    }
                                ],
                            },
                            {
                                "key": "player_points_assists",
                                "last_update": "2027-01-01T00:00:00Z",
                                "outcomes": [
                                    {
                                        "description": "LeBron James",
                                        "player_id": "1",
                                        "player_team": "Los Angeles Lakers",
                                        "point": 30.5,
                                        "name": "Over",
                                        "price": -105,
                                    }
                                ],
                            },
                        ],
                    }
                ],
            }
        }
        return FakePropLineClient(
            events=[{"id": "e1", "away_team": "Los Angeles Lakers", "home_team": "Boston Celtics"}],
            odds=odds,
        )

    def test_attach_odds_matches_prefixed_player_id(self):
        result = {
            "games": [
                {
                    "game_id": "g1",
                    "away": {"name": "Los Angeles Lakers", "abbreviation": "LAL"},
                    "home": {"name": "Boston Celtics", "abbreviation": "BOS"},
                }
            ],
            "candidates": [
                {
                    "player_id": 1,
                    "name": "LeBron James",
                    "team": "LAL",
                    "opponent": "BOS",
                    "game_id": "g1",
                    "odds": None,
                }
            ],
        }
        odds = {
            "e1": {
                "away_team": "Los Angeles Lakers",
                "home_team": "Boston Celtics",
                "bookmakers": [
                    {
                        "key": "book",
                        "markets": [
                            {
                                "key": "player_points",
                                "outcomes": [
                                    {
                                        "description": "LeBron James",
                                        "player_id": "nba:1",
                                        "player_team": "Los Angeles Lakers",
                                        "point": 24.5,
                                        "name": "Over",
                                        "price": -110,
                                    }
                                ],
                            }
                        ],
                    }
                ],
            }
        }
        client = FakePropLineClient(
            events=[{"id": "e1", "away_team": "Los Angeles Lakers", "home_team": "Boston Celtics"}],
            odds=odds,
        )
        warnings = bet_nba_analyst.attach_prop_line_odds(result, bet_nba_analyst.DEFAULT_CONFIG, client)
        self.assertEqual(warnings, [])
        self.assertEqual(result["candidates"][0]["odds_status"], "ok")
        self.assertIn("PTS", result["candidates"][0]["odds"])

    def test_attach_odds_crosses_game_player_and_market(self):
        result = {
            "games": [
                {
                    "game_id": "g1",
                    "away": {"name": "Los Angeles Lakers", "abbreviation": "LAL"},
                    "home": {"name": "Boston Celtics", "abbreviation": "BOS"},
                },
                {
                    "game_id": "g2",
                    "away": {"name": "Miami Heat", "abbreviation": "MIA"},
                    "home": {"name": "New York Knicks", "abbreviation": "NYK"},
                },
            ],
            "candidates": [
                {
                    "player_id": "1",
                    "name": "LeBron James",
                    "team": "LAL",
                    "opponent": "BOS",
                    "game_id": "g1",
                    "odds": None,
                },
                {
                    "player_id": "2",
                    "name": "Otro Jugador",
                    "team": "LAL",
                    "opponent": "BOS",
                    "game_id": "g1",
                    "odds": None,
                },
                {
                    "player_id": "3",
                    "name": "Jugador Sin Evento",
                    "team": "MIA",
                    "opponent": "NYK",
                    "game_id": "g2",
                    "odds": None,
                },
            ],
        }
        client = self._client()
        warnings = bet_nba_analyst.attach_prop_line_odds(result, bet_nba_analyst.DEFAULT_CONFIG, client)
        self.assertEqual(warnings, [])
        first = result["candidates"][0]
        self.assertEqual(first["odds_status"], "ok")
        self.assertIn("PTS", first["odds"])
        self.assertIn("PRA", first["odds"])
        self.assertNotIn("PA", first["odds"])
        self.assertEqual(len(first["odds"]["PTS"]), 2)
        self.assertEqual(first["odds"]["PTS"][0]["line"], 24.5)
        second = result["candidates"][1]
        self.assertIsNone(second["odds"])
        self.assertEqual(second["odds_status"], "jugador sin cuotas en los mercados consultados")
        third = result["candidates"][2]
        self.assertIsNone(third["odds"])
        self.assertEqual(third["odds_status"], "sin evento PropLine para el partido")
        self.assertEqual(client.odds_calls, 1)

    def test_prop_line_failure_does_not_break_candidates(self):
        class BrokenClient:
            def fetch_events(self, timeout=30):
                raise RuntimeError("down")

        result = {"games": [], "candidates": [{"name": "X", "game_id": "g1", "odds": None}]}
        warnings = bet_nba_analyst.attach_prop_line_odds(result, bet_nba_analyst.DEFAULT_CONFIG, BrokenClient())
        self.assertTrue(warnings[0].startswith("PropLine no disponible"))
        self.assertIsNone(result["candidates"][0]["odds"])
        self.assertEqual(result["candidates"][0]["odds_status"], "PropLine no disponible")

    def test_dry_run_does_not_call_propline(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            data_path = root / "public" / "datos.json"
            data_path.parent.mkdir(parents=True)
            data_path.write_text(
                json.dumps(
                    {
                        "date": "2027-01-01",
                        "generated_at_utc": "2027-01-01T00:00:00Z",
                        "games": [{"game_id": "g1"}],
                        "players": [
                            eligible_player(1, "Out", status="Out"),
                            eligible_player(
                                2,
                                "A",
                                status="Unknown",
                                last_15_games=recent_games(played=10, starts=10),
                            ),
                        ],
                    }
                ),
                encoding="utf-8",
            )
            client = self._client()
            payload = bet_nba_analyst.run(root=root, dry_run=True, client=client)
            self.assertEqual(client.event_calls, 0)
            self.assertEqual(client.odds_calls, 0)
            self.assertEqual(payload["candidates"], 1)
            self.assertEqual(payload["evaluated"], 2)
            self.assertEqual(payload["candidates_with_odds"], 0)
            self.assertFalse((root / "reports").exists())


class OutputsTests(EnvMixin, unittest.TestCase):
    def test_write_outputs_does_not_limit_candidates(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            data = {"date": "2027-01-01", "generated_at_utc": "2027-01-01T00:00:00Z", "games": [], "players": []}
            result = bet_nba_analyst.evaluate_players(data, bet_nba_analyst.DEFAULT_CONFIG)
            for index in range(12):
                result["candidates"].append(
                    {
                        "player_id": index,
                        "name": f"Player {index}",
                        "team": "LAL",
                        "opponent": "BOS",
                        "game_id": "g1",
                        "home": True,
                        "season": None,
                        "last_5": None,
                        "last_10": None,
                        "last_15": None,
                        "availability": None,
                        "availability_status": "available",
                        "candidate_status": "confirmed",
                        "pick_official": True,
                        "bet_recommendation": True,
                        "verification_required": False,
                        "verification_reason": None,
                        "odds": None,
                        "odds_status": "ok",
                    }
                )
            paths = bet_nba_analyst.write_outputs(root, data, result, bet_nba_analyst.DEFAULT_CONFIG, [], dry_run=False)
            report = paths["report"].read_text(encoding="utf-8")
            self.assertEqual(report.count("- Player "), 12)
            self.assertTrue(paths["candidates"].exists())
            self.assertTrue((root / "reports" / "history.jsonl").exists())
            saved = json.loads(paths["candidates"].read_text(encoding="utf-8"))
            self.assertEqual(len(saved["candidates"]), 12)

    def test_outputs_follow_history_override_and_include_reasons(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            history = root / "custom" / "history.jsonl"
            data = {
                "date": "2027-01-01",
                "generated_at_utc": "2027-01-01T00:00:00Z",
                "games": [{"game_id": "g1", "away": {"abbreviation": "LAL"}, "home": {"abbreviation": "BOS"}}],
                "players": [
                    eligible_player(1, "A"),
                    eligible_player(2, "B", status="Unknown", last_15_games=recent_games(played=3, starts=0)),
                    eligible_player(3, "C", status="Unknown", last_15_games=recent_games(played=10, starts=10)),
                ],
            }
            data_path = root / "public" / "datos.json"
            data_path.parent.mkdir(parents=True)
            data_path.write_text(json.dumps(data), encoding="utf-8")
            self.set_env(BET_NBA_ANALYST_ROOT=root, BET_HISTORY_PATH=history)
            payload = bet_nba_analyst.run(root=root, dry_run=False, client=FakePropLineClient([], {}))
            self.assertEqual(payload["candidates"], 2)
            self.assertEqual(payload["evaluated"], 3)
            self.assertEqual(payload["outputs"]["history"], str(history))
            self.assertTrue(history.exists())
            report = Path(payload["outputs"]["report"]).read_text(encoding="utf-8")
            self.assertIn("Jugadores evaluados", report)
            self.assertIn("Resumen de exclusiones", report)
            self.assertIn("cuotas sin cuotas (sin datos de PropLine)", report)
            self.assertIn("estado cuotas: sin evento PropLine para el partido", report)
            self.assertIn("no se inventan probabilidades", report)
            self.assertIn("unknown_verificado_por_uso_reciente", report)
            # Secciones separadas: confirmados vs pendientes de verificación.
            self.assertIn("## Candidatos con disponibilidad confirmada (pick oficial)", report)
            self.assertIn("## Candidatos pendientes de verificación (sin recomendación de apuesta)", report)
            self.assertIn("NO RECOMENDAR APUESTA", report)
            self.assertIn("Picks oficiales (solo confirmados): 1", report)
            self.assertIn("Recomendaciones de apuesta: 1", report)
            saved = json.loads(Path(payload["outputs"]["candidates"]).read_text(encoding="utf-8"))
            self.assertEqual(saved["candidate_summary"], {
                "total": 2,
                "confirmed": 1,
                "pending_verification": 1,
                "official_picks": 1,
                "recommendable_bets": 1,
            })
            self.assertEqual([item["name"] for item in saved["candidates_confirmed"]], ["A"])
            self.assertEqual([item["name"] for item in saved["candidates_pending_verification"]], ["C"])
            entry = json.loads(history.read_text(encoding="utf-8").splitlines()[-1])
            self.assertEqual(entry["candidates"], 2)
            self.assertEqual(entry["candidates_confirmed"], 1)
            self.assertEqual(entry["candidates_pending_verification"], 1)
            self.assertEqual(entry["excluded"], 1)

    def test_active_lock_blocks_second_run(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            data_path = root / "public" / "datos.json"
            data_path.parent.mkdir(parents=True)
            data_path.write_text(
                json.dumps({"date": "2027-01-01", "games": [], "players": []}),
                encoding="utf-8",
            )
            lock = bet_nba_analyst.acquire_lock(root)
            try:
                with self.assertRaises(RuntimeError):
                    bet_nba_analyst.run(root=root, dry_run=False, client=FakePropLineClient([], {}))
            finally:
                bet_nba_analyst.release_lock(lock)
            payload = bet_nba_analyst.run(root=root, dry_run=False, client=FakePropLineClient([], {}))
            self.assertEqual(payload["evaluated"], 0)


if __name__ == "__main__":
    unittest.main()
