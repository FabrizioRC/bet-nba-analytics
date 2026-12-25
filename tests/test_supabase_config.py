from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = ROOT_DIR / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

from ingestion_common import supabase_url  # noqa: E402


class SupabaseUrlValidationTests(unittest.TestCase):
    def test_valid_url_is_returned_without_trailing_slash(self) -> None:
        env = {"NEXT_PUBLIC_SUPABASE_URL": "https://abcdefgh.supabase.co/"}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(supabase_url(), "https://abcdefgh.supabase.co")

    def test_supabase_url_takes_precedence(self) -> None:
        env = {
            "SUPABASE_URL": "https://prod.supabase.co",
            "NEXT_PUBLIC_SUPABASE_URL": "https://otro.supabase.co",
        }
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(supabase_url(), "https://prod.supabase.co")

    def test_missing_url_explains_which_secret_is_needed(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(RuntimeError) as ctx:
                supabase_url()
        self.assertIn("NEXT_PUBLIC_SUPABASE_URL", str(ctx.exception))

    def test_url_without_scheme_reports_scheme_missing_not_raw_sdk_error(self) -> None:
        env = {"NEXT_PUBLIC_SUPABASE_URL": "abcdefgh.supabase.co"}
        with mock.patch.dict(os.environ, env, clear=True):
            with self.assertRaises(RuntimeError) as ctx:
                supabase_url()
        message = str(ctx.exception)
        self.assertIn("debe empezar por https://", message)
        self.assertIn("esquema ausente", message)
        # El mensaje no debe repetir el valor recibido.
        self.assertNotIn("abcdefgh.supabase.co", message)

    def test_url_without_domain_is_rejected(self) -> None:
        env = {"NEXT_PUBLIC_SUPABASE_URL": "https://localhost"}
        with mock.patch.dict(os.environ, env, clear=True):
            with self.assertRaises(RuntimeError) as ctx:
                supabase_url()
        self.assertIn("dominio", str(ctx.exception))

    def test_url_with_path_is_rejected(self) -> None:
        env = {"NEXT_PUBLIC_SUPABASE_URL": "https://abcdefgh.supabase.co/proyecto"}
        with mock.patch.dict(os.environ, env, clear=True):
            with self.assertRaises(RuntimeError) as ctx:
                supabase_url()
        self.assertIn("no debe incluir una ruta", str(ctx.exception))

    def test_http_is_accepted(self) -> None:
        env = {"NEXT_PUBLIC_SUPABASE_URL": "http://abcdefgh.supabase.co"}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertEqual(supabase_url(), "http://abcdefgh.supabase.co")


if __name__ == "__main__":
    unittest.main()
