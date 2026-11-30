from contextlib import closing
import base64
import hashlib
import http.client
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import zlib

from screenatlas import library
from screenatlas.capture import capture_server


REPO_ROOT = Path(__file__).resolve().parents[1]
PNG_BYTES = bytes.fromhex(
    "89504e470d0a1a0a"
    "0000000d49484452000000010000000108060000001f15c489"
    "0000000c4944415478da63f8cfc0000003010100f7034143"
    "0000000049454e44ae426082"
)


class CaptureTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.base = Path(temp)
        self.root = self.base / "library with spaces"
        self.root.mkdir()
        library.init_catalog(self.root)
        self.catalog = self.root / "catalog.sqlite3"
        self.start_server(self.root)

    def start_server(self, root):
        server = capture_server(root, 0)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.server, self.port, self.token = server, port, server.token
        self.addCleanup(self.stop_server, server, thread)
        return server

    @staticmethod
    def stop_server(server, thread):
        server.shutdown()
        server.server_close()
        thread.join(5)

    def request(self, method, path, body=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        connection.request(method, path, body=body, headers=headers or {})
        response = connection.getresponse()
        data = response.read()
        connection.close()
        return response, data

    def capture(self, overrides=None, token=None, content_type="application/json"):
        payload = {
            "image": base64.b64encode(PNG_BYTES).decode("ascii"),
            "url": "https://example.test/checkout",
            "title": "Checkout",
            "full_page": False,
            "tags": ["checkout", "mobile"],
            "notes": "Look at the cart",
        }
        payload.update(overrides or {})
        headers = {"Content-Type": content_type,
                   "X-ScreenAtlas-Token": self.token if token is None else token}
        return self.request("POST", "/capture", body=json.dumps(payload), headers=headers)

    def rows(self):
        with closing(sqlite3.connect(self.catalog)) as db:
            return db.execute("SELECT id, relative_path, sha256 FROM screenshots ORDER BY id").fetchall()

    def test_pair_issues_a_run_scoped_token_without_cors_headers(self):
        response, data = self.request("GET", "/capture/pair")
        self.assertEqual(response.status, 200, data)
        payload = json.loads(data)
        self.assertEqual(payload["token"], self.token)
        self.assertGreaterEqual(len(payload["token"]), 32)
        self.assertEqual(payload["library"], str(self.root))
        self.assertIsNone(response.getheader("Access-Control-Allow-Origin"))

        response, data = self.request("GET", "/capture/health")
        self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(data)["status"], "ok")

        second = capture_server(self.root, 0)
        try:
            self.assertNotEqual(second.token, self.token)
        finally:
            second.server_close()

    def test_capture_imports_a_png_and_saves_provenance_and_metadata(self):
        response, data = self.capture()
        self.assertEqual(response.status, 200, data)
        result = json.loads(data)
        self.assertEqual(result["status"], "imported")
        self.assertEqual((result["width"], result["height"]), (1, 1))
        self.assertEqual(result["url"], "https://example.test/checkout")
        digest = hashlib.sha256(PNG_BYTES).hexdigest()
        self.assertEqual(result["sha256"], digest)
        self.assertEqual((self.root / "screens" / f"{digest}.png").read_bytes(), PNG_BYTES)

        with closing(sqlite3.connect(self.catalog)) as db:
            self.assertEqual(db.execute("SELECT id, relative_path, sha256 FROM screenshots").fetchall(),
                             [(result["id"], f"screens/{digest}.png", digest)])
            self.assertEqual(
                db.execute("SELECT notes, width, height, file_type FROM screenshot_metadata "
                           "WHERE screenshot_id = ?", (result["id"],)).fetchone(),
                ("Look at the cart", 1, 1, "PNG"))
            self.assertEqual([row[0] for row in db.execute(
                "SELECT t.name FROM screenshot_tags st JOIN tags t ON t.id = st.tag_id "
                "WHERE st.screenshot_id = ? ORDER BY t.name", (result["id"],))],
                ["checkout", "mobile"])
            url, captured_at, note = db.execute(
                "SELECT source_url, captured_at, notes FROM provenance WHERE screenshot_id = ?",
                (result["id"],)).fetchone()
        self.assertEqual(url, "https://example.test/checkout")
        self.assertRegex(captured_at, r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
        self.assertIn('"Checkout"', note)
        self.assertIn("1x1 px viewport", note)

    def test_full_page_capture_records_its_kind_and_accepts_no_optional_fields(self):
        response, data = self.capture({"full_page": True, "title": None,
                                       "tags": None, "notes": None})
        self.assertEqual(response.status, 200, data)
        result = json.loads(data)
        self.assertTrue(result["full_page"])
        with closing(sqlite3.connect(self.catalog)) as db:
            note = db.execute("SELECT notes FROM provenance WHERE screenshot_id = ?",
                              (result["id"],)).fetchone()[0]
            self.assertEqual(db.execute("SELECT notes FROM screenshot_metadata").fetchone(), (None,))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM tags").fetchone(), (0,))
        self.assertIn("untitled page", note)
        self.assertIn("1x1 px full page", note)

    def test_duplicate_capture_is_reported_without_changing_the_catalog(self):
        first = json.loads(self.capture()[1])
        response, data = self.capture({"notes": "different", "tags": ["new"]})
        self.assertEqual(response.status, 200, data)
        self.assertEqual(json.loads(data),
                         {"status": "duplicate", "id": first["id"], "sha256": first["sha256"]})
        with closing(sqlite3.connect(self.catalog)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM screenshots").fetchone(), (1,))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM provenance").fetchone(), (1,))
            self.assertEqual(db.execute("SELECT notes FROM screenshot_metadata").fetchone(),
                             ("Look at the cart",))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM tags").fetchone(), (2,))

    def test_capture_requires_the_issued_token(self):
        for token in ("", "wrong", self.token + "x"):
            with self.subTest(token=token):
                response, data = self.capture(token=token)
                self.assertEqual(response.status, 401, data)
                self.assertEqual(json.loads(data)["error"], "capture failed")
        payload = base64.b64encode(PNG_BYTES).decode("ascii")
        response, data = self.request("POST", "/capture", body=json.dumps({"image": payload}),
                                      headers={"Content-Type": "application/json"})
        self.assertEqual(response.status, 401, data)
        self.assertEqual(self.rows(), [])
        self.assertFalse((self.root / "screens").exists())

    def test_only_loopback_hosts_are_served(self):
        for path in ("/capture/pair", "/capture/health"):
            with self.subTest(path=path):
                response, _ = self.request("GET", path, headers={"Host": "evil.example"})
                self.assertEqual(response.status, 403)
        response, _ = self.request("POST", "/capture",
                                   headers={"Host": "evil.example",
                                            "Content-Type": "application/json",
                                            "X-ScreenAtlas-Token": self.token})
        self.assertEqual(response.status, 403)
        self.assertEqual(self.rows(), [])

    def test_invalid_fields_and_truncated_images_are_rejected_without_writes(self):
        cases = {
            "not base64": {"image": "!!!!"},
            "not a png": {"image": base64.b64encode(b"not a png").decode("ascii")},
            "truncated png": {"image": base64.b64encode(PNG_BYTES[:-12]).decode("ascii")},
            "missing url": {"url": None},
            "empty url": {"url": "   "},
            "unsupported scheme": {"url": "javascript:alert(1)"},
            "control character": {"title": "bad\x00title"},
            "tags not a list": {"tags": "checkout"},
            "empty tag": {"tags": ["ok", ""]},
            "too many tags": {"tags": [f"tag{index}" for index in range(21)]},
            "full_page not a bool": {"full_page": "yes"},
            "viewport mismatch": {"viewport_width": 2, "viewport_height": 1},
            "negative viewport": {"viewport_width": -1},
            "long notes": {"notes": "x" * 4001},
        }
        for name, override in cases.items():
            with self.subTest(case=name):
                response, data = self.capture(override)
                self.assertEqual(response.status, 400, (name, data))
        self.assertEqual(self.rows(), [])
        self.assertFalse((self.root / "screens").exists())

    def test_body_size_limit_and_content_type_are_enforced(self):
        from screenatlas import capture as module

        response, data = self.capture(content_type="text/plain")
        self.assertEqual(response.status, 415, data)
        with patch.object(module, "MAX_IMAGE_BYTES", 10):
            response, data = self.capture()
        self.assertEqual(response.status, 413, data)
        with patch.object(module, "MAX_REQUEST_BYTES", 10):
            response, data = self.capture()
        self.assertEqual(response.status, 413, data)
        self.assertEqual(self.rows(), [])

    def test_capture_requires_a_version_two_catalog(self):
        old = self.base / "old"
        old.mkdir()
        with closing(sqlite3.connect(old / "catalog.sqlite3")) as db, db:
            db.execute(library.SCREENSHOTS_DDL)
            db.execute(f"PRAGMA application_id = {library.APPLICATION_ID}")
            db.execute("PRAGMA user_version = 1")
        self.start_server(old)
        response, data = self.capture()
        self.assertEqual(response.status, 409, data)
        self.assertIn("version 2", json.loads(data)["detail"])
        self.assertEqual(list(old.iterdir()), [old / "catalog.sqlite3"])

    def test_extension_manifest_requests_only_capture_permissions(self):
        extension = REPO_ROOT / "browser-extension"
        manifest = json.loads((extension / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["manifest_version"], 3)
        self.assertEqual(set(manifest["permissions"]), {"activeTab", "debugger"})
        self.assertEqual(manifest["host_permissions"], ["http://127.0.0.1/*"])
        self.assertNotIn("content_scripts", manifest)
        self.assertEqual(manifest["action"]["default_popup"], "popup.html")
        self.assertTrue((extension / "popup.html").is_file())
        script = (extension / "popup.js").read_text(encoding="utf-8")
        for forbidden in ("chrome.cookies", "chrome.history", "chrome.storage",
                          "chrome.scripting", "localStorage", "document.cookie"):
            self.assertNotIn(forbidden, script)
        for required in ("/capture/pair", "captureVisibleTab", "Page.captureScreenshot",
                         "X-ScreenAtlas-Token", "Page.navigate", "Runtime.evaluate",
                         "chrome.tabs.create", "MAX_COLLECTION_URLS"):
            self.assertIn(required, script)
        self.assertIn("http:", script)
        self.assertIn("https:", script)
        self.assertNotIn('"tabs"', manifest["permissions"])
        page = (extension / "popup.html").read_text(encoding="utf-8")
        for required in ("Collect from URLs", 'id="urls"', 'id="mode"', 'id="collect"',
                         'id="stop"', 'id="progress"'):
            self.assertIn(required, page)

    def test_desktop_capture_posts_the_bridge_image_field(self):
        source = (REPO_ROOT / "desktop" / "src-tauri" / "src" / "lib.rs").read_text(encoding="utf-8")
        self.assertIn('"image": shot_b64', source)
        self.assertNotIn("image_base64", source)
        self.assertNotIn("viewport_width", source)

    def test_capture_command_is_available(self):
        result = subprocess.run([sys.executable, "-B", "-m", "screenatlas", "--help"],
                                cwd=REPO_ROOT, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("serve the loopback browser-capture bridge", result.stdout)
        result = subprocess.run([sys.executable, "-B", "-m", "screenatlas", "capture", "--help"],
                                cwd=REPO_ROOT, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--port", result.stdout)


if __name__ == "__main__":
    unittest.main()
