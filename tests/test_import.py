from contextlib import closing
import hashlib
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zlib


REPO_ROOT = Path(__file__).resolve().parents[1]
PNG_BYTES = bytes.fromhex(
    "89504e470d0a1a0a"
    "0000000d49484452000000010000000108060000001f15c489"
    "0000000c4944415478da63f8cfc0000003010100f7034143"
    "0000000049454e44ae426082"
)


class ImportTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(temp) / "library"
        self.root.mkdir()
        self.source = Path(temp) / "source.png"
        self.source.write_bytes(PNG_BYTES)

    def import_image(self):
        return subprocess.run(
            [sys.executable, "-m", "screenatlas", "import", str(self.root), str(self.source)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )

    def import_folder(self, folder):
        return subprocess.run(
            [sys.executable, "-m", "screenatlas", "import-folder", str(self.root), str(folder)],
            cwd=REPO_ROOT, capture_output=True, text=True, check=False,
        )

    def test_folder_import_reports_order_duplicates_failures_and_preserves_sources(self):
        self.assertEqual(self.init().returncode, 0)
        folder = self.root.parent / "source folder"
        folder.mkdir()
        (folder / "a.PNG").write_bytes(PNG_BYTES)
        (folder / "b.png").write_bytes(PNG_BYTES)
        (folder / "c.png").write_bytes(b"invalid")
        (folder / "ignore.txt").write_bytes(PNG_BYTES)
        (folder / "nested.png").mkdir()
        (folder / "nested.png" / "hidden.png").write_bytes(PNG_BYTES)
        before = {path.name: path.read_bytes() for path in folder.iterdir() if path.is_file()}

        result = self.import_folder(folder)

        self.assertNotEqual(result.returncode, 0)
        lines = result.stdout.splitlines()
        self.assertTrue(lines[0].startswith("imported: 'a.PNG'"), lines)
        self.assertTrue(lines[1].startswith("duplicate: 'b.png'"), lines)
        self.assertTrue(lines[2].startswith("failed: 'c.png'"), lines)
        self.assertTrue(lines[3].startswith("skipped: 'nested.png'"), lines)
        self.assertEqual(lines[-1], "Summary: imported=1, duplicate=1, skipped=1, failed=1")
        self.assertEqual({path.name: path.read_bytes() for path in folder.iterdir() if path.is_file()}, before)
        with closing(sqlite3.connect(self.root / "catalog.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM screenshots").fetchone(), (1,))
        self.assertEqual((folder / "nested.png" / "hidden.png").read_bytes(), PNG_BYTES)

    def test_folder_import_empty_and_invalid_library(self):
        folder = self.root.parent / "empty"
        folder.mkdir()
        result = self.import_folder(folder)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("not a ScreenAtlas catalog", result.stderr)
        self.assertEqual(self.init().returncode, 0)
        result = self.import_folder(folder)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "Summary: imported=0, duplicate=0, skipped=0, failed=0")

    def test_folder_import_skips_symlink_candidates(self):
        self.assertEqual(self.init().returncode, 0)
        folder = self.root.parent / "folder"
        folder.mkdir()
        link = folder / "link.png"
        try:
            link.symlink_to(self.source)
        except OSError as exc:
            if getattr(exc, "winerror", None) == 1314:
                self.skipTest("Windows does not grant symlink creation privilege")
            raise
        result = self.import_folder(folder)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("skipped: 'link.png'", result.stdout)
        self.assertEqual(self.source.read_bytes(), PNG_BYTES)
        self.assertFalse((self.root / "screens").exists())

    def test_folder_import_skips_windows_reparse_candidate_before_reading(self):
        from screenatlas import importer
        import stat

        self.assertEqual(self.init().returncode, 0)
        folder = self.root.parent / "folder"
        folder.mkdir()
        candidate = folder / "junction.png"
        candidate.write_bytes(PNG_BYTES)
        real_lstat = Path.lstat

        def reparse_lstat(path, *args, **kwargs):
            if path == candidate:
                return SimpleNamespace(st_mode=stat.S_IFREG, st_file_attributes=0x400)
            return real_lstat(path, *args, **kwargs)

        with patch.object(Path, "lstat", reparse_lstat), patch.object(importer, "_read_folder_candidate") as read:
            results = list(importer.import_png_folder(self.root, folder))
        self.assertEqual(results, [("skipped", "junction.png", "not a regular file")])
        read.assert_not_called()

    def init(self):
        return subprocess.run(
            [sys.executable, "-m", "screenatlas", "init", str(self.root)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_requires_an_initialized_library(self):
        result = self.import_image()

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("not a ScreenAtlas catalog", result.stderr)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_rejects_catalogs_with_insert_restrictions_without_writing(self):
        from screenatlas.library import APPLICATION_ID, SCHEMA_VERSION

        schemas = {
            "check": ["""CREATE TABLE screenshots (
                id INTEGER PRIMARY KEY,
                relative_path TEXT NOT NULL CHECK (relative_path = 'blocked'),
                sha256 TEXT NOT NULL UNIQUE
            )"""],
            "trigger": ["""CREATE TABLE screenshots (
                id INTEGER PRIMARY KEY,
                relative_path TEXT NOT NULL,
                sha256 TEXT NOT NULL UNIQUE
            )""", """CREATE TRIGGER block_insert BEFORE INSERT ON screenshots
                       BEGIN SELECT RAISE(ABORT, 'blocked'); END"""],
            "additional unique index": ["""CREATE TABLE screenshots (
                id INTEGER PRIMARY KEY,
                relative_path TEXT NOT NULL,
                sha256 TEXT NOT NULL UNIQUE
            )""", "CREATE UNIQUE INDEX path_idx ON screenshots(relative_path)"],
        }
        catalog = self.root / "catalog.sqlite3"
        for name, statements in schemas.items():
            with self.subTest(schema=name):
                with closing(sqlite3.connect(catalog)) as db, db:
                    db.execute(f"PRAGMA application_id = {APPLICATION_ID}")
                    db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
                    db.execute(statements[0])
                    db.execute("INSERT INTO screenshots VALUES (1, 'blocked', 'existing')")
                    for statement in statements[1:]:
                        db.execute(statement)
                before = catalog.read_bytes()
                for operation in (self.init, self.import_image):
                    result = operation()
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("incompatible screenshots schema", result.stderr)
                    self.assertEqual(catalog.read_bytes(), before)
                    self.assertEqual(list(self.root.iterdir()), [catalog])
                catalog.unlink()

    def test_rejects_non_png_content_without_changing_library(self):
        self.assertEqual(self.init().returncode, 0)
        self.source.write_bytes(b"this is not a PNG")
        before = (self.root / "catalog.sqlite3").read_bytes()

        result = self.import_image()

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("valid PNG", result.stderr)
        self.assertEqual(list(self.root.iterdir()), [self.root / "catalog.sqlite3"])
        self.assertEqual((self.root / "catalog.sqlite3").read_bytes(), before)

    def test_copies_png_to_a_deterministic_path_and_records_its_sha256(self):
        self.assertEqual(self.init().returncode, 0)
        digest = hashlib.sha256(PNG_BYTES).hexdigest()

        result = self.import_image()

        self.assertEqual(result.returncode, 0, result.stderr)
        relative_path = f"screens/{digest}.png"
        image = self.root / relative_path
        self.assertEqual(image.read_bytes(), PNG_BYTES)
        with closing(sqlite3.connect(self.root / "catalog.sqlite3")) as db:
            self.assertEqual(
                db.execute("SELECT relative_path, sha256 FROM screenshots").fetchall(),
                [(relative_path, digest)],
            )
            self.assertEqual(db.execute("SELECT width, height, file_type FROM screenshot_metadata").fetchone(), (1, 1, "PNG"))

    def test_duplicate_bytes_are_idempotent(self):
        self.assertEqual(self.init().returncode, 0)
        self.assertEqual(self.import_image().returncode, 0)
        with closing(sqlite3.connect(self.root / "catalog.sqlite3")) as db, db:
            db.execute("UPDATE screenshot_metadata SET notes = 'preserve', width = 99")

        result = self.import_image()

        self.assertEqual(result.returncode, 0, result.stderr)
        images = list((self.root / "screens").iterdir())
        self.assertEqual(len(images), 1)
        with closing(sqlite3.connect(self.root / "catalog.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM screenshots").fetchone(), (1,))
            self.assertEqual(db.execute("SELECT notes, width FROM screenshot_metadata").fetchone(), ("preserve", 99))

    def test_metadata_insert_failure_rolls_back_catalog_and_retry_reuses_file(self):
        from screenatlas import importer

        self.assertEqual(self.init().returncode, 0)
        real_open = importer._open_writable_catalog
        def open_with_failure(root):
            db = real_open(root)
            db.execute("""CREATE TEMP TRIGGER fail_metadata BEFORE INSERT ON screenshot_metadata
                       BEGIN SELECT RAISE(ABORT, 'simulated metadata failure'); END""")
            return db
        with patch.object(importer, "_open_writable_catalog", side_effect=open_with_failure):
            with self.assertRaisesRegex(sqlite3.IntegrityError, "simulated metadata failure"):
                importer.import_png(self.root, self.source)
        with closing(sqlite3.connect(self.root / "catalog.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM screenshots").fetchone(), (0,))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM screenshot_metadata").fetchone(), (0,))
        image = next((self.root / "screens").iterdir())
        self.assertEqual(image.read_bytes(), PNG_BYTES)
        self.assertTrue(importer.import_png(self.root, self.source))
        with closing(sqlite3.connect(self.root / "catalog.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT width, height, file_type FROM screenshot_metadata").fetchone(), (1, 1, "PNG"))

    def test_large_folder_with_spaces_and_distinct_pngs(self):
        folder = self.root.parent / "source files with spaces"
        folder.mkdir()
        library = self.root.parent / "library with spaces"
        library.mkdir()
        self.root = library
        self.assertEqual(self.init().returncode, 0)
        for index in range(250):
            payload = f"index\0{index}".encode()
            chunk = len(payload).to_bytes(4, "big") + b"tEXt" + payload
            chunk += (zlib.crc32(b"tEXt" + payload) & 0xffffffff).to_bytes(4, "big")
            (folder / f"image {index:03}.PNG").write_bytes(PNG_BYTES[:-12] + chunk + PNG_BYTES[-12:])
        (folder / "duplicate.png").write_bytes(PNG_BYTES)
        (folder / "duplicate copy.png").write_bytes(PNG_BYTES)
        (folder / "corrupt.png").write_bytes(b"not a png")
        nested = folder / "nested"
        nested.mkdir()
        (nested / "ignored.png").write_bytes(PNG_BYTES)
        result = self.import_folder(folder)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout.splitlines()[-1], "Summary: imported=251, duplicate=1, skipped=0, failed=1")
        with closing(sqlite3.connect(self.root / "catalog.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM screenshots").fetchone(), (251,))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM screenshot_metadata WHERE width=1 AND height=1 AND file_type='PNG'").fetchone(), (251,))
        self.assertEqual((nested / "ignored.png").read_bytes(), PNG_BYTES)

    def test_racing_different_target_is_preserved_without_a_catalog_row(self):
        from screenatlas import importer

        self.assertEqual(self.init().returncode, 0)
        digest = hashlib.sha256(PNG_BYTES).hexdigest()
        target = self.root / "screens" / f"{digest}.png"
        winner = b"another writer's file"
        publication_method = "rename" if importer.os.name == "nt" else "hardlink_to"
        real_publish = getattr(Path, publication_method)

        def winner_appears_before_publish(*arguments):
            # ``staged.rename(target)`` takes the destination second; on POSIX
            # ``target.hardlink_to(staged)`` is called as the bound form
            # ``target.hardlink_to(staged)`` whose first argument is the target.
            occupied = arguments[1] if importer.os.name == "nt" else arguments[0]
            if Path(occupied) == target:
                target.write_bytes(winner)
                raise FileExistsError(occupied)
            return real_publish(*arguments)

        with patch.object(Path, publication_method, winner_appears_before_publish):
            with self.assertRaisesRegex(ValueError, "already occupied"):
                importer.import_png(self.root, self.source)

        self.assertEqual(target.read_bytes(), winner)
        with closing(sqlite3.connect(self.root / "catalog.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT * FROM screenshots").fetchall(), [])
        self.assertEqual(list((self.root / "screens").glob(".screenatlas-import-*")), [])

    def test_existing_matching_target_is_idempotently_cataloged(self):
        from screenatlas.importer import import_png

        self.assertEqual(self.init().returncode, 0)
        digest = hashlib.sha256(PNG_BYTES).hexdigest()
        target = self.root / "screens" / f"{digest}.png"
        target.parent.mkdir()
        target.write_bytes(PNG_BYTES)

        import_png(self.root, self.source)

        with closing(sqlite3.connect(self.root / "catalog.sqlite3")) as db:
            self.assertEqual(
                db.execute("SELECT relative_path, sha256 FROM screenshots").fetchall(),
                [(f"screens/{digest}.png", digest)],
            )

    def test_copy_failure_rolls_back_the_catalog_row(self):
        from screenatlas.importer import import_png

        self.assertEqual(self.init().returncode, 0)
        with patch("screenatlas.importer._publish_image", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(OSError, "disk full"):
                import_png(self.root, self.source)

        with closing(sqlite3.connect(self.root / "catalog.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT * FROM screenshots").fetchall(), [])
        self.assertEqual(list((self.root / "screens").iterdir()), [])

    def test_staging_write_flush_and_close_failures_leave_no_temporary_file(self):
        from screenatlas import importer

        self.assertEqual(self.init().returncode, 0)
        screens = self.root / "screens"
        screens.mkdir()
        real_temporary_file = importer.NamedTemporaryFile

        for operation in ("write", "flush", "close"):
            with self.subTest(operation=operation):
                class FailingStage:
                    def __init__(self):
                        self.file = real_temporary_file(dir=screens, prefix=".screenatlas-import-", delete=False)
                        self.name = self.file.name

                    def write(self, data):
                        if operation == "write":
                            raise OSError("write failed")
                        return self.file.write(data)

                    def flush(self):
                        if operation == "flush":
                            raise OSError("flush failed")
                        return self.file.flush()

                    def fileno(self):
                        return self.file.fileno()

                    def close(self):
                        self.file.close()
                        if operation == "close":
                            raise OSError("close failed")

                    def __enter__(self):
                        return self

                    def __exit__(self, *args):
                        self.close()

                with patch("screenatlas.importer.NamedTemporaryFile", return_value=FailingStage()):
                    with self.assertRaisesRegex(OSError, f"{operation} failed"):
                        importer.import_png(self.root, self.source)
                self.assertEqual(list(screens.glob(".screenatlas-import-*")), [])

    def test_writable_open_does_not_recreate_a_disappeared_catalog(self):
        from screenatlas import importer

        self.assertEqual(self.init().returncode, 0)
        catalog = self.root / "catalog.sqlite3"
        real_connect = sqlite3.connect

        def remove_before_writable_open(database, *args, **kwargs):
            if "mode=rw" in str(database):
                catalog.unlink()
            return real_connect(database, *args, **kwargs)

        with patch.object(sqlite3, "connect", side_effect=remove_before_writable_open):
            with self.assertRaises(sqlite3.Error):
                importer.import_png(self.root, self.source)
        self.assertFalse(catalog.exists())

    def test_writable_open_rejects_a_replaced_catalog(self):
        from screenatlas import importer

        self.assertEqual(self.init().returncode, 0)
        catalog = self.root / "catalog.sqlite3"
        replacement = self.root / "replacement.sqlite3"
        replacement.write_bytes(b"not a catalog")
        real_connect = sqlite3.connect

        def replace_before_writable_open(database, *args, **kwargs):
            if "mode=rw" in str(database):
                catalog.unlink()
                replacement.replace(catalog)
            return real_connect(database, *args, **kwargs)

        with patch.object(sqlite3, "connect", side_effect=replace_before_writable_open):
            with self.assertRaisesRegex(ValueError, "changed"):
                importer.import_png(self.root, self.source)
        self.assertEqual(catalog.read_bytes(), b"not a catalog")

    def test_two_process_duplicate_imports_converge_to_one_row_and_file(self):
        self.assertEqual(self.init().returncode, 0)
        ready = self.root.parent / "ready"
        gate = self.root.parent / "gate"
        script = """
import os
import sys
from pathlib import Path
from screenatlas.importer import import_png
ready, gate, root, source = map(Path, sys.argv[1:])
ready.touch()
while not gate.exists():
    pass
import_png(root, source)
"""
        processes = [
            subprocess.Popen(
                [sys.executable, "-B", "-c", script, str(ready.with_name(f"ready-{number}")), str(gate), str(self.root), str(self.source)],
                cwd=REPO_ROOT,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            for number in range(2)
        ]
        deadline = time.monotonic() + 10
        while not all(ready.with_name(f"ready-{number}").exists() for number in range(2)):
            self.assertLess(time.monotonic(), deadline, "workers did not reach synchronization gate")
            time.sleep(.01)
        gate.touch()
        results = [process.communicate(timeout=10) for process in processes]
        self.assertEqual([process.returncode for process in processes], [0, 0], results)
        digest = hashlib.sha256(PNG_BYTES).hexdigest()
        target = self.root / "screens" / f"{digest}.png"
        self.assertEqual(target.read_bytes(), PNG_BYTES)
        with closing(sqlite3.connect(self.root / "catalog.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM screenshots").fetchone(), (1,))

    def test_retry_recovers_after_crash_between_publication_and_db_commit(self):
        self.assertEqual(self.init().returncode, 0)
        script = """
import os
import sys
from pathlib import Path
from screenatlas import importer
real_publish = importer._publish_image
def publish_then_crash(staged, target):
    real_publish(staged, target)
    os._exit(79)
importer._publish_image = publish_then_crash
importer.import_png(Path(sys.argv[1]), Path(sys.argv[2]))
"""
        interrupted = subprocess.run(
            [sys.executable, "-B", "-c", script, str(self.root), str(self.source)],
            cwd=REPO_ROOT, capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(interrupted.returncode, 79, interrupted.stderr)
        self.assertEqual(self.import_image().returncode, 0)
        with closing(sqlite3.connect(self.root / "catalog.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM screenshots").fetchone(), (1,))

    def test_rejects_invalid_png_semantics(self):
        self.assertEqual(self.init().returncode, 0)

        def chunk(kind, payload):
            return (len(payload).to_bytes(4, "big") + kind + payload +
                    (zlib.crc32(kind + payload) & 0xffffffff).to_bytes(4, "big"))

        ihdr = bytearray(PNG_BYTES[16:29])
        cases = {
            "zero width": chunk(b"IHDR", b"\0\0\0\0" + bytes(ihdr[4:])),
            "bad color-depth": chunk(b"IHDR", bytes(ihdr[:8]) + b"\x01\x02\0\0\0"),
            "duplicate IHDR": PNG_BYTES[8:33] + PNG_BYTES[8:],
            "bad IDAT zlib": PNG_BYTES[:41] + chunk(b"IDAT", b"broken") + PNG_BYTES[-12:],
            "IDAT interrupted": PNG_BYTES[:41] + chunk(b"tEXt", b"x") + PNG_BYTES[41:],
        }
        for name, replacement in cases.items():
            with self.subTest(name=name):
                if name in ("zero width", "bad color-depth"):
                    data = PNG_BYTES[:8] + replacement + PNG_BYTES[33:]
                elif name == "duplicate IHDR":
                    data = PNG_BYTES[:8] + replacement
                elif name == "bad IDAT zlib":
                    data = replacement
                else:
                    data = replacement
                self.source.write_bytes(data)
                result = self.import_image()
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("valid PNG", result.stderr)


if __name__ == "__main__":
    unittest.main()
