from __future__ import annotations

import sys
import unittest
import zlib
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT_DIR / "scripts"))

import nba_injury_report as m  # noqa: E402


def make_page(items: list[tuple[float, float, str]]) -> str:
    """Construye un content stream mínimo con los mismos operadores Td/Tj del PDF real.

    Cada texto va en su propio bloque BT/ET con una coordenada absoluta vía Td
    (el cursor se reinicia en cada BT, igual que en el PDF de la NBA).
    """
    lines: list[str] = []
    for x, y, text in items:
        escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        lines.append(f"BT\n1 0 0 1 {x} {y} Tm\n{x} {y} Td ({escaped}) Tj\nET\n")
    return "".join(lines)


def make_pdf_bytes(pages_items: list[list[tuple[float, float, str]]]) -> bytes:
    """PDF mínimo: cada página es un stream FlateDecode con texto y coordenadas."""
    parts = [b"%PDF-1.4\n"]
    for items in pages_items:
        raw = zlib.compress(make_page(items).encode("latin-1"))
        parts.append(b"<< /Length " + str(len(raw)).encode() + b" >>\nstream\n" + raw + b"\nendstream\n")
    parts.append(b"%%EOF\n")
    return b"".join(parts)


HEADER_ITEMS = [
    (28.0, 561.0, "2026-27 Regular Season"),
    (558.0, 561.0, "Page 1 of 1"),
    (667.0, 573.0, "Injury Report: 01/01/27 05:00 PM"),
    (28.0, 540.0, "Injury Report: 01/01/27 05:00 PM"),
    (19.0, 115.0, "Game Date"),
    (115.0, 115.0, "Game Time"),
    (195.0, 115.0, "Matchup"),
    (260.0, 115.0, "Team"),
    (420.0, 115.0, "Player Name"),
    (581.0, 115.0, "Current Status"),
    (662.0, 115.0, "Reason"),
]

# Un partido con dos equipos y los 5 estados + NOT YET SUBMITTED. Las x siguen
# las columnas reales del PDF de la NBA (date=24, time=121, matchup=201,
# team=265, player=426, status=587, reason=667).
PAGE1_ITEMS = HEADER_ITEMS + [
    # Cabecera del partido + primer equipo (San Antonio Spurs).
    (24.0, 136.0, "01/01/2027"),
    (121.0, 136.0, "05:00"),
    (146.0, 136.0, "(ET)"),
    (201.0, 136.0, "SAS@WAS"),
    (265.0, 136.0, "San Antonio Spurs"),
    (426.0, 136.0, "Castle, Stephon"),
    (587.0, 136.0, "Out"),
    (662.0, 136.0, "Injury/Illness - Right Hamstring Strain"),
    # Segundo jugador del mismo equipo (sin repetir fecha/equipo).
    (426.0, 158.0, "Wembanyama, Victor"),
    (587.0, 158.0, "Questionable"),
    (662.0, 158.0, "Injury/Illness - Right Ankle"),
    (426.0, 180.0, "Young, Trae"),
    (587.0, 180.0, "Probable"),
    (426.0, 202.0, "Doubtful Player"),
    (587.0, 202.0, "Doubtful"),
    (662.0, 202.0, "Injury/Illness - Back"),
    (426.0, 224.0, "Sarr, Alex"),
    (587.0, 224.0, "Available"),
    (662.0, 224.0, "Injury/Illness - Right Thumb Sprain"),
    # Segundo equipo (Washington Wizards) en el mismo partido.
    (265.0, 246.0, "Washington Wizards"),
    (426.0, 246.0, "Gill, Anthony"),
    (587.0, 246.0, "Out"),
    (662.0, 246.0, "Not With Team"),
    # Equipo pendiente de reporte.
    (265.0, 268.0, "Los Angeles Lakers"),
    (587.0, 268.0, "Not Yet Submitted"),
]

# Página 2: partido de otro día con hora y sin contexto repetido.
PAGE2_ITEMS = [
    (558.0, 561.0, "Page 2 of 1"),
    (24.0, 490.0, "01/02/2027"),
    (121.0, 490.0, "07:30"),
    (146.0, 490.0, "(ET)"),
    (201.0, 490.0, "LAC@TOR"),
    (265.0, 490.0, "LA Clippers"),
    (426.0, 490.0, "Leonard, Kawhi"),
    (587.0, 490.0, "Available"),
    (426.0, 512.0, "Quickley, Immanuel"),
    (587.0, 512.0, "Available"),
    (662.0, 512.0, "Injury/Illness - Right Finger Sprain"),
]


