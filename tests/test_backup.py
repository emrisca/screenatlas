from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from screenatlas import library
from screenatlas.backup import backup_library, restore_backup, verify_backup
from screenatlas.browse import read_screenshots


class BackupTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.base = Path(temp)
        self.root = self.base / "library"
        self.root.mkdir()
        library.init_catalog(self.root)
        self.catalog = self.root / "catalog.sqlite3"
        self.images = []
        for name in ("home", "checkout"):
            data = f"managed image bytes for {name}".encode()
            digest = hashlib.sha256(data).hexdigest()
            (self.root / "screens").mkdir(exist_ok=True)
            (self.root / "screens" / f"{digest}.png").write_bytes(data)
            self.images.append((data, digest))
        with closing(sqlite3.connect(self.catalog)) as db, db:
            for index, (_, digest) in enumerate(self.images, start=1):
                db.execute("INSERT INTO screenshots VALUES (?, ?, ?)", (index, f"screens/{digest}.png", digest))
            db.execute("INSERT INTO tags VALUES (1, 'login')")

    def test_backup_copies_catalog_and_images_and_verifies(self):
        destination = self.base / "backup"
        manifest = backup_library(self.root, destination)
        self.assertEqual(manifest["screenshots"], 2)
        self.assertTrue((destination / "catalog.sqlite3").is_file())
        self.assertTrue((destination / "manifest.json").is_file())
        for data, digest in self.images:
            self.assertEqual((destination / "screens" / f"{digest}.png").read_bytes(), data)
        with closing(sqlite3.connect(destination / "catalog.sqlite3")) as db:
            self.assertEqual(db.execute("SELECT id, sha256 FROM screenshots ORDER BY id").fetchall(),
                             [(1, self.images[0][1]), (2, self.images[1][1])])
        self.assertEqual(verify_backup(destination)["screenshots"], 2)
        self.assertEqual((self.root / "catalog.sqlite3").read_bytes(), self.catalog.read_bytes())

    def test_verify_detects_tampered_or_missing_files(self):
        destination = self.base / "backup"
        backup_library(self.root, destination)
        image = destination / "screens" / f"{self.images[0][1]}.png"
        image.write_bytes(b"tampered")
        with self.assertRaisesRegex(ValueError, "does not match the manifest"):
            verify_backup(destination)
        image.unlink()
        with self.assertRaisesRegex(ValueError, "missing"):
            verify_backup(destination)
        backup_library(self.root, self.base / "backup2")
        catalog = self.base / "backup2" / "catalog.sqlite3"
        catalog.write_bytes(b"tampered")
        with self.assertRaisesRegex(ValueError, "catalog"):
            verify_backup(self.base / "backup2")
        manifest = json.loads((self.base / "backup2" / "manifest.json").read_text(encoding="utf-8"))
        self.assertIn("catalog_sha256", manifest)

    def test_manifest_count_and_shape_are_checked(self):
        destination = self.base / "backup"
        backup_library(self.root, destination)
        manifest_path = destination / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["screenshots"] = 3
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "count"):
            verify_backup(destination)
        manifest_path.write_text(json.dumps({**manifest, "backup_version": 99}), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "unsupported"):
            verify_backup(destination)
        with self.assertRaisesRegex(ValueError, "not a ScreenAtlas backup"):
            verify_backup(self.base / "missing")

    def test_destination_must_be_new_empty_and_outside_library(self):
        occupied = self.base / "occupied"
        occupied.mkdir()
        (occupied / "keep.txt").write_text("keep", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "new or empty"):
            backup_library(self.root, occupied)
        with self.assertRaisesRegex(ValueError, "outside the library"):
            backup_library(self.root, self.root / "nested")
        self.assertEqual((occupied / "keep.txt").read_text(encoding="utf-8"), "keep")
        self.assertFalse((self.root / "nested").exists())

    def test_destination_symlink_cannot_point_inside_the_library(self):
        link = self.base / "library-link"
        try:
            link.symlink_to(self.root, target_is_directory=True)
        except OSError as exc:
            if getattr(exc, "winerror", None) == 1314:
                self.skipTest("Windows does not grant symlink creation privilege")
            raise
        with self.assertRaisesRegex(ValueError, "outside the library"):
            backup_library(self.root, link)
        self.assertEqual(sorted(path.name for path in self.root.iterdir()),
                         ["catalog.sqlite3", "screens"])

    def test_restore_destination_symlink_cannot_point_inside_the_backup(self):
        destination = self.base / "backup"
        backup_library(self.root, destination)
        link = self.base / "backup-link"
        try:
            link.symlink_to(destination, target_is_directory=True)
        except OSError as exc:
            if getattr(exc, "winerror", None) == 1314:
                self.skipTest("Windows does not grant symlink creation privilege")
            raise
        with self.assertRaisesRegex(ValueError, "outside the backup"):
            restore_backup(destination, link)

    def test_restore_recreates_a_usable_library(self):
        destination = self.base / "backup"
        backup_library(self.root, destination)
        restored = self.base / "restored library"
        restored.mkdir()
        result = restore_backup(destination, restored)
        self.assertEqual(result["screenshots"], 2)
        self.assertFalse((restored / "manifest.json").exists())
        self.assertEqual((restored / "catalog.sqlite3").read_bytes(),
                         (destination / "catalog.sqlite3").read_bytes())
        self.assertEqual(read_screenshots(restored), read_screenshots(self.root))
        for data, digest in self.images:
            self.assertEqual((restored / "screens" / f"{digest}.png").read_bytes(), data)

    def test_restore_refuses_unsafe_destinations_and_bad_backups(self):
        destination = self.base / "backup"
        backup_library(self.root, destination)
        occupied = self.base / "occupied"
        occupied.mkdir()
        (occupied / "keep.txt").write_text("keep", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "new or empty"):
            restore_backup(destination, occupied)
        with self.assertRaisesRegex(ValueError, "outside the backup"):
            restore_backup(destination, destination / "inside")
        nested = self.base / "container"
        nested.mkdir()
        inner = nested / "backup"
        backup_library(self.root, inner)
        with self.assertRaisesRegex(ValueError, "outside the backup"):
            restore_backup(inner, nested)

        corrupt = self.base / "corrupt"
        backup_library(self.root, corrupt)
        (corrupt / "screens" / f"{self.images[0][1]}.png").write_bytes(b"tampered")
        target = self.base / "should-not-exist"
        with self.assertRaisesRegex(ValueError, "does not match the manifest"):
            restore_backup(corrupt, target)
        self.assertFalse(target.exists())

    def test_restore_version_one_library(self):
        old = self.base / "old"
        old.mkdir()
        data = b"version one managed image"
        digest = hashlib.sha256(data).hexdigest()
        (old / "screens").mkdir()
        (old / "screens" / f"{digest}.png").write_bytes(data)
        with closing(sqlite3.connect(old / "catalog.sqlite3")) as db, db:
            db.execute(library.SCREENSHOTS_DDL)
            db.execute(f"PRAGMA application_id = {library.APPLICATION_ID}")
            db.execute("PRAGMA user_version = 1")
            db.execute("INSERT INTO screenshots VALUES (1, ?, ?)", (f"screens/{digest}.png", digest))
        destination = self.base / "old-backup"
        backup_library(old, destination)
        restored = self.base / "old-restored"
        self.assertEqual(restore_backup(destination, restored)["screenshots"], 1)
        self.assertEqual((restored / "catalog.sqlite3").read_bytes(),
                         (destination / "catalog.sqlite3").read_bytes())
        self.assertEqual(read_screenshots(restored)[0]["sha256"], digest)

    def test_version_one_library_backup_copies_managed_images(self):
        old = self.base / "old"
        old.mkdir()
        data = b"version one managed image"
        digest = hashlib.sha256(data).hexdigest()
        (old / "screens").mkdir()
        (old / "screens" / f"{digest}.png").write_bytes(data)
        with closing(sqlite3.connect(old / "catalog.sqlite3")) as db, db:
            db.execute(library.SCREENSHOTS_DDL)
            db.execute(f"PRAGMA application_id = {library.APPLICATION_ID}")
            db.execute("PRAGMA user_version = 1")
            db.execute("INSERT INTO screenshots VALUES (1, ?, ?)", (f"screens/{digest}.png", digest))
        destination = self.base / "old-backup"
        manifest = backup_library(old, destination)
        self.assertEqual(manifest["screenshots"], 1)
        self.assertEqual(manifest["files"], {f"screens/{digest}.png": digest})
        self.assertEqual((destination / "screens" / f"{digest}.png").read_bytes(), data)
        self.assertTrue((destination / "catalog.sqlite3").is_file())
        self.assertEqual(verify_backup(destination)["screenshots"], 1)
