from __future__ import annotations

import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = ROOT_DIR / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import ingest_injury_snapshots as m  # noqa: E402


def report(rows: list[dict], timestamp: str = "2026-12-30T02:58:50+00:00") -> dict:
    return {"timestamp": timestamp, "injuries": [{"displayName": "Detroit Pistons", "injuries": rows}]}


def injury(
    name: str,
    status: str,
    short_comment: str | None,
    date: str | None = "2026-12-29T20:49:00Z",
    fantasy: str | None = "GTD",
    injury_type: str | None = "Hamstring",
    return_date: str | None = "2026-12-30",
    links: list | None = None,
) -> dict:
    details: dict = {}
    if fantasy:
        details["fantasyStatus"] = {"abbreviation": fantasy, "description": fantasy}
    if injury_type:
        details["type"] = injury_type
    if return_date:
        details["returnDate"] = return_date
    payload: dict = {
        "status": status,
        "shortComment": short_comment,
        "details": details,
        "athlete": {
            "displayName": name,
            "links": links or [{"rel": ["playercard"], "href": "https://www.espn.com/nba/player/_/id/1"}],
        },
    }
    if date is not None:
        payload["date"] = date
    return payload


PLAYERS = [
    {"id": "p-duren", "full_name": "Jalen Duren", "team_id": "t-det"},
    {"id": "p-unreported", "full_name": "Cade Unreported", "team_id": "t-det"},
]


class UnreportedPlayerTests(unittest.TestCase):
    def test_player_without_report_is_unknown_and_not_available(self) -> None:
        rows, stats = m.build_rows(
            report([injury("Jalen Duren", "Out", "Duren (hamstring) is questionable for Wednesday's game against the Pelicans.")]),
            PLAYERS,
            now_utc="2026-12-30T03:00:00+00:00",
            game_day="2026-12-30",
        )
        by_id = {row["player_id"]: row for row in rows}
        unreported = by_id["p-unreported"]
        self.assertEqual(unreported["status"], m.UNREPORTED_STATUS)
        self.assertNotEqual(unreported["status"], "Available")
        self.assertEqual(unreported["designation"], "Unknown")
        self.assertIsNone(unreported["reason"])
        self.assertIsNone(unreported["source_url"])
        self.assertFalse(unreported["raw_payload"]["derived"]["reported"])
        self.assertEqual(stats["unreported"], 1)
        self.assertEqual(stats["reported"], 1)

    def test_reported_player_flag_is_true(self) -> None:
        rows, _ = m.build_rows(
            report([injury("Jalen Duren", "Out", "Duren is questionable", date="2026-12-29T20:49:00Z")]),
            PLAYERS,
            now_utc="2026-12-30T03:00:00+00:00",
            game_day="2026-12-30",
        )
        duren = next(r for r in rows if r["player_id"] == "p-duren")
        self.assertTrue(duren["raw_payload"]["derived"]["reported"])
        self.assertIsNotNone(duren["source_url"])


