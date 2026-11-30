from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest


REPO_ROOT = Path(__file__).resolve().parents[1]


class ExplainTests(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(self.temp) / "library"
        self.root.mkdir()
        self.assertEqual(self.command("init", self.root).returncode, 0)
        self.catalog = self.root / "catalog.sqlite3"
        with closing(sqlite3.connect(self.catalog)) as db, db:
            db.executemany("INSERT INTO screenshots VALUES (?, ?, ?)", [(9, "screen/two.png", "b"), (2, "screen/one.png", "a")])
            db.execute("INSERT INTO apps VALUES (1, 'Cart')")
            db.execute("INSERT INTO screenshot_metadata (screenshot_id, app_id, platform, notes, width) VALUES (2, 1, 'mobile', 'cart order', 800)")
            db.execute("INSERT INTO tags VALUES (1, 'cart')")
            db.execute("INSERT INTO screenshot_tags VALUES (2, 1)")
            db.execute("INSERT INTO provenance VALUES (1, 2, 'https://cart.example', NULL, 'notes about cart')")

    def command(self, *args):
        return subprocess.run([sys.executable, "-B", "-m", "screenatlas", *map(str, args)],
                              cwd=REPO_ROOT, capture_output=True, text=True)

    def search(self, *options):
        result = self.command("search", self.root, *options)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_literal_explanation_fields_filters_and_default_contract(self):
        before = self.catalog.read_bytes()
        plain = self.search("CART", "--tag", "CART", "--min-width", "800")
        explained = self.search("CART", "--tag", "CART", "--min-width", "800", "--explain")
        self.assertEqual([r["id"] for r in explained], [2])
        explanation = explained[0].pop("match_explanation")
        self.assertEqual(explained, plain)
        self.assertEqual(explanation["query"], {"mode": "literal", "text": "CART", "fields": ["app", "notes", "tags", "provenance.source_url", "provenance.notes"]})
        self.assertEqual(explanation["filters"], {"tags": ["CART"], "min_width": 800})
        self.assertEqual(self.catalog.read_bytes(), before)
        self.assertEqual(list(self.root.iterdir()), [self.catalog])

    def test_fts_operator_and_phrase_explanations_are_query_level(self):
        for expression in ('"cart order"', 'cart AND mobile', 'cart OR missing', 'cart NOT missing'):
            with self.subTest(expression=expression):
                plain = self.search(expression, "--fts", "--app", "CART")
                explained = self.search(expression, "--fts", "--app", "CART", "--explain")
                self.assertEqual([row["id"] for row in explained], [2])
                query = explained[0]["match_explanation"]["query"]
                self.assertEqual(query["mode"], "fts")
                self.assertEqual(query["expression"], expression)
                self.assertNotIn("fields", query)
                self.assertIn("not attributed", query["detail"])
                self.assertEqual(explained[0]["match_explanation"]["filters"], {"app": "CART"})
                explained[0].pop("match_explanation")
                self.assertEqual(explained, plain)

    def test_filter_only_and_literal_order(self):
        rows = self.search("--app", "cart", "--platform", "MOBILE", "--explain")
        self.assertEqual(rows[0]["match_explanation"], {"query": None, "filters": {"app": "cart", "platform": "MOBILE"}})
        rows = self.search("screen", "--explain")
        self.assertEqual([row["id"] for row in rows], [2, 9])
        self.assertTrue(all(row["match_explanation"]["query"]["fields"] == ["relative_path"] for row in rows))
