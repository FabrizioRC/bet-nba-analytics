from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT_DIR / "scripts"))

import ingest_nba_official_injuries as ingest  # noqa: E402
from nba_injury_report import OfficialPlayerRow, OfficialReport  # noqa: E402


def row(name, team, status, reason=None, game_date="2027-01-01", time_et="09:30", matchup="BOS@UTA"):
    return OfficialPlayerRow(
        player_name=name,
        team=team,
        status=status,
        reason=reason,
        game_date=game_date,
        game_time_et=time_et,
        matchup=matchup,
        away_abbr="BOS",
        home_abbr="UTA",
        page=1,
    )


def report(rows, published="2027-01-01T22:00:00+00:00", time_et="17:00"):
    return OfficialReport(
        report_date="2027-01-01",
        report_time_et=time_et,
        report_published_at=published,
        source_url="https://ak-static.cms.nba.com/referee/injury/Injury-Report_2027-01-01_05_00PM.pdf",
        rows=rows,
        not_yet_submitted=[],
        matchups=[],
        warnings=[],
    )


PLAYERS = [
    {"id": "p-sarr", "full_name": "Alex Sarr", "team_id": "t-bos"},
    {"id": "p-other", "full_name": "Not Listed", "team_id": "t-bos"},
]
TEAMS = {"t-bos": {"name": "Boston Celtics", "abbreviation": "BOS"}}


class OfficialIngestTests(unittest.TestCase):
    def test_build_rows_writes_only_listed_players_with_source_and_partido(self) -> None:
        rows, stats = ingest.build_rows(
            report([row("Sarr, Alex", "Boston Celtics", "Available", "Injury/Illness - Thumb")]),
            PLAYERS,
            teams=TEAMS,
            games=[],
            now_utc="2027-01-02T12:00:00+00:00",
            game_day="2027-01-01",
        )
        self.assertEqual(len(rows), 1)
        entry = rows[0]
        self.assertEqual(entry["player_id"], "p-sarr")
        self.assertEqual(entry["source"], "nba_official")
        self.assertEqual(entry["status"], "Available")
        self.assertEqual(entry["snapshot_at"], "2027-01-01T22:00:00+00:00")
        self.assertEqual(entry["source_url"], report([]).source_url)
        payload = entry["raw_payload"]
        self.assertEqual(payload["row"]["matchup"], "BOS@UTA")
        self.assertEqual(payload["row"]["game_date"], "2027-01-01")
        self.assertEqual(payload["row"]["game_time_et"], "09:30")
        self.assertEqual(payload["report"]["report_time_et"], "17:00")
        self.assertEqual(stats["rows"], 1)
        self.assertEqual(stats["por_estado"]["Available"], 1)
        # Jugador no listado no genera fila ni Available.
        self.assertNotIn("Not Listed", [r["player_id"] for r in rows])

    def test_not_listed_player_not_written(self) -> None:
        rows, stats = ingest.build_rows(
            report([row("Sarr, Alex", "Boston Celtics", "Out")]),
            PLAYERS,
            teams=TEAMS,
            now_utc="2027-01-02T12:00:00+00:00",
            game_day="2027-01-01",
        )
        self.assertEqual([r["player_id"] for r in rows], ["p-sarr"])
        self.assertEqual(stats["rows"], 1)

    def test_duplicates_in_same_report_are_deduplicated(self) -> None:
        rows, stats = ingest.build_rows(
            report([
                row("Sarr, Alex", "Boston Celtics", "Available"),
                row("Sarr, Alex", "Boston Celtics", "Available"),
            ]),
            PLAYERS,
            teams=TEAMS,
            now_utc="2027-01-02T12:00:00+00:00",
            game_day="2027-01-01",
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(stats["duplicados_descartados"], 1)

    def test_unknown_status_is_not_written(self) -> None:
        rows, _ = ingest.build_rows(
            report([row("Sarr, Alex", "Boston Celtics", "Bogus")]),
            PLAYERS,
            teams=TEAMS,
            now_utc="2027-01-02T12:00:00+00:00",
            game_day="2027-01-01",
        )
        self.assertEqual(rows, [])

    def test_all_statuses_are_accepted(self) -> None:
        rows, stats = ingest.build_rows(
            report([
                row("Sarr, Alex", "Boston Celtics", "Available"),
            ]),
            PLAYERS,
            teams=TEAMS,
            now_utc="2027-01-02T12:00:00+00:00",
            game_day="2027-01-01",
        )
        self.assertEqual(rows[0]["status"], "Available")
        for status in ("Out", "Questionable", "Probable", "Doubtful"):
            rows, _ = ingest.build_rows(
                report([row("Sarr, Alex", "Boston Celtics", status)]),
                PLAYERS,
                teams=TEAMS,
                now_utc="2027-01-02T12:00:00+00:00",
                game_day="2027-01-01",
            )
            self.assertEqual(rows[0]["status"], status)

    def test_reversed_name_fallback_matches_only_unique_or_team(self) -> None:
        # Catalogo con first/last invertidos: "Yang Hansen" vs reporte "Yang, Hansen".
        players = [{"id": "p-yang", "full_name": "Yang Hansen", "team_id": "t-mem"}]
        teams = {"t-mem": {"name": "Memphis Grizzlies", "abbreviation": "MEM"}}
        rows, stats = ingest.build_rows(
            report([row("Yang, Hansen", "Memphis Grizzlies", "Out", matchup="MEM@DEN")]),
            players,
            teams=teams,
            now_utc="2027-01-02T12:00:00+00:00",
            game_day="2027-01-01",
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["player_id"], "p-yang")
        self.assertEqual(stats["sin_matching"], [])
        self.assertEqual(stats.get("coincidencia_nombre_invertido"), 1)

    def test_reversed_name_uses_team_to_disambiguate(self) -> None:
        # Reporte "Yang, Hansen" (apellido primero) vs catálogo con first/last
        # invertido "Hansen Yang" -> normaliza directo a "hansen yang".
        players = [
            {"id": "p-a", "full_name": "Hansen Yang", "team_id": "t-mem"},
            {"id": "p-b", "full_name": "Hansen Wang", "team_id": "t-mem"},
        ]
        rows, stats = ingest.build_rows(
            report([row("Yang, Hansen", "Memphis Grizzlies", "Out", matchup="MEM@DEN")]),
            players,
            teams={"t-mem": {"name": "Memphis Grizzlies", "abbreviation": "MEM"}},
            now_utc="2027-01-02T12:00:00+00:00",
            game_day="2027-01-01",
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["player_id"], "p-a")

    def test_upsert_uses_conflict_key_source_included(self) -> None:
        from unittest import mock

        calls = []

        class Table:
            def upsert(self, batch, on_conflict):
                calls.append((batch, on_conflict))
                return self

            def execute(self):
                return mock.Mock(data=[])

        client = mock.Mock()
        client.table.return_value = Table()
        rows, _ = ingest.build_rows(
            report([row("Sarr, Alex", "Boston Celtics", "Out")]),
            PLAYERS,
            teams=TEAMS,
            now_utc="2027-01-02T12:00:00+00:00",
            game_day="2027-01-01",
        )
        upserted, failed = ingest.upsert_rows(client, rows)
        self.assertEqual((upserted, failed), (1, 0))
        self.assertEqual(calls[0][1], "player_id,snapshot_at,source")
        client.table.assert_called_once_with("injury_snapshots")


if __name__ == "__main__":
    unittest.main()