class DesignationDerivationTests(unittest.TestCase):
    def test_duren_out_gtd_questionable_keeps_status_and_derives_questionable(self) -> None:
        # Caso real Jalen Duren: status ESPN=Out, fantasyStatus=GTD, texto questionable.
        self.assertEqual(
            m.derive_designation(
                "Out",
                "Duren (hamstring) is questionable for Wednesday's game against the Pelicans.",
                "GTD",
            ),
            "Questionable",
        )
        rows, _ = m.build_rows(
            report([injury("Jalen Duren", "Out", "Duren (hamstring) is questionable for Wednesday's game against the Pelicans.")]),
            PLAYERS,
            now_utc="2026-12-30T03:00:00+00:00",
            game_day="2026-12-30",
        )
        duren = next(r for r in rows if r["player_id"] == "p-duren")
        self.assertEqual(duren["status"], "Out")  # original intacto
        self.assertEqual(duren["designation"], "Questionable")
        derived = duren["raw_payload"]["derived"]
        self.assertEqual(derived["fantasy_status"], "GTD")
        self.assertEqual(derived["injury_type"], "Hamstring")
        self.assertEqual(derived["return_date"], "2026-12-30")
        self.assertEqual(derived["note_published_at"], "2026-12-29T20:49:00Z")
        # raw_payload conserva la fila ESPN original.
        self.assertEqual(duren["raw_payload"]["status"], "Out")

    def test_day_to_day_with_probable_text(self) -> None:
        self.assertEqual(
            m.derive_designation("Day-To-Day", "Smith is probable for Wednesday's game", "GTD"),
            "Probable",
        )

    def test_out_with_fantasy_out(self) -> None:
        self.assertEqual(m.derive_designation("Out", "Smith (knee) has been ruled out", "OUT"), "Out")

    def test_doubtful_detected(self) -> None:
        self.assertEqual(m.derive_designation("Day-To-Day", "Smith is doubtful for Wednesday", "GTD"), "Doubtful")
        self.assertEqual(m.derive_designation("Out", "Smith (knee) is doubtful", "GTD"), "Doubtful")

    def test_day_to_day_without_text_stays_day_to_day(self) -> None:
        self.assertEqual(m.derive_designation("Day-To-Day", "", "GTD"), "Day-To-Day")

    def test_out_without_text_stays_out(self) -> None:
        self.assertEqual(m.derive_designation("Out", "", "OUT"), "Out")

    def test_questionable_text_only(self) -> None:
        self.assertEqual(
            m.derive_designation("Day-To-Day", "Carter is questionable for Wednesday", "GTD"),
            "Questionable",
        )

    def test_no_evidence_is_unknown(self) -> None:
        self.assertEqual(m.derive_designation("Something-Else", None, None), "Unknown")

    def test_available_only_with_explicit_signal(self) -> None:
        self.assertEqual(m.derive_designation("Available", None, None), "Available")
        self.assertEqual(m.derive_designation("Active", None, None), "Available")


class FreshnessTests(unittest.TestCase):
    NOW = "2026-12-30T06:00:00+00:00"
    NOTE = "Smith (knee) has been ruled out for Wednesday's game against the Pelicans."

    def _at(self, days: int) -> str:
        return (datetime.fromisoformat(self.NOW) - timedelta(days=days)).isoformat()

    def test_current_note_is_fresh(self) -> None:
        info = m.assess_row_freshness(
            status="Out", reason=self.NOTE, note_published_at=self._at(0), now_utc=self.NOW, game_day="2026-12-30"
        )
        self.assertEqual(info["freshness"], "vigente")
        self.assertEqual(info["reliability"], "confirmado")
        self.assertAlmostEqual(info["note_age_hours"], 0.0, places=2)

    def test_note_15_days_old_is_stale(self) -> None:
        info = m.assess_row_freshness(
            status="Out", reason=self.NOTE, note_published_at=self._at(15), now_utc=self.NOW, game_day="2026-12-30"
        )
        self.assertEqual(info["freshness"], "desactualizada")
        self.assertEqual(info["reliability"], "desactualizado")

    def test_note_100_days_old_with_long_term_note_is_stale(self) -> None:
        # Nota long-term: "re-evaluated in 3 weeks" con 100 días → fuera del plazo.
        reason = "Smith underwent surgery and will be re-evaluated in approximately three weeks."
        info = m.assess_row_freshness(
            status="Out", reason=reason, note_published_at=self._at(100), now_utc=self.NOW, game_day="2026-12-30"
        )
        self.assertEqual(info["freshness"], "desactualizada")
        self.assertEqual(info["reliability"], "desactualizado")

    def test_note_100_days_old_short_note_is_stale(self) -> None:
        info = m.assess_row_freshness(
            status="Out", reason=self.NOTE, note_published_at=self._at(100), now_utc=self.NOW, game_day="2026-12-30"
        )
        self.assertEqual(info["freshness"], "desactualizada")

    def test_note_mentions_other_day_is_stale(self) -> None:
        info = m.assess_row_freshness(
            status="Out",
            reason="Smith (knee) has been ruled out for Tuesday's game against the Pelicans.",
            note_published_at="2026-12-29T10:00:00+00:00",
            now_utc=self.NOW,
            game_day="2026-12-30",
        )
        self.assertEqual(info["freshness"], "desactualizada")
        self.assertEqual(info["freshness_basis"], "referencia_a_otro_dia")

    def test_no_note_date_is_not_confirmed(self) -> None:
        # Sin note_published_at la fecha de la nota no existe; la regla de
        # feed_quality puede dar vigente si el texto coincide con el día/rival
        # de la jornada, pero nunca "confirmado" con nota sin fecha cuando no
        # hay coincidencia.
        info = m.assess_row_freshness(
            status="Out", reason=self.NOTE, note_published_at=None, now_utc=self.NOW, game_day="2026-12-30"
        )
        self.assertIsNone(info["note_age_hours"])
        # Nota sin fecha y sin referencia a la jornada → no verificable e incierto.
        gentle = "Smith (knee) has been ruled out."
        info2 = m.assess_row_freshness(
            status="Out", reason=gentle, note_published_at=None, now_utc=self.NOW, game_day="2026-12-30"
        )
        self.assertEqual(info2["freshness"], "no_verificable")
        self.assertEqual(info2["reliability"], "incierto")

    def test_build_rows_marks_stale_count(self) -> None:
        old = (datetime.fromisoformat(self.NOW) - timedelta(days=15)).isoformat().replace("+00:00", "Z")
        rows, stats = m.build_rows(
            report([
                injury("Jalen Duren", "Out", "Duren (hamstring) has been ruled out for Wednesday's game.", date=old),
            ]),
            PLAYERS,
            now_utc=self.NOW,
            game_day="2026-12-30",
        )
        duren = next(r for r in rows if r["player_id"] == "p-duren")
        self.assertEqual(duren["raw_payload"]["derived"]["freshness"], "desactualizada")
        self.assertEqual(stats["stale"], 1)


