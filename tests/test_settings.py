import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from screenatlas import library
from screenatlas.settings import (library_status, load_library, load_settings, save_settings,
                                  select_library, selected_library, settings_path)
from screenatlas.setup import run_setup


REPO_ROOT = Path(__file__).resolve().parents[1]


class SettingsTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.base = Path(temp)
        self.library = self.base / "library"
        self.library.mkdir()
        self.settings = self.base / "config" / "settings.json"
        library.init_catalog(self.library)

    def test_settings_path_honors_override(self):
        with patch.dict(os.environ, {"SCREENATLAS_SETTINGS": str(self.settings)}):
            self.assertEqual(settings_path(), self.settings)
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("SCREENATLAS_SETTINGS", None)
            self.assertNotEqual(settings_path(), self.settings)

    def test_settings_round_trip_stores_only_the_library(self):
        self.assertIsNone(load_library(self.settings))
        select_library(self.library, self.settings)
        data = json.loads(self.settings.read_text(encoding="utf-8"))
        self.assertEqual(data, {"version": 1, "library": str(self.library)})
        self.assertEqual(load_library(self.settings), self.library)
        self.assertEqual(selected_library(self.settings), self.library)
        self.assertEqual(sorted(path.name for path in self.settings.parent.iterdir()), ["settings.json"])
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(self.settings.stat().st_mode), 0o600)

    def test_invalid_settings_are_reported_without_writing(self):
        self.settings.parent.mkdir(parents=True)
        for payload in ("[]", "not json", json.dumps({"version": 99, "library": "x"}),
                        json.dumps({"version": 1, "library": ""})):
            with self.subTest(payload=payload):
                self.settings.write_text(payload, encoding="utf-8")
                with self.assertRaises(ValueError):
                    load_settings(self.settings)
                self.assertEqual(self.settings.read_text(encoding="utf-8"), payload)

    def test_select_library_rejects_uninitialized_and_keeps_previous_choice(self):
        select_library(self.library, self.settings)
        before = self.settings.read_bytes()
        empty = self.base / "empty"
        empty.mkdir()
        with self.assertRaisesRegex(ValueError, "not a ScreenAtlas catalog"):
            select_library(empty, self.settings)
        self.assertEqual(self.settings.read_bytes(), before)
        self.assertFalse((self.library / "catalog.sqlite3").is_symlink())

    def test_status_distinguishes_missing_and_uninitialized_libraries(self):
        missing = self.base / "detached-drive" / "library"
        self.assertEqual(library_status(missing)["state"], "missing")
        self.assertEqual(library_status(missing)["detail"].count("drive"), 1)
        empty = self.base / "empty"
        empty.mkdir()
        self.assertEqual(library_status(empty)["state"], "uninitialized")
        self.assertEqual(library_status(self.library)["state"], "ready")

    def test_selected_library_reports_unavailable_drive(self):
        select_library(self.library, self.settings)
        self.library.rename(self.base / "unplugged")
        with self.assertRaisesRegex(ValueError, "library unavailable"):
            selected_library(self.settings)
        self.assertFalse((self.base / "unplugged" / "screens").exists())

    def test_save_settings_refuses_to_replace_a_directory(self):
        self.settings.mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, "regular file"):
            save_settings({"library": str(self.library)}, self.settings)

    def test_serve_without_a_selection_fails_cleanly(self):
        missing = self.base / "no-settings.json"
        env = {**os.environ, "SCREENATLAS_SETTINGS": str(missing)}
        result = subprocess.run([sys.executable, "-B", "-m", "screenatlas", "serve", "--port", "0"],
                                cwd=REPO_ROOT, capture_output=True, text=True, env=env)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("no library selected", result.stderr)
        self.assertFalse(missing.exists())


class SetupTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.base = Path(temp)
        self.settings = self.base / "config" / "settings.json"

    def setup_library(self, root, answer="y"):
        lines = []
        answers = iter([answer])
        result = run_setup(root, input_fn=lambda prompt: next(answers, ""), output=lines.append,
                           settings_file=self.settings)
        return result, lines

    def test_new_library_is_initialized_and_remembered(self):
        root = self.base / "new library"
        root.mkdir()
        result, lines = self.setup_library(root)
        self.assertEqual(result, root)
        self.assertTrue((root / "catalog.sqlite3").is_file())
        self.assertEqual(load_library(self.settings), root)
        self.assertIn("Initialized a new version 2 catalog", "\n".join(lines))
        self.assertEqual(self.settings.parent.joinpath("settings.json").name, "settings.json")

    def test_existing_library_is_opened_unchanged(self):
        root = self.base / "existing"
        root.mkdir()
        library.init_catalog(root)
        with open(root / "catalog.sqlite3", "rb") as file:
            before = file.read()
        result, lines = self.setup_library(root)
        self.assertEqual(result, root)
        with open(root / "catalog.sqlite3", "rb") as file:
            self.assertEqual(file.read(), before)
        self.assertIn("existing ScreenAtlas catalog", "\n".join(lines))

    def test_non_empty_folder_requires_confirmation(self):
        root = self.base / "occupied"
        root.mkdir()
        (root / "notes.txt").write_text("keep me", encoding="utf-8")
        result, lines = self.setup_library(root, answer="n")
        self.assertIsNone(result)
        self.assertFalse((root / "catalog.sqlite3").exists())
        self.assertFalse(self.settings.exists())
        self.assertIn("Setup cancelled", "\n".join(lines))

        result, _ = self.setup_library(root)
        self.assertEqual(result, root)
        self.assertTrue((root / "catalog.sqlite3").is_file())
        self.assertEqual((root / "notes.txt").read_text(encoding="utf-8"), "keep me")

    def test_missing_folder_is_only_created_after_confirmation(self):
        root = self.base / "missing" / "library"
        result, lines = self.setup_library(root, answer="n")
        self.assertIsNone(result)
        self.assertFalse(root.exists())
        self.assertFalse(self.settings.exists())

        root.parent.mkdir()
        result, _ = self.setup_library(root, answer="y")
        self.assertEqual(result, root)
        self.assertTrue((root / "catalog.sqlite3").is_file())

    def test_foreign_catalog_is_refused_without_confirmation(self):
        root = self.base / "foreign"
        root.mkdir()
        (root / "catalog.sqlite3").write_bytes(b"not a catalog")
        answers = iter(["y", "y", "y"])
        with self.assertRaisesRegex(ValueError, "not a ScreenAtlas catalog"):
            run_setup(root, input_fn=lambda prompt: next(answers, ""), output=lambda line: None,
                      settings_file=self.settings)
        self.assertEqual((root / "catalog.sqlite3").read_bytes(), b"not a catalog")
        self.assertFalse(self.settings.exists())

    def test_blank_path_cancels_without_touching_disk(self):
        lines = []
        result = run_setup(None, input_fn=lambda prompt: "", output=lines.append, settings_file=self.settings)
        self.assertIsNone(result)
        self.assertFalse(self.settings.exists())
        self.assertIn("Setup cancelled", "\n".join(lines))
