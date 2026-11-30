from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from screenatlas import library


REPO_ROOT = Path(__file__).resolve().parents[1]


class BrowseTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(temp) / "library"
        self.root.mkdir()
        self.catalog = self.root / "catalog.sqlite3"

    def command(self, *args):
        return subprocess.run([sys.executable, "-B", "-m", "screenatlas", *map(str, args)],
                              cwd=REPO_ROOT, capture_output=True, text=True)

    def test_v2_browsing_is_ordered_literal_deduplicated_and_read_only(self):
        self.assertEqual(self.command("init", self.root).returncode, 0)
        with closing(sqlite3.connect(self.catalog)) as db, db:
            db.executemany("INSERT INTO screenshots VALUES (?, ?, ?)", [(9, "missing/100%.png", "hash9"), (2, "missing/home.png", "hash2")])
            db.execute("INSERT INTO apps VALUES (1, 'Café')")
            db.execute("INSERT INTO flows VALUES (1, 'Checkout', 1)")
            db.execute("INSERT INTO screenshot_metadata (screenshot_id, app_id, flow_id, platform, screen, notes) VALUES (2, 1, 1, 'Web', 'Home', 'Sale')")
            db.executemany("INSERT INTO tags VALUES (?, ?)", [(1, "Sale"), (2, "sale-special")])
            db.executemany("INSERT INTO screenshot_tags VALUES (?, ?)", [(2, 1), (2, 2)])
            db.executemany("INSERT INTO provenance VALUES (?, 2, ?, ?, ?)", [(1, "https://example.test/Sale", None, "memo"), (2, "other", None, "SALE")])
        before = self.catalog.read_bytes()
        cases = [("list", [2, 9]), ("search", [2], "sAlE"), ("search", [2], "CAFÉ"),
                 ("search", [2], "checkOUT"), ("search", [2], "WEB"), ("search", [2], "HOME"),
                 ("search", [2], "special"), ("search", [2], "example.test"),
                 ("search", [2], "memo"), ("search", [9], "%"), ("search", [], "_"),
                 ("search", [], "' OR 1=1 --")]
        for command, expected, *query in cases:
            with self.subTest(command=command, query=query):
                result = self.command(command, self.root, *query)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual([row["id"] for row in json.loads(result.stdout)], expected)
                self.assertEqual(self.catalog.read_bytes(), before)
                self.assertEqual(list(self.root.iterdir()), [self.catalog])
        show = self.command("show", self.root, 2)
        self.assertEqual(show.returncode, 0, show.stderr)
        row = json.loads(show.stdout)
        self.assertEqual(row["tags"], ["Sale", "sale-special"])
        self.assertEqual(len(row["provenance"]), 2)
        self.assertEqual(row["flow"], "Checkout")
        missing = self.command("show", self.root, 123)
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("unknown screenshot ID", missing.stderr)
        self.assertEqual(self.catalog.read_bytes(), before)

    def test_v1_base_fields_and_empty_library(self):
        with closing(sqlite3.connect(self.catalog)) as db, db:
            db.execute(library.SCREENSHOTS_DDL)
            db.execute(f"PRAGMA application_id = {library.APPLICATION_ID}")
            db.execute("PRAGMA user_version = 1")
        before = self.catalog.read_bytes()
        result = self.command("list", self.root)
        self.assertEqual(json.loads(result.stdout), [])
        self.assertEqual(self.catalog.read_bytes(), before)
        with closing(sqlite3.connect(self.catalog)) as db, db:
            db.execute("INSERT INTO screenshots VALUES (7, 'Missing/Screen.PNG', 'abc')")
        before = self.catalog.read_bytes()
        for action in (("list",), ("show", 7), ("search", "screen")):
            result = self.command(action[0], self.root, *action[1:])
            self.assertEqual(result.returncode, 0, result.stderr)
            data = json.loads(result.stdout)
            row = data if isinstance(data, dict) else data[0]
            self.assertEqual(row, {"id": 7, "relative_path": "Missing/Screen.PNG", "sha256": "abc"})
            self.assertEqual(self.catalog.read_bytes(), before)
