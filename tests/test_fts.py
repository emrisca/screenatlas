from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from screenatlas import library


REPO_ROOT = Path(__file__).resolve().parents[1]


class FullTextTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(temp) / "library"
        self.root.mkdir()
        self.catalog = self.root / "catalog.sqlite3"
        self.assertEqual(self.command("init", self.root).returncode, 0)
        with closing(sqlite3.connect(self.catalog)) as db, db:
            db.executemany("INSERT INTO screenshots VALUES (?, ?, ?)", [(8, "screens/other.png", "b"), (2, "screens/home.png", "a")])
            db.execute("INSERT INTO apps VALUES (1, 'Acme')")
            db.execute("INSERT INTO flows VALUES (1, 'Checkout', 1)")
            db.execute("INSERT INTO screenshot_metadata (screenshot_id, app_id, flow_id, platform, screen, notes) VALUES (2, 1, 1, 'mobile', 'receipt', 'order complete')")
            db.execute("INSERT INTO tags VALUES (1, 'purchase')")
            db.execute("INSERT INTO screenshot_tags VALUES (2, 1)")
            db.execute("INSERT INTO provenance VALUES (1, 2, 'https://example.test/origin', NULL, 'annotation')")

    def command(self, *args):
        return subprocess.run([sys.executable, "-B", "-m", "screenatlas", *map(str, args)],
                              cwd=REPO_ROOT, capture_output=True, text=True)

    def search(self, query):
        return self.command("search", self.root, query, "--fts")

    def test_existing_data_fields_and_read_only_results(self):
        before = self.catalog.read_bytes()
        for query in ("acme", "checkout", "mobile", "receipt", '"order complete"', "purchase", "origin", "annotation", "home"):
            with self.subTest(query=query):
                result = self.search(query)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual([row["id"] for row in json.loads(result.stdout)], [2])
                self.assertEqual(self.catalog.read_bytes(), before)
                self.assertEqual(list(self.root.iterdir()), [self.catalog])
        result = self.search("screens")
        self.assertEqual([row["id"] for row in json.loads(result.stdout)], [2, 8])
        literal = self.command("search", self.root, "urchas")
        self.assertEqual([row["id"] for row in json.loads(literal.stdout)], [2])
        self.assertEqual(json.loads(self.search("urchas").stdout), [])

    def test_edits_tags_and_removal_are_seen_by_next_query(self):
        result = self.command("edit", self.root, 2, "--notes", "updated label", "--tag", "fresh")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(self.search("purchase").stdout), [])
        self.assertEqual([r["id"] for r in json.loads(self.search("fresh AND updated").stdout)], [2])
        result = self.command("tag", self.root, 2, "--clear-tags")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(self.search("fresh").stdout), [])
        self.assertEqual(self.command("remove", self.root, 2).returncode, 0)
        self.assertEqual(json.loads(self.search("updated").stdout), [])

    def test_invalid_expressions_and_v1(self):
        before = self.catalog.read_bytes()
        for query in ("", '"unclosed', "("):
            result = self.search(query)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("invalid full-text query", result.stderr)
            self.assertEqual(self.catalog.read_bytes(), before)
        old = self.root.parent / "old"
        old.mkdir()
        with closing(sqlite3.connect(old / "catalog.sqlite3")) as db, db:
            db.execute(library.SCREENSHOTS_DDL)
            db.execute(f"PRAGMA application_id = {library.APPLICATION_ID}")
            db.execute("PRAGMA user_version = 1")
            db.execute("INSERT INTO screenshots VALUES (3, 'screens/legacy.png', 'hash')")
        before = (old / "catalog.sqlite3").read_bytes()
        result = self.command("search", old, "legacy", "--fts")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([row["id"] for row in json.loads(result.stdout)], [3])
        self.assertEqual((old / "catalog.sqlite3").read_bytes(), before)

    def test_reports_missing_fts5(self):
        from screenatlas import browse
        real_connect = sqlite3.connect
        class MissingFtsConnection:
            def __init__(self, db):
                self.db = db
            def execute(self, sql, *args):
                if sql.startswith("CREATE VIRTUAL TABLE"):
                    raise sqlite3.OperationalError("no such module: fts5")
                return self.db.execute(sql, *args)
            def close(self):
                self.db.close()
        def no_fts(database, *args, **kwargs):
            db = real_connect(database, *args, **kwargs)
            if database == ":memory:":
                return MissingFtsConnection(db)
            return db
        with patch.object(browse.sqlite3, "connect", side_effect=no_fts):
            with self.assertRaisesRegex(ValueError, "requires SQLite FTS5"):
                browse.full_text_search(self.root, "anything")
