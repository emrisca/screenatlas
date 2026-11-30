from contextlib import closing
from pathlib import Path
import sqlite3
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

from screenatlas import library
from screenatlas.metadata import find_duplicate_groups
from tests.test_import import PNG_BYTES


REPO_ROOT = Path(__file__).resolve().parents[1]


def _png(pixel):
    """Build a valid 1x1 RGB PNG, so each test file has a distinct SHA-256."""
    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data +
                struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF))
    header = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) +
            chunk(b"IDAT", zlib.compress(b"\x00" + pixel)) + chunk(b"IEND", b""))


class MetadataTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(temp) / "library"
        self.root.mkdir()
        self.source = Path(temp) / "source.png"
        self.source.write_bytes(PNG_BYTES)
        self.assertEqual(self.command("init", self.root).returncode, 0)
        self.assertEqual(self.command("import", self.root, self.source).returncode, 0)
        self.catalog = self.root / "catalog.sqlite3"

    def command(self, *args):
        return subprocess.run([sys.executable, "-B", "-m", "screenatlas", *map(str, args)],
                              cwd=REPO_ROOT, capture_output=True, text=True)

    def test_edit_omitted_fields_clear_and_tags(self):
        result = self.command("edit", self.root, 1, "--app", "App's name", "--flow", "Sign in",
                              "--platform", "web", "--screen", "Home", "--notes", "notes",
                              "--source-url", "https://example.test/a", "--tag", "one", "--tag", "two")
        self.assertEqual(result.returncode, 0, result.stderr)
        result = self.command("edit", self.root, 1, "--app", "Other", "--clear-screen", "--tag", "two", "--tag", "two")
        self.assertEqual(result.returncode, 0, result.stderr)
        with closing(sqlite3.connect(self.catalog)) as db:
            row = db.execute("""SELECT a.name, f.name, f.app_id = a.id, m.platform, m.screen, m.notes
                FROM screenshot_metadata m JOIN apps a ON a.id=m.app_id JOIN flows f ON f.id=m.flow_id""").fetchone()
            self.assertEqual(row, ("Other", "Sign in", 1, "web", None, "notes"))
            self.assertEqual(db.execute("SELECT t.name FROM tags t JOIN screenshot_tags st ON st.tag_id=t.id").fetchall(), [("two",)])
            self.assertEqual(db.execute("SELECT source_url FROM provenance").fetchone(), ("https://example.test/a",))
        result = self.command("edit", self.root, 1, "--clear-app", "--clear-flow", "--clear-platform",
                              "--clear-notes", "--clear-source-url", "--clear-tags")
        self.assertEqual(result.returncode, 0, result.stderr)
        with closing(sqlite3.connect(self.catalog)) as db:
            self.assertEqual(db.execute("SELECT app_id, flow_id, platform, notes FROM screenshot_metadata").fetchone(), (None, None, None, None))
            self.assertEqual(db.execute("SELECT source_url FROM provenance").fetchone(), (None,))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM screenshot_tags").fetchone(), (0,))

    def test_remove_keeps_files_and_reimport_reuses_image(self):
        self.assertEqual(self.command("edit", self.root, 1, "--tag", "one", "--source-url", "example", "--notes", "note").returncode, 0)
        image = next((self.root / "screens").iterdir())
        result = self.command("remove", self.root, 1)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(image.read_bytes(), PNG_BYTES)
        self.assertEqual(self.source.read_bytes(), PNG_BYTES)
        with closing(sqlite3.connect(self.catalog)) as db:
            for table in ("screenshots", "screenshot_metadata", "screenshot_tags", "provenance"):
                self.assertEqual(db.execute(f"SELECT COUNT(*) FROM {table}").fetchone(), (0,))
        result = self.command("import", self.root, self.source)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(list((self.root / "screens").iterdir()), [image])
        with closing(sqlite3.connect(self.catalog)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM screenshots").fetchone(), (1,))

    def test_delete_screenshot_removes_rows_and_managed_image(self):
        from screenatlas.metadata import delete_screenshot

        self.assertEqual(self.command("edit", self.root, 1, "--tag", "one",
                                      "--source-url", "https://example.test/a").returncode, 0)
        image = next((self.root / "screens").iterdir())
        result = delete_screenshot(self.root, 1)
        self.assertEqual(result["id"], 1)
        self.assertTrue(result["file_removed"])
        self.assertFalse(image.exists())
        self.assertTrue(self.source.exists())
        with closing(sqlite3.connect(self.catalog)) as db:
            for table in ("screenshots", "screenshot_metadata", "screenshot_tags", "provenance"):
                self.assertEqual(db.execute(f"SELECT COUNT(*) FROM {table}").fetchone(), (0,))
        with self.assertRaisesRegex(ValueError, "unknown screenshot ID"):
            delete_screenshot(self.root, 1)

    def test_duplicates_reports_then_removes_newer_captures(self):
        for name, pixel in (("second.png", b"\xff\x00\x00"), ("third.png", b"\x00\xff\x00")):
            source = self.root.parent / name
            source.write_bytes(_png(pixel))
            self.assertEqual(self.command("import", self.root, source).returncode, 0)
        for screenshot_id in (1, 3):
            self.assertEqual(self.command("edit", self.root, screenshot_id,
                                          "--source-url", "https://example.test/a").returncode, 0)
        self.assertEqual(self.command("edit", self.root, 2,
                                      "--source-url", "https://example.test/b").returncode, 0)
        with closing(sqlite3.connect(self.catalog)) as db:
            third_path = db.execute("SELECT relative_path FROM screenshots WHERE id = 3").fetchone()[0]

        before = self.catalog.read_bytes()
        result = self.command("duplicates", self.root)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('"keep": 1', result.stdout)
        self.assertIn('"remove": [', result.stdout)
        self.assertIn("1 duplicate(s) across 1 source URL(s); re-run with --apply", result.stdout)
        self.assertEqual(self.catalog.read_bytes(), before)

        result = self.command("duplicates", self.root, "--apply")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Removed 1 duplicate(s) across 1 source URL(s).", result.stdout)
        with closing(sqlite3.connect(self.catalog)) as db:
            self.assertEqual(db.execute("SELECT id FROM screenshots ORDER BY id").fetchall(),
                             [(1,), (2,)])
        self.assertFalse((self.root / third_path).exists())
        self.assertEqual(self.command("duplicates", self.root).stdout.strip(),
                         "No duplicate source URLs found.")

    def test_duplicate_groups_count_each_screenshot_once(self):
        for name, pixel in (("second.png", b"\xff\x00\x00"), ("third.png", b"\x00\xff\x00")):
            source = self.root.parent / name
            source.write_bytes(_png(pixel))
            self.assertEqual(self.command("import", self.root, source).returncode, 0)
        # One screenshot can carry more than one provenance row for the same page.
        with closing(sqlite3.connect(self.catalog)) as db, db:
            db.executemany("INSERT INTO provenance (screenshot_id, source_url) VALUES (?, ?)",
                           [(1, "https://example.test/a"), (1, "  https://example.test/a  "),
                            (2, "https://example.test/a")])
        self.assertEqual(find_duplicate_groups(self.root),
                         [{"source_url": "https://example.test/a", "keep": 1, "remove": [2]}])

    def test_tag_command_replaces_clears_and_remains_compatible_with_edit(self):
        self.assertEqual(self.command("edit", self.root, 1, "--notes", "keep", "--tag", "old").returncode, 0)
        result = self.command("tag", self.root, 1, "--tag", "new", "--tag", "other", "--tag", "new")
        self.assertEqual(result.returncode, 0, result.stderr)
        with closing(sqlite3.connect(self.catalog)) as db:
            self.assertEqual(db.execute("SELECT name FROM tags JOIN screenshot_tags ON id=tag_id ORDER BY name").fetchall(), [("new",), ("other",)])
            self.assertEqual(db.execute("SELECT notes FROM screenshot_metadata").fetchone(), ("keep",))
        result = self.command("tag", self.root, 1, "--clear-tags")
        self.assertEqual(result.returncode, 0, result.stderr)
        with closing(sqlite3.connect(self.catalog)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM screenshot_tags").fetchone(), (0,))
        result = self.command("edit", self.root, 1, "--tag", "again")
        self.assertEqual(result.returncode, 0, result.stderr)
        with closing(sqlite3.connect(self.catalog)) as db:
            self.assertEqual(db.execute("SELECT name FROM tags JOIN screenshot_tags ON id=tag_id").fetchall(), [("again",)])

    def test_tag_command_rejects_invalid_requests_without_changes(self):
        before = self.catalog.read_bytes()
        for options in (("--tag", ""), ("--tag", "valid", "--tag", "  "), (), ("--tag", "x", "--clear-tags")):
            with self.subTest(options=options):
                result = self.command("tag", self.root, 1, *options)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(self.catalog.read_bytes(), before)
        result = self.command("tag", self.root, 900, "--tag", "x")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unknown screenshot ID", result.stderr)
        self.assertEqual(self.catalog.read_bytes(), before)

    def test_unknown_id_and_v1_require_migration(self):
        before = self.catalog.read_bytes()
        for action in (("edit", self.root, 900, "--app", "unused"), ("remove", self.root, 900)):
            result = self.command(*action)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("unknown screenshot ID", result.stderr)
            self.assertEqual(self.catalog.read_bytes(), before)
        old = self.root.parent / "old"
        old.mkdir()
        with closing(sqlite3.connect(old / "catalog.sqlite3")) as db, db:
            db.execute(library.SCREENSHOTS_DDL)
            db.execute(f"PRAGMA application_id = {library.APPLICATION_ID}")
            db.execute("PRAGMA user_version = 1")
        before = (old / "catalog.sqlite3").read_bytes()
        for action in (("edit", old, 1, "--notes", "x"), ("remove", old, 1), ("tag", old, 1, "--tag", "x")):
            result = self.command(*action)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("run migrate first", result.stderr)
            self.assertEqual((old / "catalog.sqlite3").read_bytes(), before)

    def test_remove_foreign_key_failure_rolls_back_dependent_deletes(self):
        self.assertEqual(self.command("edit", self.root, 1, "--notes", "keep", "--tag", "keep", "--source-url", "keep").returncode, 0)
        with closing(sqlite3.connect(self.catalog)) as db, db:
            db.execute("CREATE TABLE extra_reference (screenshot_id INTEGER REFERENCES screenshots(id))")
            db.execute("INSERT INTO extra_reference VALUES (1)")
        result = self.command("remove", self.root, 1)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("FOREIGN KEY constraint failed", result.stderr)
        with closing(sqlite3.connect(self.catalog)) as db:
            for table in ("screenshots", "screenshot_metadata", "screenshot_tags", "provenance", "extra_reference"):
                self.assertEqual(db.execute(f"SELECT COUNT(*) FROM {table}").fetchone(), (1,))

    def test_edit_failure_rolls_back_related_inserts(self):
        from screenatlas import metadata

        real_open = metadata._open_v2
        def fail_update(root):
            db = real_open(root)
            db.execute("""CREATE TEMP TRIGGER fail_update BEFORE UPDATE ON screenshot_metadata
                        BEGIN SELECT RAISE(ABORT, 'simulated failure'); END""")
            return db

        with patch.object(metadata, "_open_v2", side_effect=fail_update):
            with self.assertRaisesRegex(sqlite3.IntegrityError, "simulated failure"):
                metadata.edit_metadata(self.root, 1, {"app": "temporary"}, ["tag"])
        with closing(sqlite3.connect(self.catalog)) as db:
            for table in ("apps", "tags", "screenshot_tags"):
                self.assertEqual(db.execute(f"SELECT COUNT(*) FROM {table}").fetchone(), (0,))
            self.assertEqual(db.execute("SELECT app_id, width, height, file_type FROM screenshot_metadata").fetchone(), (None, 1, 1, "PNG"))
