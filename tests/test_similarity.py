from contextlib import closing
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from screenatlas import library


REPO_ROOT = Path(__file__).resolve().parents[1]
PIL_AVAILABLE = importlib.util.find_spec("PIL") is not None


@unittest.skipUnless(PIL_AVAILABLE, "optional Pillow is not installed")
class SimilarityTests(unittest.TestCase):
    def setUp(self):
        self.temp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(self.temp) / "library"
        self.root.mkdir()
        library.init_catalog(self.root)
        (self.root / "screens").mkdir()

    def add(self, identifier, image):
        output = io.BytesIO()
        image.save(output, format="PNG")
        data = output.getvalue()
        digest = hashlib.sha256(data).hexdigest()
        path = self.root / "screens" / f"{digest}.png"
        path.write_bytes(data)
        with closing(sqlite3.connect(self.root / "catalog.sqlite3")) as db, db:
            db.execute("INSERT INTO screenshots VALUES (?, ?, ?)", (identifier, f"screens/{digest}.png", digest))
        return path

    def command(self, *args):
        return subprocess.run([sys.executable, "-B", "-m", "screenatlas", *map(str, args)],
                              cwd=REPO_ROOT, capture_output=True, text=True)

    def test_rank_order_limit_and_unchanged_catalog(self):
        from PIL import Image
        reference = Image.new("RGB", (9, 8))
        reference.putdata([(x * 20, x * 20, x * 20) for y in range(8) for x in range(9)])
        inverse = Image.new("RGB", (9, 8))
        inverse.putdata([(255 - x * 20,) * 3 for y in range(8) for x in range(9)])
        other = reference.copy()
        other.putpixel((0, 0), (1, 1, 1))
        near = reference.copy()
        near.putpixel((0, 0), (2, 2, 2))
        self.add(1, reference)
        self.add(7, other)
        self.add(3, near)
        self.add(2, inverse)
        catalog = self.root / "catalog.sqlite3"
        before = catalog.read_bytes()
        result = self.command("similar", self.root, 1, "--limit", 2)
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = json.loads(result.stdout)
        self.assertEqual([r["id"] for r in rows], [3, 7])
        self.assertEqual([r["distance"] for r in rows], [0, 0])
        self.assertEqual(catalog.read_bytes(), before)
        for args in (("similar", self.root, 100), ("similar", self.root, 1, "--limit", 101), ("similar", self.root, 1, "--limit", 0)):
            self.assertNotEqual(self.command(*args).returncode, 0)

    def test_rejects_invalid_path_missing_and_corrupt(self):
        from PIL import Image
        first = self.add(1, Image.new("RGB", (9, 8), "red"))
        second = self.add(2, Image.new("RGB", (9, 8), "blue"))
        catalog = self.root / "catalog.sqlite3"
        with closing(sqlite3.connect(catalog)) as db, db:
            db.execute("UPDATE screenshots SET relative_path = '../outside.png' WHERE id = 2")
        result = self.command("similar", self.root, 1)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("invalid managed image path", result.stderr)
        with closing(sqlite3.connect(catalog)) as db, db:
            db.execute("UPDATE screenshots SET relative_path = ? WHERE id = 2", (f"screens/{second.name}",))
        second.write_bytes(b"bad image")
        result = self.command("similar", self.root, 1)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("screenshot 2", result.stderr)
        second.unlink()
        result = self.command("similar", self.root, 1)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("screenshot 2", result.stderr)
        self.assertTrue(first.exists())

    def test_rejects_reparse_point_before_reading(self):
        from PIL import Image
        from screenatlas import similarity
        path = self.add(1, Image.new("RGB", (9, 8), "red"))
        actual_lstat = Path.lstat
        def fake_lstat(target, *args, **kwargs):
            if target == path:
                return SimpleNamespace(st_mode=stat.S_IFREG, st_file_attributes=0x400)
            return actual_lstat(target, *args, **kwargs)
        with patch.object(Path, "lstat", fake_lstat), patch.object(similarity, "_read_folder_candidate") as read:
            with self.assertRaisesRegex(ValueError, "link or not a regular file"):
                similarity.find_similar(self.root, 1)
            read.assert_not_called()

    def test_missing_optional_dependency_reports_install_instruction(self):
        from PIL import Image
        self.add(1, Image.new("RGB", (9, 8), "red"))
        result = subprocess.run([sys.executable, "-S", "-B", "-m", "screenatlas", "similar", str(self.root), "1"],
                                cwd=REPO_ROOT, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("visual similarity requires Pillow", result.stderr)

    def test_rejects_linked_screens_directory_before_reading(self):
        from PIL import Image
        from screenatlas import similarity
        self.add(1, Image.new("RGB", (9, 8), "red"))
        screens = self.root / "screens"
        actual_lstat = Path.lstat
        def fake_lstat(target, *args, **kwargs):
            if target == screens:
                return SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=0x400)
            return actual_lstat(target, *args, **kwargs)
        with patch.object(Path, "lstat", fake_lstat), patch.object(similarity, "_read_folder_candidate") as read:
            with self.assertRaisesRegex(ValueError, "image directory is a link"):
                similarity.find_similar(self.root, 1)
            read.assert_not_called()
