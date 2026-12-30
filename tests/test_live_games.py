from __future__ import annotations

import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = ROOT_DIR / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

from ingest_games import (  # noqa: E402
    LIVE_WINDOW_DAYS_AFTER,
    LIVE_WINDOW_DAYS_BEFORE,
    ScheduleSourceError,
    ScheduleFetchResult,
    build_game_rows,
    live_espn_days,
    source_games,
)


def existing_game(
    external_id: str,
    status: str,
    start_time_utc: str,
    away_external_id: int = 1610612737,
    home_external_id: int = 1610612738,
) -> dict:
    return {
        "id": "uuid-" + external_id,
        "external_id": external_id,
        "start_time_utc": start_time_utc,
        "status": status,
        "away_team_external_id": away_external_id,
        "home_team_external_id": home_external_id,
    }


def espn_event(
    event_id: str,
    date: str,
    status_name: str,
    state: str,
    completed: bool,
    away: tuple[str, str],
    home: tuple[str, str],
) -> dict:
    def competitor(side: str, team: tuple[str, str]) -> dict:
        abbreviation, score = team
        return {
            "homeAway": side,
            "score": score,
            "team": {"abbreviation": abbreviation, "id": "0"},
        }

    return {
        "id": event_id,
        "date": date,
        "competitions": [
            {
                "date": date,
                "competitors": [competitor("home", home), competitor("away", away)],
                "status": {
                    "type": {
                        "name": status_name,
                        "state": state,
                        "completed": completed,
                    }
                },
            }
        ],
    }


class LiveEspnDaysTests(unittest.TestCase):
    def test_live_days_are_recent_et_window_only(self) -> None:
        # 2026-12-30 05:30 UTC = 2026-12-30 00:30 ET.
        now = datetime(2026, 12, 30, 5, 30, tzinfo=timezone.utc)
        days = live_espn_days("2026-27", [], now=now)
        self.assertEqual(days, ["20261229", "20261230", "20261231"])
        # Nunca descarga días lejanos ni reingesta el historial.
        self.assertNotIn("20261215", days)
        self.assertNotIn("20260101", days)

    def test_live_days_include_recent_unfinished_days_but_not_old_ones(self) -> None:
        now = datetime(2026, 12, 30, 5, 30, tzinfo=timezone.utc)
        existing = [
            # En curso de ayer (ET) -> sus días y vecinos.
            existing_game("0022600501", "in_progress", "2026-12-29T23:00:00+00:00"),
            # Programado antiguo -> no se consulta.
            existing_game("0022600002", "scheduled", "2026-12-01T23:00:00+00:00"),
            # Finalizado antiguo -> no se consulta.
            existing_game("0022600003", "finished", "2026-12-05T23:00:00+00:00"),
        ]
        days = live_espn_days("2026-27", existing, now=now)
        # El partido del 29/12 ET cae dentro de la ventana reciente.
        self.assertIn("20261229", days)
        self.assertNotIn("20261201", days)
        self.assertNotIn("20261205", days)

    def test_live_days_handles_utc_day_rollover_for_late_west_games(self) -> None:
        # 2026-12-30 04:00 UTC = 2026-12-29 23:00 ET: un juego del Este del 29
        # con tipoff 23:00 ET ya puede estar en curso.
        now = datetime(2026, 12, 30, 4, 0, tzinfo=timezone.utc)
        days = live_espn_days("2026-27", [], now=now)
        self.assertIn("20261229", days)
        self.assertIn("20261230", days)

    def test_live_days_window_constants_are_reasonable(self) -> None:
        self.assertEqual(LIVE_WINDOW_DAYS_BEFORE, 1)
        self.assertEqual(LIVE_WINDOW_DAYS_AFTER, 1)

    def test_live_days_rejects_invalid_season(self) -> None:
        with self.assertRaises(ValueError):
            live_espn_days("temporada", [])


