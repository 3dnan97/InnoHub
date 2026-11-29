"""Tests for openFDA aggregation and persistence."""
import sqlite3
import sys
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pipeline import load, openfda


class OpenFdaTests(TestCase):
    def test_fetch_uses_ingredient_search_and_exact_reaction_count(self):
        response = Mock(status_code=200)
        response.json.return_value = {
            "results": [
                {"term": "NAUSEA", "count": "12"},
                {"term": "FATIGUE", "count": 8},
            ]
        }

        with patch("pipeline.openfda.requests.get", return_value=response) as get:
            result = openfda.fetch_reactions("calcium carbonate", limit=2)

        self.assertEqual(
            result,
            [
                {"reaction_term": "NAUSEA", "report_count": 12},
                {"reaction_term": "FATIGUE", "report_count": 8},
            ],
        )
        self.assertEqual(
            get.call_args.kwargs["params"],
            {
                "search": 'patient.drug.openfda.substance_name:"calcium carbonate"',
                "count": "patient.reaction.reactionmeddrapt.exact",
                "limit": 2,
            },
        )
        self.assertEqual(get.call_args.kwargs["timeout"], openfda.REQUEST_TIMEOUT)

    def test_no_matches_returns_empty(self):
        response = Mock(status_code=404)
        response.json.return_value = {
            "error": {"code": "NOT_FOUND", "message": "No matches found!"}
        }
        with patch("pipeline.openfda.requests.get", return_value=response):
            self.assertEqual(openfda.fetch_reactions("unknown ingredient"), [])

    def test_unexpected_404_raises_instead_of_becoming_empty_results(self):
        response = Mock(status_code=404)
        response.json.return_value = {
            "error": {"code": "INVALID_FIELD", "message": "Unknown field"}
        }
        response.raise_for_status.side_effect = requests.HTTPError("404 invalid query")

        with patch("pipeline.openfda.requests.get", return_value=response):
            with self.assertRaises(requests.HTTPError):
                openfda.fetch_reactions("diphenhydramine")

    def test_refreshes_each_shared_ingredient_once_and_preserves_results_on_failure(self):
        conn = sqlite3.connect(":memory:")
        schema_path = Path(__file__).resolve().parent.parent / "schema.sql"
        conn.executescript(schema_path.read_text(encoding="utf-8"))
        conn.execute(
            "INSERT INTO products (product_id, product_name, ingredient_name) "
            "VALUES ('P01', 'Test product', 'diphenhydramine')"
        )
        conn.execute(
            "INSERT INTO products (product_id, product_name, ingredient_name) "
            "VALUES ('P02', 'Another product', 'diphenhydramine')"
        )
        conn.commit()

        with patch.object(
            openfda,
            "fetch_reactions",
            return_value=[{"reaction_term": "NAUSEA", "report_count": 12}],
        ) as fetch:
            self.assertEqual(openfda.enrich_ingredients(conn), 1)
        fetch.assert_called_once_with("diphenhydramine", limit=openfda.DEFAULT_LIMIT)

        with patch.object(
            openfda,
            "fetch_reactions",
            return_value=[{"reaction_term": "FATIGUE", "report_count": 8}],
        ):
            self.assertEqual(openfda.enrich_ingredients(conn), 1)
        rows = conn.execute(
            "SELECT reaction_term, report_count FROM openfda_reactions"
        ).fetchall()
        self.assertEqual(rows, [("FATIGUE", 8)])

        with patch.object(openfda, "fetch_reactions", side_effect=requests.Timeout("timeout")):
            self.assertEqual(openfda.enrich_ingredients(conn), 0)
        rows = conn.execute(
            "SELECT reaction_term, report_count FROM openfda_reactions"
        ).fetchall()
        self.assertEqual(rows, [("FATIGUE", 8)])

        with patch.object(openfda, "fetch_reactions", side_effect=requests.HTTPError("400 bad request")):
            self.assertEqual(openfda.enrich_ingredients(conn), 0)
        rows = conn.execute(
            "SELECT reaction_term, report_count FROM openfda_reactions"
        ).fetchall()
        self.assertEqual(rows, [("FATIGUE", 8)])

        with self.assertLogs("pipeline.openfda", level="WARNING") as captured:
            with patch.object(openfda, "fetch_reactions", return_value=[]):
                self.assertEqual(openfda.enrich_ingredients(conn), 0)
        self.assertIn("no matches for diphenhydramine", captured.output[0])
        self.assertEqual(
            conn.execute("SELECT COUNT(*) FROM openfda_reactions").fetchone()[0], 0
        )
        conn.close()

    def test_init_db_migrates_product_level_rows_to_ingredient_level(self):
        conn = sqlite3.connect(":memory:")
        conn.executescript(
            """
            CREATE TABLE products (product_id TEXT PRIMARY KEY, product_name TEXT NOT NULL);
            INSERT INTO products VALUES ('P01', 'First product');
            INSERT INTO products VALUES ('P02', 'Second product');
            CREATE TABLE openfda_reactions (
                product_id TEXT NOT NULL REFERENCES products(product_id),
                ingredient_name TEXT NOT NULL,
                reaction_term TEXT NOT NULL,
                report_count INTEGER NOT NULL,
                fetched_at TEXT NOT NULL,
                PRIMARY KEY (product_id, reaction_term)
            );
            INSERT INTO openfda_reactions VALUES
                ('P01', 'calcium carbonate', 'NAUSEA', 10, '2026-01-01T00:00:00+00:00');
            INSERT INTO openfda_reactions VALUES
                ('P02', 'calcium carbonate', 'NAUSEA', 14, '2026-02-01T00:00:00+00:00');
            INSERT INTO openfda_reactions VALUES
                ('P02', 'calcium carbonate', 'FATIGUE', 8, '2026-02-01T00:00:00+00:00');
            """
        )

        load.init_db(conn)
        columns = {row[1] for row in conn.execute("PRAGMA table_info(openfda_reactions)")}
        self.assertNotIn("product_id", columns)
        self.assertEqual(
            conn.execute(
                "SELECT ingredient_name, reaction_term, report_count, fetched_at "
                "FROM openfda_reactions ORDER BY reaction_term"
            ).fetchall(),
            [
                ("calcium carbonate", "FATIGUE", 8, "2026-02-01T00:00:00+00:00"),
                ("calcium carbonate", "NAUSEA", 14, "2026-02-01T00:00:00+00:00"),
            ],
        )
        load.init_db(conn)
        self.assertEqual(
            conn.execute("SELECT COUNT(*) FROM openfda_reactions").fetchone()[0], 2
        )
        conn.close()


if __name__ == "__main__":
    import unittest

    unittest.main()