class PersistenceIntegrityTests(unittest.TestCase):
    def test_no_duplicates_in_build_rows(self) -> None:
        rows, _ = m.build_rows(
            report([injury("Jalen Duren", "Out", "Duren is questionable", date="2026-12-29T20:49:00Z")]),
            PLAYERS,
        )
        keys = [(r["player_id"], r["snapshot_at"], r["source"]) for r in rows]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertEqual(len(rows), len(PLAYERS))

    def test_upsert_uses_conflict_key_and_never_deletes_history(self) -> None:
        calls: list[tuple] = []

        class Table:
            def upsert(self, batch, on_conflict):
                calls.append((batch, on_conflict))
                return self

            def execute(self):
                return mock.Mock(data=[])

        client = mock.Mock()
        client.table.return_value = Table()
        rows, _ = m.build_rows(
            report([injury("Jalen Duren", "Out", "Duren is questionable")]),
            PLAYERS,
        )
        upserted, failed = m.upsert_rows(client, rows)
        self.assertEqual((upserted, failed), (len(rows), 0))
        self.assertEqual(calls[0][1], "player_id,snapshot_at,source")
        # No hay DELETE ni UPDATE destructivo: solo upsert por snapshot.
        client.table.assert_called_once_with("injury_snapshots")

    def test_extract_keeps_raw_payload_and_derived_metadata(self) -> None:
        payload = injury(
            "Jalen Duren", "Out", "Duren (hamstring) is questionable",
            date="2026-12-29T20:49:00Z", fantasy="GTD", injury_type="Hamstring", return_date="2026-12-30",
        )
        extracted = m.extract_injuries(report([payload]))
        self.assertEqual(len(extracted), 1)
        item = extracted[0]
        self.assertEqual(item["raw_payload"], payload)
        self.assertEqual(item["fantasy_status"], "GTD")
        self.assertEqual(item["injury_type"], "Hamstring")
        self.assertEqual(item["return_date"], "2026-12-30")
        self.assertEqual(item["note_published_at"], "2026-12-29T20:49:00Z")

    def test_unmatched_report_names_are_reported(self) -> None:
        rows, stats = m.build_rows(
            report([injury("Nobody Here", "Out", "Nobody is out")]),
            PLAYERS,
        )
        self.assertIn("Nobody Here", stats["sin_matching"])
        # Los jugadores activos sin match quedan Unknown, no Available.
        self.assertTrue(all(r["status"] == m.UNREPORTED_STATUS for r in rows))


if __name__ == "__main__":
    unittest.main()