class LiveSourceTests(unittest.TestCase):
    def test_source_games_live_uses_only_espn(self) -> None:
        existing = [
            existing_game("0022600001", "in_progress", "2026-12-29T23:00:00+00:00"),
        ]
        result = ScheduleFetchResult(games=[{"gameId": "0022600001"}], source="espn")
        with mock.patch("ingest_games.fetch_espn_schedule", return_value=result) as espn:
            with mock.patch("ingest_games.fetch_stats_schedule") as stats:
                with mock.patch("ingest_games.fetch_cdn_schedule") as cdn:
                    fetched = source_games("2026-27", existing, incremental=True, live=True)
        stats.assert_not_called()
        cdn.assert_not_called()
        espn.assert_called_once()
        # `live` implica incremental: pasa los días de la ventana reciente.
        days = espn.call_args.kwargs["days"]
        self.assertIsNotNone(days)
        self.assertLessEqual(len(days), 5)
        self.assertEqual(fetched.source, "espn")

    def test_source_games_live_raises_when_espn_fails_and_does_not_fallback(self) -> None:
        with mock.patch(
            "ingest_games.fetch_espn_schedule",
            side_effect=ScheduleSourceError("ESPN caído"),
        ) as espn:
            with mock.patch("ingest_games.fetch_stats_schedule") as stats:
                with mock.patch("ingest_games.fetch_cdn_schedule") as cdn:
                    with self.assertRaises(ScheduleSourceError):
                        source_games("2026-27", [], live=True)
        espn.assert_called_once()
        stats.assert_not_called()
        cdn.assert_not_called()

    def test_live_refreshes_finished_in_progress_and_scheduled_future(self) -> None:
        """Con la salida de ESPN, el pipeline de ingest_games debe:
        - pasar a `finished` un partido que estaba en curso/en vivo;
        - actualizar marcador y estado de un partido en curso;
        - dejar `scheduled` un partido futuro.
        """
        teams_by_external_id = {
            1610612737: "hawks-uuid",
            1610612738: "celtics-uuid",
            1610612739: "cavs-uuid",
            1610612740: "pels-uuid",
            1610612741: "bulls-uuid",
            1610612742: "mavs-uuid",
        }
        # Escenario 1: partido que había terminado se queda "finished" con su marcador.
        finished = espn_event(
            "401900001", "2026-12-30T01:00Z", "STATUS_FINAL", "post", True,
            ("ATL", "111"), ("BOS", "112"),
        )
        # Escenario 2: en curso, resultado actualizado respecto al run anterior.
        in_progress = espn_event(
            "401900002", "2026-12-30T03:00Z", "STATUS_IN_PROGRESS", "in", False,
            ("CLE", "72"), ("NOP", "85"),
        )
        # Escenario 3: futuro aún programado, sin marcador.
        future = espn_event(
            "401900003", "2026-12-31T00:00Z", "STATUS_SCHEDULED", "pre", False,
            ("CHI", "0"), ("DAL", "0"),
        )
        existing = [
            # El mismo partido que estaba in_progress en Supabase y ahora ESPN ya da final.
            existing_game("0022600462", "in_progress", "2026-12-30T01:00:00+00:00",
                          1610612737, 1610612738),
            existing_game("0022600467", "in_progress", "2026-12-30T03:00:00+00:00",
                          1610612739, 1610612740),
            existing_game("0022600471", "scheduled", "2026-12-31T00:00:00+00:00",
                          1610612741, 1610612742),
        ]
        # Se simula el resultado de fetch_espn_schedule con los external_id
        # conservados de Supabase (comportamiento real de _apply_existing_game_ids).
        from ingest_games import _espn_event_to_source_game, _apply_existing_game_ids

        converted = [
            _espn_event_to_source_game(finished),
            _espn_event_to_source_game(in_progress),
            _espn_event_to_source_game(future),
        ]
        adapted = _apply_existing_game_ids(converted, existing)
        by_event = {
            "0022600462": adapted[0],
            "0022600467": adapted[1],
            "0022600471": adapted[2],
        }
        self.assertEqual(by_event["0022600462"]["gameId"], "0022600462")
        self.assertEqual(by_event["0022600467"]["gameId"], "0022600467")
        self.assertEqual(by_event["0022600471"]["gameId"], "0022600471")

        ingested_at = "2026-12-30T05:30:00+00:00"
        rows, errors, status_counts, skipped = build_game_rows(
            adapted, "2026-27", teams_by_external_id, ingested_at
        )
        self.assertEqual(errors, [])
        self.assertEqual(skipped, [])
        rows_by_id = {row["external_id"]: row for row in rows}

        # Finalizado: estado final y marcador definitivo.
        done = rows_by_id["0022600462"]
        self.assertEqual(done["status"], "finished")
        self.assertEqual((done["away_score"], done["home_score"]), (111, 112))
        # En curso: marcador y estado refrescados.
        live = rows_by_id["0022600467"]
        self.assertEqual(live["status"], "in_progress")
        self.assertEqual((live["away_score"], live["home_score"]), (72, 85))
        # Futuro: sigue programado y sin marcador.
        upcoming = rows_by_id["0022600471"]
        self.assertEqual(upcoming["status"], "scheduled")
        self.assertIsNone(upcoming["away_score"])
        self.assertIsNone(upcoming["home_score"])
        # Marca de sincronización fresca en todas las filas.
        for row in rows:
            self.assertEqual(row["source_updated_at"], ingested_at)
            self.assertEqual(row["updated_at"], ingested_at)
        self.assertEqual(status_counts, {"finished": 1, "in_progress": 1, "scheduled": 1})


