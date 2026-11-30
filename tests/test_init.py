from contextlib import closing
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch


REPO_ROOT = Path(__file__).resolve().parents[1]


class InitTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(temp) / "library #1"
        self.root.mkdir()
        self.catalog = self.root / "catalog.sqlite3"

    def init(self):
        return subprocess.run(
            [sys.executable, "-m", "screenatlas", "init", str(self.root)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_initializes_version_two_catalog(self):
        result = self.init()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.catalog.is_file())
        with closing(sqlite3.connect(self.catalog)) as db:
            self.assertEqual(db.execute("PRAGMA application_id").fetchone(), (0x5341544C,))
            self.assertEqual(db.execute("PRAGMA user_version").fetchone(), (2,))
            self.assertEqual(db.execute("SELECT id, relative_path, sha256 FROM screenshots").fetchall(), [])
            cursor = db.execute("INSERT INTO screenshots (relative_path, sha256) VALUES (?, ?)",
                                ("screens/home.png", "a" * 64))
            self.assertEqual(db.execute("SELECT id FROM screenshots").fetchone(), (cursor.lastrowid,))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("INSERT INTO screenshots (relative_path, sha256) VALUES (?, ?)",
                           ("screens/other.png", "a" * 64))

    def test_repeat_init_preserves_existing_rows(self):
        result = self.init()
        self.assertEqual(result.returncode, 0, result.stderr)
        row = (42, "screens/home.png", "a" * 64)
        with closing(sqlite3.connect(self.catalog)) as db, db:
            db.execute("INSERT INTO screenshots VALUES (?, ?, ?)", row)
        before = self.catalog.read_bytes()

        result = self.init()

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.catalog.read_bytes(), before)
        with closing(sqlite3.connect(self.catalog)) as db:
            self.assertEqual(db.execute("SELECT * FROM screenshots").fetchall(), [row])

    def test_accepts_existing_catalog_from_original_v1_ddl(self):
        with closing(sqlite3.connect(self.catalog)) as db, db:
            db.executescript("""
            CREATE TABLE screenshots (
                id INTEGER PRIMARY KEY,
                relative_path TEXT NOT NULL,
                sha256 TEXT NOT NULL UNIQUE
            );
            PRAGMA application_id = 1396790348;
            PRAGMA user_version = 1;
            """)
            db.execute("INSERT INTO screenshots VALUES (42, 'screens/old.png', 'old hash')")
        before = self.catalog.read_bytes()
        result = self.init()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.catalog.read_bytes(), before)
        with closing(sqlite3.connect(self.catalog)) as db:
            self.assertEqual(db.execute("SELECT * FROM screenshots").fetchall(),
                             [(42, 'screens/old.png', 'old hash')])

    def test_rejects_matching_identifiers_with_incompatible_screenshots_schema(self):
        from screenatlas.library import require_catalog

        schemas = {
            "missing": [],
            "view": ["CREATE VIEW screenshots AS SELECT 1 AS id"],
            "missing column": ["CREATE TABLE screenshots (id INTEGER PRIMARY KEY, relative_path TEXT NOT NULL)"],
            "wrong type": ["CREATE TABLE screenshots (id INTEGER PRIMARY KEY, relative_path BLOB NOT NULL, sha256 TEXT NOT NULL UNIQUE)"],
            "missing primary key": ["CREATE TABLE screenshots (id INTEGER, relative_path TEXT NOT NULL, sha256 TEXT NOT NULL UNIQUE)"],
            "non-rowid primary key": ["CREATE TABLE screenshots (id INTEGER PRIMARY KEY DESC, relative_path TEXT NOT NULL, sha256 TEXT NOT NULL UNIQUE)"],
            "nullable path": ["CREATE TABLE screenshots (id INTEGER PRIMARY KEY, relative_path TEXT, sha256 TEXT NOT NULL UNIQUE)"],
            "nullable hash": ["CREATE TABLE screenshots (id INTEGER PRIMARY KEY, relative_path TEXT NOT NULL, sha256 TEXT UNIQUE)"],
            "missing uniqueness": ["CREATE TABLE screenshots (id INTEGER PRIMARY KEY, relative_path TEXT NOT NULL, sha256 TEXT NOT NULL)"],
            "partial uniqueness": ["CREATE TABLE screenshots (id INTEGER PRIMARY KEY, relative_path TEXT NOT NULL, sha256 TEXT NOT NULL)",
                                   "CREATE UNIQUE INDEX hash_idx ON screenshots(sha256) WHERE id > 0"],
            "compound uniqueness": ["CREATE TABLE screenshots (id INTEGER PRIMARY KEY, relative_path TEXT NOT NULL, sha256 TEXT NOT NULL)",
                                    "CREATE UNIQUE INDEX hash_idx ON screenshots(sha256, relative_path)"],
            "different hash collation": ["CREATE TABLE screenshots (id INTEGER PRIMARY KEY, relative_path TEXT NOT NULL, sha256 TEXT NOT NULL)",
                                         "CREATE UNIQUE INDEX hash_idx ON screenshots(sha256 COLLATE NOCASE)"],
        }
        for name, statements in schemas.items():
            with self.subTest(schema=name):
                with closing(sqlite3.connect(self.catalog)) as db, db:
                    db.execute("PRAGMA application_id = 1396790348")
                    db.execute("PRAGMA user_version = 1")
                    db.execute("CREATE TABLE preserved (value TEXT)")
                    db.execute("INSERT INTO preserved VALUES ('keep me')")
                    for statement in statements:
                        db.execute(statement)
                before = self.catalog.read_bytes()

                result = self.init()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("incompatible screenshots schema", result.stderr)
                with self.assertRaisesRegex(ValueError, "incompatible screenshots schema"):
                    require_catalog(self.root)
                self.assertEqual(self.catalog.read_bytes(), before)
                self.assertEqual(list(self.root.iterdir()), [self.catalog])
                self.catalog.unlink()

    def test_refuses_foreign_catalog(self):
        for fixture in ("version-one", "unversioned", "empty"):
            with self.subTest(fixture=fixture):
                self.catalog.touch()
                try:
                    if fixture != "empty":
                        with closing(sqlite3.connect(self.catalog)) as db, db:
                            db.execute("CREATE TABLE foreign_data (value TEXT)")
                            db.execute("INSERT INTO foreign_data VALUES ('keep me')")
                            if fixture == "version-one":
                                db.execute("PRAGMA user_version = 1")
                    before = self.catalog.read_bytes()

                    result = self.init()

                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("not a ScreenAtlas catalog", result.stderr)
                    self.assertEqual(self.catalog.read_bytes(), before)
                    self.assertEqual(list(self.root.iterdir()), [self.catalog])
                finally:
                    self.catalog.unlink(missing_ok=True)

    def test_refuses_catalog_symlink(self):
        outside = self.root.parent / "outside.sqlite3"
        try:
            self.catalog.symlink_to(outside)
        except OSError as exc:
            if getattr(exc, "winerror", None) == 1314:
                self.skipTest("Windows does not grant symlink creation privilege")
            raise
        for exists in (False, True):
            with self.subTest(target_exists=exists):
                if exists:
                    outside.write_bytes(b"must not change")

                result = self.init()

                self.assertNotEqual(result.returncode, 0)
                self.assertIn("symlink", result.stderr)
                self.assertTrue(self.catalog.is_symlink())
                if exists:
                    self.assertEqual(outside.read_bytes(), b"must not change")
                else:
                    self.assertFalse(outside.exists())

    def test_rejects_link_before_opening_catalog(self):
        from screenatlas.library import init_catalog

        real_lstat = Path.lstat
        catalog = self.catalog

        def link_at_catalog(path, *args, **kwargs):
            if path == catalog:
                return SimpleNamespace(st_mode=stat.S_IFLNK)
            return real_lstat(path, *args, **kwargs)

        with patch.object(Path, "lstat", link_at_catalog):
            with self.assertRaisesRegex(ValueError, "symlink"):
                init_catalog(self.root)
        self.assertFalse(self.catalog.exists())

    def test_does_not_recreate_catalog_that_disappears_before_open(self):
        from screenatlas.library import init_catalog

        self.catalog.touch()
        real_connect = sqlite3.connect

        def remove_then_connect(*args, **kwargs):
            self.catalog.unlink()
            return real_connect(*args, **kwargs)

        with patch.object(sqlite3, "connect", side_effect=remove_then_connect):
            try:
                init_catalog(self.root)
            except (sqlite3.Error, ValueError):
                pass
            else:
                self.fail("init accepted a catalog that disappeared")
        self.assertFalse(self.catalog.exists(), "inspection recreated the catalog")

    def test_refuses_foreign_wal_database_without_creating_sidecars(self):
        with closing(sqlite3.connect(self.catalog)) as db:
            db.execute("PRAGMA journal_mode = WAL").fetchone()
            db.execute("CREATE TABLE foreign_data (value TEXT)")
        before = self.catalog.read_bytes()
        self.assertEqual(list(self.root.iterdir()), [self.catalog])

        result = self.init()

        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.catalog.read_bytes(), before)
        self.assertEqual(list(self.root.iterdir()), [self.catalog])

    def test_refuses_missing_root(self):
        self.root.rmdir()

        result = self.init()

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("existing directory", result.stderr)
        self.assertFalse(self.root.exists())

    def test_retry_after_process_exits_before_schema_creation(self):
        # Exit after SQLite opens the real database file, without running cleanup.
        interrupted_init = """
import os
import runpy
import sqlite3

connect = sqlite3.connect

def connect_then_exit(*args, **kwargs):
    db = connect(*args, **kwargs)
    os._exit(73)

sqlite3.connect = connect_then_exit
runpy.run_module('screenatlas', run_name='__main__', alter_sys=True)
"""
        interrupted = subprocess.run(
            [sys.executable, "-c", interrupted_init, "init", str(self.root)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(interrupted.returncode, 73, interrupted.stderr)
        published_before_retry = self.catalog.exists()
        leftovers = set(self.root.iterdir()) - {self.catalog}

        retry = self.init()
        self.assertEqual(retry.returncode, 0, retry.stderr)
        self.assertFalse(published_before_retry, "interrupted init exposed a catalog")
        self.assertEqual(set(self.root.iterdir()), leftovers | {self.catalog})
        with closing(sqlite3.connect(self.catalog)) as db:
            self.assertEqual(db.execute("SELECT * FROM screenshots").fetchall(), [])

    def test_accepts_valid_catalog_that_wins_publication_race(self):
        from screenatlas import library

        winner_root = self.root.parent / "competing library"
        winner_root.mkdir()
        library.init_catalog(winner_root)
        winner = winner_root / self.catalog.name
        row = (42, "screens/winner.png", "a" * 64)
        with closing(sqlite3.connect(winner)) as db, db:
            db.execute("INSERT INTO screenshots VALUES (?, ?, ?)", row)
        before = winner.read_bytes()
        real_publish = library._publish_catalog

        def publish_after_winner(staged, catalog):
            self.assertFalse(catalog.exists())
            real_publish(winner, catalog)
            real_publish(staged, catalog)

        with patch.object(library, "_publish_catalog", side_effect=publish_after_winner) as publish:
            library.init_catalog(self.root)
        publish.assert_called_once()
        self.assertEqual(self.catalog.read_bytes(), before)
        self.assertEqual(list(self.root.iterdir()), [self.catalog])
        with closing(sqlite3.connect(self.catalog)) as db:
            self.assertEqual(db.execute("SELECT * FROM screenshots").fetchall(), [row])

    def test_does_not_initialize_file_that_appears_after_absence_check(self):
        from screenatlas.library import init_catalog

        real_lstat = Path.lstat

        def file_appears_after_check(path, *args, **kwargs):
            try:
                return real_lstat(path, *args, **kwargs)
            except FileNotFoundError:
                if path == self.catalog:
                    self.catalog.touch()
                raise

        with patch.object(Path, "lstat", file_appears_after_check):
            with self.assertRaisesRegex(ValueError, "not a ScreenAtlas catalog"):
                init_catalog(self.root)
        self.assertEqual(self.catalog.read_bytes(), b"", "init modified a pre-existing file")
        self.assertEqual(list(self.root.iterdir()), [self.catalog])