class ParseReportTests(unittest.TestCase):
    def setUp(self) -> None:
        pdf = make_pdf_bytes([PAGE1_ITEMS, PAGE2_ITEMS])
        self.report = m.parse_pdf(pdf, source_url="https://example.test/report.pdf")

    def test_header_date_and_time(self) -> None:
        self.assertEqual(self.report.report_date, "2027-01-01")
        self.assertEqual(self.report.report_time_et, "17:00")
        self.assertEqual(self.report.report_published_at, "2027-01-01T22:00:00+00:00")

    def test_all_statuses_parsed(self) -> None:
        statuses = {row.player_name: row.status for row in self.report.rows}
        self.assertEqual(statuses["Castle, Stephon"], "Out")
        self.assertEqual(statuses["Wembanyama, Victor"], "Questionable")
        self.assertEqual(statuses["Young, Trae"], "Probable")
        self.assertEqual(statuses["Doubtful Player"], "Doubtful")
        self.assertEqual(statuses["Sarr, Alex"], "Available")
        self.assertEqual(statuses["Gill, Anthony"], "Out")
        self.assertEqual(statuses["Leonard, Kawhi"], "Available")

    def test_not_yet_submitted_is_not_a_player_status(self) -> None:
        self.assertTrue(any(item["team"] == "Los Angeles Lakers" for item in self.report.not_yet_submitted))
        self.assertFalse(any(row.player_name == "Not Yet Submitted" for row in self.report.rows))
        self.assertFalse(any(row.status == "Not Yet Submitted" for row in self.report.rows))

    def test_context_carries_team_and_matchup_across_rows(self) -> None:
        by_name = {row.player_name: row for row in self.report.rows}
        self.assertEqual(by_name["Castle, Stephon"].matchup, "SAS@WAS")
        self.assertEqual(by_name["Castle, Stephon"].game_date, "2027-01-01")
        self.assertEqual(by_name["Castle, Stephon"].game_time_et, "05:00")
        # El equipo se conserva para la segunda fila del mismo bloque.
        self.assertEqual(by_name["Wembanyama, Victor"].team, "San Antonio Spurs")
        self.assertEqual(by_name["Gill, Anthony"].team, "Washington Wizards")
        self.assertEqual(by_name["Quickley, Immanuel"].matchup, "LAC@TOR")
        self.assertEqual(by_name["Quickley, Immanuel"].team, "LA Clippers")

    def test_reason_is_captured(self) -> None:
        by_name = {row.player_name: row for row in self.report.rows}
        self.assertEqual(by_name["Castle, Stephon"].reason, "Injury/Illness - Right Hamstring Strain")
        self.assertEqual(by_name["Gill, Anthony"].reason, "Not With Team")
        self.assertIsNone(by_name["Young, Trae"].reason)
        self.assertEqual(by_name["Doubtful Player"].reason, "Injury/Illness - Back")

    def test_players_not_listed_are_not_present(self) -> None:
        names = {m.normalize_player_name(row.player_name) for row in self.report.rows}
        self.assertNotIn("lebron james", names)

    def test_normalize_player_name(self) -> None:
        self.assertEqual(m.normalize_player_name("Castle, Stephon"), "stephon castle")
        self.assertEqual(m.normalize_player_name("Jokić, Nikola"), "nikola jokic")
        self.assertEqual(m.normalize_player_name("Shai Gilgeous-Alexander"), "shai gilgeous alexander")

    def test_unknown_status_is_not_invented(self) -> None:
        pdf = make_pdf_bytes([
            HEADER_ITEMS
            + [
                (19.0, 136.0, "01/01/2027"),
                (115.0, 136.0, "05:00 (ET)"),
                (195.0, 136.0, "SAS@WAS"),
                (205.0, 136.0, "San Antonio Spurs"),
                (420.0, 136.0, "Mystery Player"),
                (581.0, 136.0, "Bogus"),
            ]
        ])
        report = m.parse_pdf(pdf)
        self.assertEqual(report.rows, [])
        self.assertTrue(any("fila_sin_estado_reconocible" in warning for warning in report.warnings))

    def test_report_url_uses_underscore_in_slot(self) -> None:
        self.assertEqual(
            m.report_url("2027-01-01", "05:00PM"),
            "https://ak-static.cms.nba.com/referee/injury/Injury-Report_2027-01-01_05_00PM.pdf",
        )
        self.assertEqual(
            m.report_url("2027-01-01", "05_00PM"),
            "https://ak-static.cms.nba.com/referee/injury/Injury-Report_2027-01-01_05_00PM.pdf",
        )


class SelectReportTests(unittest.TestCase):
    def _report(self, published: str, slot: str) -> m.OfficialReport:
        report = m.OfficialReport(
            report_date="2027-01-01",
            report_time_et=slot,
            report_published_at=published,
            source_url=f"https://example.test/{slot}.pdf",
        )
        report.report_slot = slot  # type: ignore[attr-defined]
        return report

    def test_select_report_for_game_ignores_reports_after_start(self) -> None:
        reports = [
            self._report("2027-01-01T22:00:00+00:00", "05:00PM"),
            self._report("2027-01-02T01:00:00+00:00", "08:00PM"),
        ]
        chosen = m.select_report_for_game(reports, game_start_utc="2027-01-02T00:30:00+00:00", game_day="2027-01-01")
        self.assertIsNotNone(chosen)
        self.assertEqual(chosen.report_time_et, "05:00PM")  # type: ignore[union-attr]

    def test_select_report_for_game_none_when_all_after_start(self) -> None:
        reports = [self._report("2027-01-02T01:00:00+00:00", "08:00PM")]
        chosen = m.select_report_for_game(reports, game_start_utc="2027-01-02T00:30:00+00:00", game_day="2027-01-01")
        self.assertIsNone(chosen)

    def test_select_report_for_game_picks_latest_without_start(self) -> None:
        reports = [
            self._report("2027-01-01T22:00:00+00:00", "05:00PM"),
            self._report("2027-01-02T01:00:00+00:00", "08:00PM"),
        ]
        chosen = m.select_report_for_game(reports)
        self.assertEqual(chosen.report_time_et, "08:00PM")  # type: ignore[union-attr]

    def test_select_report_for_game_filters_day(self) -> None:
        reports = [
            self._report("2027-01-01T22:00:00+00:00", "05:00PM"),
        ]
        chosen = m.select_report_for_game(reports, game_day="2027-01-02")
        self.assertIsNone(chosen)


if __name__ == "__main__":
    unittest.main()