class LiveRunIngestionTests(unittest.TestCase):
    """Prueba de integración con mocks del pipeline `run_ingestion(..., live=True)`:
    - finaliza un partido que estaba en curso (estado y marcador nuevos),
    - actualiza un partido en curso (marcador/cambio de estado),
    - mantiene un partido futuro como `scheduled` sin marcador;
    y verifica que el run sólo toca `games` (no players/stats/standings/injuries).
    """

    def test_run_ingestion_live_updates_status_and_only_touches_games(self) -> None:
        from ingest_games import run_ingestion

        teams = {
            1610612737: "hawks",
            1610612738: "celtics",
            1610612739: "cavs",
            1610612740: "pels",
            1610612741: "bulls",
            1610612742: "mavs",
        }
        existing = [
            {
                "id": "g1",
                "external_id": "0022600462",
                "start_time_utc": "2026-12-30T01:00:00+00:00",
                "status": "in_progress",
                "away_team_external_id": 1610612737,
                "home_team_external_id": 1610612738,
            },
            {
                "id": "g2",
                "external_id": "0022600467",
                "start_time_utc": "2026-12-30T03:00:00+00:00",
                "status": "in_progress",
                "away_team_external_id": 1610612739,
                "home_team_external_id": 1610612740,
            },
            {
                "id": "g3",
                "external_id": "0022600471",
                "start_time_utc": "2026-12-31T00:00:00+00:00",
                "status": "scheduled",
                "away_team_external_id": 1610612741,
                "home_team_external_id": 1610612742,
            },
        ]
        # ESPN ya devuelve: el 0462 final, el 0467 en curso y el 0471 aún programado.
        finished = espn_event(
            "401900001", "2026-12-30T01:00Z", "STATUS_FINAL", "post", True,
            ("ATL", "111"), ("BOS", "112"),
        )
        in_progress = espn_event(
            "401900002", "2026-12-30T03:00Z", "STATUS_IN_PROGRESS", "in", False,
            ("CLE", "72"), ("NOP", "85"),
        )
        future = espn_event(
            "401900003", "2026-12-31T00:00Z", "STATUS_SCHEDULED", "pre", False,
            ("CHI", "0"), ("DAL", "0"),
        )
        from ingest_games import _apply_existing_game_ids, _espn_event_to_source_game

        adapted = _apply_existing_game_ids(
            [
                _espn_event_to_source_game(finished),
                _espn_event_to_source_game(in_progress),
                _espn_event_to_source_game(future),
            ],
            existing,
        )
        fetched = ScheduleFetchResult(games=adapted, source="espn")
        upserts: list[list[dict]] = []

        class FakeGamesTable:
            def upsert(self, batch, on_conflict):
                upserts.append(batch)
                return self

            def execute(self):
                return mock.Mock(data=upserts[-1])

        class FakeClient:
            def table(self, name):
                self.tables.add(name)
                if name != "games":
                    raise AssertionError(f"dataset inesperado en modo live: {name}")
                return FakeGamesTable()

            tables = set()

        client = FakeClient()
        with mock.patch("ingest_games.fetch_teams", return_value=teams), \
             mock.patch("ingest_games.fetch_existing_games", return_value=existing), \
             mock.patch("ingest_games.source_games", return_value=fetched) as source, \
             mock.patch("ingest_games.insert_ingestion_log") as insert_log, \
             mock.patch("ingest_games.update_ingestion_log") as update_log:
            code = run_ingestion(client, "2026-27", incremental=True, live=True)

        self.assertEqual(code, 0)
        # En modo live solo se llama a source_games con live=True.
        self.assertEqual(source.call_args.kwargs["live"], True)
        # Todos los upserts van a `games` y sólo a `games`.
        self.assertEqual(client.tables, {"games"})
        rows = [row for batch in upserts for row in batch]
        by_id = {row["external_id"]: row for row in rows}
        self.assertEqual(by_id["0022600462"]["status"], "finished")
        self.assertEqual((by_id["0022600462"]["away_score"], by_id["0022600462"]["home_score"]), (111, 112))
        self.assertEqual(by_id["0022600467"]["status"], "in_progress")
        self.assertEqual((by_id["0022600467"]["away_score"], by_id["0022600467"]["home_score"]), (72, 85))
        self.assertEqual(by_id["0022600471"]["status"], "scheduled")
        self.assertIsNone(by_id["0022600471"]["away_score"])
        self.assertIsNone(by_id["0022600471"]["home_score"])
        # El log se registra como games_live / espn y con metadata.mode = live.
        self.assertEqual(insert_log.call_args.args[3:6], ("espn", "games", "games_live"))
        metadata = update_log.call_args.args[8]
        self.assertEqual(metadata["mode"], "live")
        self.assertEqual(metadata["source"], "espn")
        self.assertEqual(metadata["status_counts"], {"finished": 1, "in_progress": 1, "scheduled": 1})


if __name__ == "__main__":
    unittest.main()