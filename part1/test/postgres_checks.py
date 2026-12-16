import os
import unittest
from unittest.mock import patch

import psycopg

from backend.postgres import read_transaction

port = os.environ.get("SCHEMA_EXPLORER_FIXTURE_PORT", "55432")
CONNECTION = f"postgres://explorer:explorer_fixture_password@127.0.0.1:{port}/schema_explorer_test"


class PostgresTests(unittest.TestCase):
    def test_opt_in_reuses_clean_transactions_and_discards_failed_connections(self):
        def session(reuse=True):
            with read_transaction(CONNECTION, reuse=reuse) as client:
                return client.execute("SELECT pg_backend_pid() AS pid, current_setting('search_path') AS path").fetchone()

        with patch.dict(os.environ, {"EXPLORER_REUSE_CONNECTIONS": "1"}):
            first = session()
            self.assertEqual(session(), first)
            self.assertEqual(first["path"], "pg_catalog")
            self.assertNotEqual(session(reuse=False)["pid"], first["pid"])
            with self.assertRaises(psycopg.errors.DivisionByZero):
                with read_transaction(CONNECTION, reuse=True) as client:
                    client.execute("SELECT 1/0")
            self.assertNotEqual(session()["pid"], first["pid"])
