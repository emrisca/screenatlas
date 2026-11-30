from contextlib import closing
import http.client
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from urllib.parse import urlencode
import zlib

from screenatlas import library
from screenatlas.gallery import http_server


REPO_ROOT = Path(__file__).resolve().parents[1]
PNG_BYTES = bytes.fromhex(
    "89504e470d0a1a0a"
    "0000000d49484452000000010000000108060000001f15c489"
    "0000000c4944415478da63f8cfc0000003010100f7034143"
    "0000000049454e44ae426082"
)


class GalleryTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.base = Path(temp)
        self.root = self.base / "library with spaces"
        self.root.mkdir()
        library.init_catalog(self.root)
        self.catalog = self.root / "catalog.sqlite3"
        self.digest = "a" * 64
        (self.root / "screens").mkdir()
        (self.root / "screens" / f"{self.digest}.png").write_bytes(PNG_BYTES)
        with closing(sqlite3.connect(self.catalog)) as db, db:
            db.executemany("INSERT INTO screenshots VALUES (?, ?, ?)",
                           [(1, f"screens/{self.digest}.png", self.digest),
                            (2, "screens/" + "b" * 64 + ".png", "b" * 64)])
            db.execute("INSERT INTO apps VALUES (1, 'Café <b>')")
            db.execute("INSERT INTO flows VALUES (1, 'Checkout', 1)")
            db.executemany("INSERT INTO screenshot_metadata (screenshot_id, app_id, flow_id, platform, notes, width, height) VALUES (?, ?, ?, ?, ?, ?, ?)",
                           [(1, 1, 1, "Web", 'cart "quoted"', 800, 600), (2, None, None, "web", "settings", 400, 300)])
            db.executemany("INSERT INTO tags VALUES (?, ?)", [(1, "Shopping"), (2, "Mobile")])
            db.executemany("INSERT INTO screenshot_tags VALUES (?, ?)", [(1, 1), (2, 2)])
        self.start_server()

    def start_server(self):
        self.server = http_server(self.root, 0)
        self.port = self.server.server_address[1]
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.stop_server, thread)

    def stop_server(self, thread):
        self.server.shutdown()
        self.server.server_close()
        thread.join(5)

    def request(self, method, path, body=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        connection.request(method, path, body=body, headers=headers or {})
        response = connection.getresponse()
        data = response.read()
        connection.close()
        return response, data

    def test_api_duplicates_and_delete_remove_rows_and_managed_images(self):
        second_digest = "b" * 64
        (self.root / "screens" / f"{second_digest}.png").write_bytes(PNG_BYTES)
        with closing(sqlite3.connect(self.catalog)) as db, db:
            db.executemany("INSERT INTO provenance (screenshot_id, source_url) VALUES (?, ?)",
                           [(1, "https://example.test/a"), (2, "https://example.test/a")])

        response, data = self.request("GET", "/api/duplicates")
        self.assertEqual(response.status, 200)
        report = json.loads(data)
        self.assertEqual(report["duplicates"], 1)
        self.assertEqual(report["groups"],
                         [{"source_url": "https://example.test/a", "keep": 1, "remove": [2]}])

        response, data = self.request("POST", "/api/duplicates", body="{}",
                                      headers={"Content-Type": "application/json"})
        self.assertEqual(response.status, 200, data)
        self.assertEqual(json.loads(data)["removed"], [2])
        self.assertFalse((self.root / "screens" / f"{second_digest}.png").exists())
        self.assertTrue((self.root / "screens" / f"{self.digest}.png").exists())

        response, data = self.request("DELETE", "/api/screens/1")
        self.assertEqual(response.status, 200, data)
        self.assertTrue(json.loads(data)["file_removed"])
        self.assertFalse((self.root / "screens" / f"{self.digest}.png").exists())
        with closing(sqlite3.connect(self.catalog)) as db:
            for table in ("screenshots", "screenshot_metadata", "screenshot_tags", "provenance"):
                self.assertEqual(db.execute(f"SELECT COUNT(*) FROM {table}").fetchone(), (0,))
        response, _ = self.request("DELETE", "/api/screens/1")
        self.assertEqual(response.status, 404)

    def test_api_delete_clears_all_dependents_and_keeps_other_captures(self):
        second_digest = "b" * 64
        (self.root / "screens" / f"{second_digest}.png").write_bytes(PNG_BYTES)
        with closing(sqlite3.connect(self.catalog)) as db, db:
            db.executemany("INSERT INTO provenance (screenshot_id, source_url, notes) VALUES (?, ?, ?)",
                           [(1, "https://example.test/a", "first"),
                            (1, "https://example.test/a?copy", "second"),
                            (2, "https://example.test/b", "other")])

        response, data = self.request("DELETE", "/api/screens/1")
        self.assertEqual(response.status, 200, data)
        body = json.loads(data)
        self.assertEqual(body["id"], 1)
        self.assertTrue(body["file_removed"])
        self.assertFalse((self.root / "screens" / f"{self.digest}.png").exists())
        self.assertTrue((self.root / "screens" / f"{second_digest}.png").exists())
        with closing(sqlite3.connect(self.catalog)) as db:
            self.assertEqual(db.execute("SELECT id FROM screenshots ORDER BY id").fetchall(), [(2,)])
            for table in ("screenshot_metadata", "screenshot_tags", "provenance"):
                self.assertEqual(db.execute(
                    f"SELECT COUNT(*) FROM {table} WHERE screenshot_id = 1").fetchone(), (0,))
            self.assertEqual(db.execute(
                "SELECT COUNT(*) FROM screenshot_metadata WHERE screenshot_id = 2").fetchone(), (1,))
            self.assertEqual(db.execute(
                "SELECT COUNT(*) FROM screenshot_tags WHERE screenshot_id = 2").fetchone(), (1,))
            self.assertEqual(db.execute(
                "SELECT source_url FROM provenance WHERE screenshot_id = 2").fetchone(),
                ("https://example.test/b",))

        response, data = self.request("DELETE", "/api/screens/1")
        self.assertEqual(response.status, 404)
        self.assertIn(b"unknown screenshot ID", data)

        # A row whose managed image is already gone still leaves the catalog clean.
        with closing(sqlite3.connect(self.catalog)) as db, db:
            db.execute("INSERT INTO screenshots VALUES (3, ?, ?)",
                       ("screens/" + "c" * 64 + ".png", "c" * 64))
        response, data = self.request("DELETE", "/api/screens/3")
        self.assertEqual(response.status, 200, data)
        self.assertFalse(json.loads(data)["file_removed"])

    def test_gallery_lists_and_searches_metadata_with_escaped_output(self):
        response, data = self.request("GET", "/")
        self.assertEqual(response.status, 200)
        text = data.decode("utf-8")
        self.assertIn("Showing 2 of 2 screenshot(s).", text)
        self.assertIn("/image/1", text)
        self.assertIn("Café &lt;b&gt;", text)
        self.assertNotIn("Café <b>", text)
        self.assertIn("cart &quot;quoted&quot;", text)
        for query, expected, absent in (
                ("?q=cart", "Showing 1 of 2", 'href="/screens/2"'),
                ("?app=CAF%C3%89+%3Cb%3E", "Showing 1 of 2", 'href="/screens/2"'),
                ("?tag=Shopping", "Showing 1 of 2", 'href="/screens/2"'),
                ("?platform=WEB", "Showing 2 of 2", "No screenshots match"),
                ("?min_width=500&max_height=600", "Showing 1 of 2", 'href="/screens/2"'),
                ("?q=%22%3E%3Cscript%3E", "Showing 0 of 2", "<script>"),
                ("?q=cart&fts=1", "Showing 1 of 2", 'href="/screens/2"')):
            with self.subTest(query=query):
                response, data = self.request("GET", "/" + query)
                self.assertEqual(response.status, 200)
                text = data.decode("utf-8")
                self.assertIn(expected, text)
                self.assertNotIn(absent, text)

    def test_invalid_filters_and_fts_return_errors(self):
        for query in ("?min_width=0", "?max_width=bad", "?min_width=10&max_width=5", "?q=%22&fts=1"):
            with self.subTest(query=query):
                response, data = self.request("GET", "/" + query)
                self.assertEqual(response.status, 400)
                self.assertIn(b"Request failed", data)

    def test_image_route_serves_only_managed_pngs(self):
        response, data = self.request("GET", "/image/1")
        self.assertEqual(response.status, 200)
        self.assertEqual(response.getheader("Content-Type"), "image/png")
        self.assertEqual(data, PNG_BYTES)
        for path in ("/image/2", "/image/999", "/image/0", "/images/1"):
            with self.subTest(path=path):
                response, data = self.request("GET", path)
                self.assertEqual(response.status, 404)
                self.assertNotIn(b"PNG", data)

        secret = self.base / "secret.png"
        secret.write_bytes(b"TOP SECRET")
        with closing(sqlite3.connect(self.catalog)) as db, db:
            db.execute("INSERT INTO screenshots VALUES (3, '../secret.png', ?)", ("c" * 64,))
        response, data = self.request("GET", "/image/3")
        self.assertEqual(response.status, 404)
        self.assertNotIn(b"TOP SECRET", data)

    def test_metadata_edit_updates_catalog_and_reports_success(self):
        form = urlencode({"app": "Renamed", "flow": "Checkout", "platform": "Web",
                          "screen": "", "notes": "updated", "source_url": "https://example.test/x",
                          "tags": "alpha, beta, alpha"})
        response, data = self.request("POST", "/screens/1", body=form,
                                      headers={"Content-Type": "application/x-www-form-urlencoded"})
        self.assertEqual(response.status, 303)
        self.assertEqual(response.getheader("Location"), "/screens/1?saved=1")
        with closing(sqlite3.connect(self.catalog)) as db:
            self.assertEqual(db.execute("SELECT a.name, m.notes, m.platform FROM screenshot_metadata m "
                                        "LEFT JOIN apps a ON a.id = m.app_id WHERE m.screenshot_id = 1").fetchone(),
                             ("Renamed", "updated", "Web"))
            self.assertEqual([row[0] for row in db.execute(
                "SELECT t.name FROM screenshot_tags st JOIN tags t ON t.id = st.tag_id "
                "WHERE st.screenshot_id = 1 ORDER BY t.id")], ["alpha", "beta"])
            self.assertEqual(db.execute("SELECT source_url FROM provenance WHERE screenshot_id = 1").fetchone(),
                             ("https://example.test/x",))
        response, data = self.request("GET", "/screens/1?saved=1")
        self.assertEqual(response.status, 200)
        self.assertIn("Changes saved.", data.decode("utf-8"))
        self.assertIn("Renamed", data.decode("utf-8"))

    def test_edit_requires_a_urlencoded_form(self):
        response, data = self.request("POST", "/screens/1", body="{}",
                                      headers={"Content-Type": "application/json"})
        self.assertEqual(response.status, 400)
        self.assertIn(b"unsupported form content type", data)

    def test_template_cannot_be_loaded_from_another_host(self):
        response, data = self.request("GET", "/", headers={"Host": "evil.example"})
        self.assertEqual(response.status, 403)
        self.assertIn(b"not loopback", data)
        self.assertEqual(self.server.server_address[0], "127.0.0.1")

    def test_import_form_imports_a_local_folder(self):
        source = self.base / "source pngs"
        source.mkdir()
        text = b"gallery-import"
        chunk = len(text).to_bytes(4, "big") + b"tEXt" + text
        chunk += (zlib.crc32(b"tEXt" + text) & 0xffffffff).to_bytes(4, "big")
        payload = PNG_BYTES[:-12] + chunk + PNG_BYTES[-12:]
        (source / "new.png").write_bytes(payload)
        form = urlencode({"folder": str(source)})
        response, data = self.request("POST", "/import", body=form,
                                      headers={"Content-Type": "application/x-www-form-urlencoded"})
        self.assertEqual(response.status, 200)
        self.assertIsNone(response.getheader("Content-Length"))
        self.assertIn(b'class="import-row"', data)
        self.assertIn(b"imported=1", data)
        with closing(sqlite3.connect(self.catalog)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM screenshots").fetchone(), (3,))
        self.assertTrue((source / "new.png").read_bytes() == payload)

    def test_import_rejects_a_missing_folder_before_streaming(self):
        form = urlencode({"folder": str(self.base / "missing")})
        response, data = self.request("POST", "/import", body=form,
                                      headers={"Content-Type": "application/x-www-form-urlencoded"})
        self.assertEqual(response.status, 400)
        self.assertIn(b"does not exist", data)

    def test_capture_provenance_is_summarized_on_detail_page(self):
        with closing(sqlite3.connect(self.catalog)) as db, db:
            db.execute("INSERT INTO provenance (screenshot_id, source_url, captured_at, notes) "
                       "VALUES (1, ?, ?, ?)",
                       ("https://example.test/cart?q=<x>", "2026-11-30T01:02:03Z",
                        'Browser capture of "Cart <b>": 800x600 px full page.'))
            db.execute("INSERT INTO provenance (screenshot_id, source_url, captured_at, notes) "
                       "VALUES (2, ?, ?, ?)",
                       ("javascript:alert(1)", "2026-11-30T04:05:06Z",
                        "Browser capture of untitled page: 10x20 px viewport."))
        response, data = self.request("GET", "/screens/1")
        self.assertEqual(response.status, 200)
        text = data.decode("utf-8")
        self.assertIn("Browser capture", text)
        self.assertIn("Cart &lt;b&gt;", text)
        self.assertNotIn("Cart <b>", text)
        self.assertIn("q=&lt;x&gt;", text)
        self.assertIn("2026-11-30T01:02:03Z", text)
        self.assertIn("Full page", text)
        self.assertIn("800 × 600 px", text)

        response, data = self.request("GET", "/screens/2")
        self.assertEqual(response.status, 200)
        text = data.decode("utf-8")
        self.assertIn("Viewport", text)
        self.assertIn("10 × 20 px", text)
        self.assertIn("2026-11-30T04:05:06Z", text)
        self.assertNotIn('href="javascript', text)

    def test_unknown_routes_and_ids_are_not_found(self):
        for path in ("/missing", "/screens/999", "/screens/0", "/screens/1/extra"):
            with self.subTest(path=path):
                response, _ = self.request("GET", path)
                self.assertEqual(response.status, 404)

    def test_version_one_catalog_is_browseable_but_not_editable(self):
        old = self.base / "old"
        old.mkdir()
        with closing(sqlite3.connect(old / "catalog.sqlite3")) as db, db:
            db.execute(library.SCREENSHOTS_DDL)
            db.execute(f"PRAGMA application_id = {library.APPLICATION_ID}")
            db.execute("PRAGMA user_version = 1")
            db.execute("INSERT INTO screenshots VALUES (3, 'screens/legacy.png', 'hash')")
        server = http_server(old, 0)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            connection.request("GET", "/screens/3")
            response = connection.getresponse()
            data = response.read()
            self.assertEqual(response.status, 200)
            self.assertIn(b"version 1 catalog", data)
            connection.close()

            connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            connection.request("POST", "/screens/3", body=urlencode({"tags": "x"}),
                               headers={"Content-Type": "application/x-www-form-urlencoded"})
            response = connection.getresponse()
            self.assertEqual(response.status, 400)
            self.assertIn(b"version 2 catalog", response.read())
            connection.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(5)

    def test_cross_site_posts_are_rejected(self):
        import json
        form = urlencode({"tags": "hijacked"})
        response, data = self.request(
            "POST", "/screens/1", body=form,
            headers={"Content-Type": "application/x-www-form-urlencoded",
                     "Sec-Fetch-Site": "cross-site"})
        self.assertEqual(response.status, 403)
        self.assertIn(b"cross-site", data)
        with closing(sqlite3.connect(self.catalog)) as db:
            self.assertEqual([row[0] for row in db.execute(
                "SELECT t.name FROM screenshot_tags st JOIN tags t ON t.id = st.tag_id "
                "WHERE st.screenshot_id = 1")], ["Shopping"])

        response, data = self.request(
            "POST", "/api/import", body=json.dumps({"folder": str(self.base)}),
            headers={"Content-Type": "application/json", "Sec-Fetch-Site": "cross-site"})
        self.assertEqual(response.status, 403)
        self.assertIn(b"cross-site", data)

        response, _ = self.request(
            "POST", "/screens/1", body=form,
            headers={"Content-Type": "application/x-www-form-urlencoded",
                     "Sec-Fetch-Site": "same-origin"})
        self.assertEqual(response.status, 303)

    def test_json_api_lists_edits_and_imports(self):
        import json
        folder = self.base / "api-import"
        folder.mkdir()
        (folder / "new.png").write_bytes(PNG_BYTES)

        def call(method, path, body=None, headers=None):
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
            try:
                conn.request(method, path, body=body, headers=headers or {})
                resp = conn.getresponse()
                return resp.status, resp.read()
            finally:
                conn.close()

        status, body = call("GET", "/api/screens?q=cart")
        self.assertEqual(status, 200)
        payload = json.loads(body)
        self.assertEqual(payload["total"], 2)
        self.assertEqual(len(payload["screens"]), 1)
        self.assertEqual(payload["screens"][0]["id"], 1)
        self.assertIn("Shopping", payload["facets"]["tags"])

        status, body = call(
            "POST",
            "/api/screens/1",
            body=json.dumps({"app": "ShopFlow", "tags": ["checkout", "mobile"]}),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(status, 200)
        updated = json.loads(body)["screen"]
        self.assertEqual(updated["app"], "ShopFlow")
        self.assertEqual(updated["tags"], ["checkout", "mobile"])

        status, body = call(
            "POST",
            "/api/import",
            body=json.dumps({"folder": str(folder)}),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(status, 200)
        imported = json.loads(body)
        self.assertEqual(imported["counts"]["imported"], 1)

        status, body = call("GET", "/api/screens/999")
        self.assertEqual(status, 404)
        self.assertIn("error", json.loads(body))
