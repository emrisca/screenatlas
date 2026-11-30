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


class FilterTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(temp) / "library"
        self.root.mkdir()
        self.catalog = self.root / "catalog.sqlite3"
        self.assertEqual(self.command("init", self.root).returncode, 0)
        with closing(sqlite3.connect(self.catalog)) as db, db:
            db.executemany("INSERT INTO screenshots VALUES (?, ?, ?)", [(9, "screen/three.png", "c"), (2, "screen/one.png", "a"), (4, "screen/two.png", "b")])
            db.execute("INSERT INTO apps VALUES (1, 'Café')")
            db.execute("INSERT INTO flows VALUES (1, 'Checkout', 1)")
            db.executemany("INSERT INTO screenshot_metadata (screenshot_id, app_id, flow_id, platform, notes, width, height) VALUES (?, 1, 1, ?, 'cart', ?, ?)",
                           [(2, 'Web', 800, 600), (4, 'web', 1200, 700)])
            db.executemany("INSERT INTO tags VALUES (?, ?)", [(1, 'Shopping'), (2, 'Mobile')])
            db.executemany("INSERT INTO screenshot_tags VALUES (?, ?)", [(2, 1), (2, 2), (4, 1)])

    def command(self, *args):
        return subprocess.run([sys.executable, "-B", "-m", "screenatlas", *map(str, args)],
                              cwd=REPO_ROOT, capture_output=True, text=True)

    def test_filters_alone_and_with_both_search_modes(self):
        before = self.catalog.read_bytes()
        cases = [
            (("--app", "CAFÉ"), [2, 4]), (("--platform", "WEB"), [2, 4]),
            (("--flow", "checkout"), [2, 4]), (("--tag", "SHOPPING", "--tag", "mobile"), [2]),
            (("--min-width", "800", "--max-width", "800", "--min-height", "600", "--max-height", "600"), [2]),
            (("--min-width", "801", "--max-height", "700"), [4]),
            (("cart", "--app", "café", "--tag", "mobile"), [2]),
            (("cart", "--fts", "--app", "café", "--tag", "mobile"), [2]),
            (("--fts", "--tag", "shopping"), [2, 4]), (("--app", "caf"), []),
            (("--tag", "missing"), []),
        ]
        for options, expected in cases:
            with self.subTest(options=options):
                result = self.command("search", self.root, *options)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual([entry["id"] for entry in json.loads(result.stdout)], expected)
                self.assertEqual(self.catalog.read_bytes(), before)
                self.assertEqual(list(self.root.iterdir()), [self.catalog])

    def test_invalid_filters_are_errors(self):
        before = self.catalog.read_bytes()
        for options in (("--min-width", "0"), ("--max-height", "bad"), ("--app", "  "),
                        ("--tag", ""), ("--min-width", "10", "--max-width", "5"), ()):
            with self.subTest(options=options):
                result = self.command("search", self.root, *options)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(self.catalog.read_bytes(), before)

    def test_v1_missing_metadata_does_not_match_filters(self):
        old = self.root.parent / "old"
        old.mkdir()
        catalog = old / "catalog.sqlite3"
        with closing(sqlite3.connect(catalog)) as db, db:
            db.execute(library.SCREENSHOTS_DDL)
            db.execute(f"PRAGMA application_id = {library.APPLICATION_ID}")
            db.execute("PRAGMA user_version = 1")
            db.execute("INSERT INTO screenshots VALUES (1, 'screen/legacy.png', 'hash')")
        before = catalog.read_bytes()
        for options in (("--app", "x"), ("--tag", "x"), ("--min-width", "1"), ("legacy", "--fts", "--platform", "web")):
            result = self.command("search", old, *options)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout), [])
            self.assertEqual(catalog.read_bytes(), before)
