from __future__ import annotations

import copy
import json
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT_DIR / "scripts"))

from verificar_fuente import check_feed  # noqa: E402

NOW = datetime(2026, 12, 26, 1, 0, tzinfo=timezone.utc)


def good_feed() -> tuple[dict, dict]:
    log = {"game_id": "1", "date": "2026-12-20", "team": "DEN", "opponent": "LAL", "home": True, "points": 10}
    data = {
        "schema_version": "2.1",
        "status": "ok",
        "generated_at_utc": "2026-12-26T00:30:00+00:00",
        "games": [{"game_id": "g"}],
        "players": [
            {"player_id": 1, "name": "Alpha", "team": {"abbreviation": "DEN"}, "last_15_games": [log]},
            {"player_id": 2, "name": "Traspasado", "team": {"abbreviation": "DEN"}, "last_15_games": [dict(log, team="LAC", opponent="MIN")]},
        ],
        "injuries": [
            {
                "name": "Rui",
                "status": "Out",
                "assessment": {"reliability": "confirmado", "note_published_at": "2026-12-25T15:00:00+00:00"},
            }
        ],
    }
    profiles = {"1": {"profile": {"height": "6-7"}}, "2": {"profile": {"height": None}}}
    return data, profiles


def failures(data: dict, profiles: dict, **kwargs) -> list[str]:
    results, _ = check_feed(data, profiles, now=NOW, **kwargs)
    return [name for level, name, _ in results if level == "FALLO"]


class VerificarFuenteTests(unittest.TestCase):
    def test_valid_feed_passes(self) -> None:
        data, profiles = good_feed()
        self.assertEqual(failures(data, profiles), [])

    def test_old_schema_fails(self) -> None:
        data, profiles = good_feed()
        data["schema_version"] = "2.0"
        self.assertIn("schema_version", failures(data, profiles))

    def test_missing_or_low_team_coverage_fails(self) -> None:
        data, profiles = good_feed()
        for player in data["players"]:
            for log in player["last_15_games"]:
                del log["team"]
        names = failures(data, profiles)
        self.assertIn("campo team presente en todo el historial", names)
        self.assertIn("cobertura de team", names)

    def test_team_equal_to_opponent_fails(self) -> None:
        data, profiles = good_feed()
        data["players"][0]["last_15_games"][0]["opponent"] = "DEN"
        self.assertIn("team distinto del rival", failures(data, profiles))

    def test_profile_in_datos_fails(self) -> None:
        data, profiles = good_feed()
        data["players"][0]["profile"] = {"height": "6-7"}
        self.assertIn("profile eliminado de datos.json", failures(data, profiles))

    def test_nan_profile_value_fails(self) -> None:
        data, profiles = good_feed()
        profiles["1"]["profile"]["weight"] = "nan"
        self.assertIn("perfiles sin valores inválidos", failures(data, profiles))

    def test_injury_without_assessment_or_dates_fails(self) -> None:
        data, profiles = good_feed()
        data["injuries"][0]["assessment"]["note_published_at"] = None
        self.assertIn("fecha real de la nota (ESPN raw_payload.date)", failures(data, profiles))
        del data["injuries"][0]["assessment"]
        self.assertIn("toda lesión trae assessment", failures(data, profiles))

    def test_future_note_date_fails(self) -> None:
        data, profiles = good_feed()
        data["injuries"][0]["assessment"]["note_published_at"] = "2026-12-27T00:00:00+00:00"
        self.assertIn("fechas de nota no posteriores a la generación", failures(data, profiles))

    def test_traded_players_are_reported(self) -> None:
        data, profiles = good_feed()
        _, summary = check_feed(data, profiles, now=NOW)
        self.assertEqual(summary["jugadores_con_partidos_de_otro_equipo"], {"Traspasado": ["LAC"]})


REAL = ROOT_DIR / "public" / "datos.json"


@unittest.skipUnless(REAL.exists(), "falta public/datos.json")
class VerificarFuenteRealDataTests(unittest.TestCase):
    def test_verifier_flags_the_currently_published_schema_2_0_source(self) -> None:
        """El JSON real aún no tiene team ni fechas de nota: el verificador debe bloquear el merge."""
        data = json.loads(REAL.read_text(encoding="utf-8"))
        profiles = json.loads((ROOT_DIR / "public" / "jugadores_perfil.json").read_text(encoding="utf-8"))
        if data.get("schema_version") == "2.1":
            self.skipTest("la fuente publicada ya es 2.1")
        names = failures(copy.deepcopy(data), profiles)
        self.assertIn("schema_version", names)
        self.assertIn("cobertura de team", names)
        self.assertIn("toda lesión trae assessment", names)


if __name__ == "__main__":
    unittest.main()
