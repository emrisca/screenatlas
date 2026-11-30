from contextlib import closing
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

from screenatlas import library
from tests.test_import import PNG_BYTES


REPO_ROOT = Path(__file__).resolve().parents[1]


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(self.temp) / "library"
        self.root.mkdir()
        self.catalog = self.root / "catalog.sqlite3"
        self.source = Path(self.temp) / "image.png"
        self.source.write_bytes(PNG_BYTES)

    def command(self, *args):
        return subprocess.run([sys.executable, "-B", "-m", "screenatlas", *map(str, args)],
                              cwd=REPO_ROOT, capture_output=True, text=True)

    def make_v1(self):
        with closing(sqlite3.connect(self.catalog)) as db, db:
            db.execute(library.SCREENSHOTS_DDL)
            db.execute(f"PRAGMA application_id = {library.APPLICATION_ID}")
            db.execute("PRAGMA user_version = 1")
            db.execute("INSERT INTO screenshots VALUES (42, 'screens/old.png', 'old-hash')")
        screens = self.root / "screens"
        screens.mkdir()
        (screens / "old.png").write_bytes(b"original file")

    def test_migrates_v1_preserving_rows_files_and_imports(self):
        self.make_v1()
        result = self.command("import", self.root, self.source)
        self.assertEqual(result.returncode, 0, result.stderr)
        with closing(sqlite3.connect(self.catalog)) as db:
            before = db.execute("SELECT * FROM screenshots ORDER BY id").fetchall()
        files = {p.name: p.read_bytes() for p in (self.root / "screens").iterdir()}
        result = self.command("migrate", self.root)
        self.assertEqual(result.returncode, 0, result.stderr)
        with closing(sqlite3.connect(self.catalog)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone(), (2,))
            self.assertEqual(db.execute("SELECT * FROM screenshots ORDER BY id").fetchall(), before)
            self.assertTrue(set(library.V2_TABLES).issubset({row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}))
        self.assertEqual({p.name: p.read_bytes() for p in (self.root / "screens").iterdir()}, files)
        before_bytes = self.catalog.read_bytes()
        result = self.command("migrate", self.root)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("already version 2", result.stdout)
        self.assertEqual(self.catalog.read_bytes(), before_bytes)
        result = self.command("import", self.root, self.source)
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = b"note\x00second image"
        chunk = len(payload).to_bytes(4, "big") + b"tEXt" + payload
        chunk += (zlib.crc32(b"tEXt" + payload) & 0xffffffff).to_bytes(4, "big")
        self.source.write_bytes(PNG_BYTES[:-12] + chunk + PNG_BYTES[-12:])
        result = self.command("import", self.root, self.source)
        self.assertEqual(result.returncode, 0, result.stderr)
        with closing(sqlite3.connect(self.catalog)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM screenshots").fetchone(), (len(before) + 1,))

    def test_malformed_v1_and_conflicting_objects_are_not_modified(self):
        self.make_v1()
        with closing(sqlite3.connect(self.catalog)) as db, db:
            db.execute("CREATE TABLE apps (value TEXT)")
        before = self.catalog.read_bytes()
        result = self.command("migrate", self.root)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("already exists", result.stderr)
        self.assertEqual(self.catalog.read_bytes(), before)

    def test_migration_failure_rolls_back_and_can_retry(self):
        self.make_v1()
        def fail_after_create(db):
            db.execute(library.V2_TABLES["apps"])
            raise sqlite3.OperationalError("simulated failure")
        with patch.object(library, "_create_v2_tables", fail_after_create):
            with self.assertRaisesRegex(sqlite3.OperationalError, "simulated failure"):
                library.migrate_catalog(self.root)
        with closing(sqlite3.connect(self.catalog)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone(), (1,))
            self.assertIsNone(db.execute("SELECT name FROM sqlite_master WHERE name='apps'").fetchone())
            self.assertEqual(db.execute("SELECT * FROM screenshots").fetchall(), [(42, 'screens/old.png', 'old-hash')])
        self.assertTrue(library.migrate_catalog(self.root))

    def test_malformed_v1_screenshots_are_rejected_without_writes(self):
        self.make_v1()
        with closing(sqlite3.connect(self.catalog)) as db, db:
            db.execute("CREATE TRIGGER reject_insert BEFORE INSERT ON screenshots BEGIN SELECT RAISE(ABORT, 'no'); END")
        before = self.catalog.read_bytes()
        result = self.command("migrate", self.root)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("incompatible screenshots schema", result.stderr)
        self.assertEqual(self.catalog.read_bytes(), before)

    def test_incompatible_v2_is_rejected_without_writes(self):
        self.assertEqual(self.command("init", self.root).returncode, 0)
        with closing(sqlite3.connect(self.catalog)) as db, db:
            db.execute("DROP TABLE tags")
        before = self.catalog.read_bytes()
        for args in (("migrate", self.root), ("import", self.root, self.source)):
            result = self.command(*args)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("incompatible tags schema", result.stderr)
            self.assertEqual(self.catalog.read_bytes(), before)
