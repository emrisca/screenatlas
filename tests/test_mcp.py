from contextlib import closing
import base64
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import stat
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from screenatlas import library

PNG_BYTES = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8/5+hHgAHggJ/PzWvWQAAAABJRU5ErkJggg==")


SDK_AVAILABLE = importlib.util.find_spec("mcp") is not None
if SDK_AVAILABLE:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

REPO_ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(SDK_AVAILABLE, "optional MCP SDK is not installed")
class McpTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(temp) / "synthetic library"
        self.root.mkdir()
        library.init_catalog(self.root)
        self.catalog = self.root / "catalog.sqlite3"
        with closing(sqlite3.connect(self.catalog)) as db, db:
            db.execute("INSERT INTO screenshots VALUES (5, '../private.png', 'test-hash')")
            db.execute("INSERT INTO screenshots VALUES (8, '../secret.png', 'test-hash-2')")
            db.executemany("INSERT INTO apps VALUES (?, ?)", [(1, "beta"), (2, "Alpha")])
            db.execute("INSERT INTO flows VALUES (1, 'Checkout', 1)")
            db.execute("INSERT INTO screenshot_metadata (screenshot_id, app_id, flow_id, platform, notes) VALUES (5, 1, 1, 'Web', 'shopping receipt')")
            db.execute("INSERT INTO screenshot_metadata (screenshot_id, app_id, platform) VALUES (8, 2, 'web')")
            db.executemany("INSERT INTO tags VALUES (?, ?)", [(1, "zebra"), (2, "Alpha")])
            db.executemany("INSERT INTO screenshot_tags VALUES (?, ?)", [(5, 1), (5, 2), (8, 2)])

    async def test_real_stdio_discovery_calls_and_errors_are_read_only(self):
        before = self.catalog.read_bytes()
        params = StdioServerParameters(command=sys.executable, args=["-B", "-m", "screenatlas.mcp_server", str(self.root)], cwd=REPO_ROOT)
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as client:
                await client.initialize()
                tools = await client.list_tools()
                self.assertEqual({tool.name for tool in tools.tools}, {"search_screens", "get_screen", "list_facets", "compare_metadata"})
                schemas = {tool.name: tool.inputSchema for tool in tools.tools}
                self.assertEqual(schemas["search_screens"]["required"], ["query"])
                self.assertEqual({key: schemas["search_screens"]["properties"]["limit"][key] for key in ("minimum", "maximum", "default")},
                                 {"minimum": 1, "maximum": 100, "default": 20})
                self.assertEqual(schemas["get_screen"]["required"], ["screenshot_id"])
                self.assertEqual(schemas["get_screen"]["properties"]["screenshot_id"]["minimum"], 1)
                self.assertEqual(schemas["list_facets"]["properties"], {})
                self.assertEqual(schemas["compare_metadata"]["required"], ["screenshot_ids"])
                comparison_schema = schemas["compare_metadata"]["properties"]["screenshot_ids"]
                self.assertEqual((comparison_schema["minItems"], comparison_schema["maxItems"], comparison_schema["items"]["minimum"]), (2, 20, 1))
                for tool in tools.tools:
                    self.assertTrue(set(tool.inputSchema.get("properties", {})) <= {"query", "limit", "screenshot_id", "screenshot_ids"})
                    self.assertTrue(tool.annotations.readOnlyHint)
                response = await client.call_tool("search_screens", {"query": "RECEIPT", "limit": 10})
                self.assertFalse(response.isError)
                self.assertEqual(response.structuredContent["total"], 1)
                row = response.structuredContent["screenshots"][0]
                self.assertEqual(row["id"], 5)
                self.assertNotIn("relative_path", row)
                injected = await client.call_tool("search_screens", {"query": "RECEIPT", "path": "../other"})
                self.assertTrue(injected.isError or injected.structuredContent == response.structuredContent)
                self.assertNotIn("../private.png", json.dumps(response.structuredContent))
                detail = await client.call_tool("get_screen", {"screenshot_id": 5})
                self.assertFalse(detail.isError)
                self.assertEqual(detail.structuredContent["id"], 5)
                self.assertNotIn("relative_path", detail.structuredContent)
                facets = await client.call_tool("list_facets", {})
                self.assertFalse(facets.isError)
                self.assertEqual(facets.structuredContent, {"apps": ["Alpha", "beta"], "flows": ["Checkout"],
                                                            "platforms": ["Web", "web"], "tags": ["Alpha", "zebra"]})
                comparison = await client.call_tool("compare_metadata", {"screenshot_ids": [8, 5]})
                self.assertFalse(comparison.isError)
                self.assertEqual([row["id"] for row in comparison.structuredContent["screenshots"]], [5, 8])
                self.assertNotIn("../private.png", json.dumps(comparison.structuredContent))
                self.assertTrue(all("relative_path" not in row for row in comparison.structuredContent["screenshots"]))
                duplicate = await client.call_tool("compare_metadata", {"screenshot_ids": [5, 5]})
                self.assertTrue(duplicate.isError)
                self.assertIn("distinct", duplicate.content[0].text)
                missing = await client.call_tool("compare_metadata", {"screenshot_ids": [5, 999]})
                self.assertTrue(missing.isError)
                self.assertIn("unknown screenshot IDs: [999]", missing.content[0].text)
                for name, arguments in (("get_screen", {"screenshot_id": 999}),
                                        ("get_screen", {"screenshot_id": 0}),
                                        ("search_screens", {"query": "x", "limit": 101}),
                                        ("compare_metadata", {"screenshot_ids": [5, 5]}),
                                        ("compare_metadata", {"screenshot_ids": [5, 999]}),
                                        ("compare_metadata", {"screenshot_ids": [0, 5]}),
                                        ("compare_metadata", {"screenshot_ids": [5]}),
                                        ("compare_metadata", {"screenshot_ids": list(range(1, 22))}),
                                        ("compare_metadata", {"screenshot_ids": [5, True]})):
                    response = await client.call_tool(name, arguments)
                    self.assertTrue(response.isError)
        self.assertEqual(self.catalog.read_bytes(), before)
        self.assertEqual(list(self.root.iterdir()), [self.catalog])

    async def test_opt_in_image_tool_returns_pixels_and_refuses_unsafe_paths(self):
        (self.root / "screens").mkdir()
        (self.root / "screens" / "real.png").write_bytes(PNG_BYTES)
        with closing(sqlite3.connect(self.catalog)) as db, db:
            db.execute("INSERT INTO screenshots VALUES (9, 'screens/real.png', ?)",
                       (hashlib.sha256(PNG_BYTES).hexdigest(),))
        params = StdioServerParameters(command=sys.executable,
                                       args=["-B", "-m", "screenatlas.mcp_server", str(self.root), "--allow-images"],
                                       cwd=REPO_ROOT)
        before = self.catalog.read_bytes()
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as client:
                await client.initialize()
                tools = await client.list_tools()
                self.assertIn("get_screen_image", {tool.name for tool in tools.tools})
                image_tool = next(tool for tool in tools.tools if tool.name == "get_screen_image")
                self.assertEqual(image_tool.inputSchema["required"], ["screenshot_id"])
                self.assertEqual(image_tool.inputSchema["properties"]["screenshot_id"]["minimum"], 1)
                self.assertTrue(image_tool.annotations.readOnlyHint)

                result = await client.call_tool("get_screen_image", {"screenshot_id": 9})
                self.assertFalse(result.isError)
                self.assertEqual(len(result.content), 1)
                block = result.content[0]
                self.assertEqual(block.type, "image")
                self.assertEqual(block.mimeType, "image/png")
                self.assertEqual(base64.b64decode(block.data), PNG_BYTES)

                escaped = await client.call_tool("get_screen_image", {"screenshot_id": 5})
                self.assertTrue(escaped.isError)
                self.assertIn("escapes the library", escaped.content[0].text)
                for id_number in (0, 999):
                    response = await client.call_tool("get_screen_image", {"screenshot_id": id_number})
                    self.assertTrue(response.isError)

                (self.root / "screens" / "real.png").write_bytes(PNG_BYTES + b"tampered")
                tampered = await client.call_tool("get_screen_image", {"screenshot_id": 9})
                self.assertTrue(tampered.isError)
                self.assertIn("do not match the recorded digest", tampered.content[0].text)
        self.assertEqual(self.catalog.read_bytes(), before)

    async def test_image_tool_is_absent_without_the_flag(self):
        params = StdioServerParameters(command=sys.executable,
                                       args=["-B", "-m", "screenatlas.mcp_server", str(self.root)], cwd=REPO_ROOT)
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as client:
                await client.initialize()
                names = {tool.name for tool in (await client.list_tools()).tools}
                self.assertEqual(names, {"search_screens", "get_screen", "list_facets", "compare_metadata"})

    async def test_invalid_library_fails_before_stdio(self):
        result = subprocess.run([sys.executable, "-B", "-m", "screenatlas.mcp_server", str(self.root / "missing")],
                                cwd=REPO_ROOT, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
        self.assertIn("screenatlas MCP", result.stderr)

    async def test_v1_catalog_details_and_search(self):
        old = self.root.parent / "old"
        old.mkdir()
        catalog = old / "catalog.sqlite3"
        with closing(sqlite3.connect(catalog)) as db, db:
            db.execute(library.SCREENSHOTS_DDL)
            db.execute(f"PRAGMA application_id = {library.APPLICATION_ID}")
            db.execute("PRAGMA user_version = 1")
            db.execute("INSERT INTO screenshots VALUES (3, 'screens/legacy.png', 'hash')")
            db.execute("INSERT INTO screenshots VALUES (7, 'screens/other.png', 'hash-2')")
        before = catalog.read_bytes()
        params = StdioServerParameters(command=sys.executable, args=["-B", "-m", "screenatlas.mcp_server", str(old)], cwd=REPO_ROOT)
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as client:
                await client.initialize()
                result = await client.call_tool("search_screens", {"query": "legacy"})
                self.assertEqual(result.structuredContent["screenshots"], [{"id": 3, "sha256": "hash"}])
                result = await client.call_tool("get_screen", {"screenshot_id": 3})
                self.assertEqual(result.structuredContent, {"id": 3, "sha256": "hash"})
                result = await client.call_tool("list_facets", {})
                self.assertEqual(result.structuredContent, {"apps": [], "flows": [], "platforms": [], "tags": []})
                result = await client.call_tool("compare_metadata", {"screenshot_ids": [7, 3]})
                self.assertEqual(result.structuredContent, {"screenshots": [{"id": 3, "sha256": "hash"}, {"id": 7, "sha256": "hash-2"}]})
        self.assertEqual(catalog.read_bytes(), before)

    async def test_running_server_accepts_metadata_edit_but_rejects_catalog_replacement(self):
        other = self.root.parent / "other"
        other.mkdir()
        library.init_catalog(other)
        params = StdioServerParameters(command=sys.executable, args=["-B", "-m", "screenatlas.mcp_server", str(self.root)], cwd=REPO_ROOT)
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as client:
                await client.initialize()
                with closing(sqlite3.connect(self.catalog)) as db, db:
                    db.execute("UPDATE screenshot_metadata SET notes = 'updated' WHERE screenshot_id = 5")
                response = await client.call_tool("get_screen", {"screenshot_id": 5})
                self.assertFalse(response.isError)
                self.assertEqual(response.structuredContent["notes"], "updated")
                self.catalog.rename(self.root / "original.sqlite3")
                (other / "catalog.sqlite3").rename(self.catalog)
                for tool, args in (("get_screen", {"screenshot_id": 5}), ("search_screens", {"query": ""}),
                                   ("list_facets", {}), ("compare_metadata", {"screenshot_ids": [5, 8]})):
                    response = await client.call_tool(tool, args)
                    self.assertTrue(response.isError)
                    self.assertIn("replaced", response.content[0].text)

    async def test_running_server_rejects_replaced_root(self):
        params = StdioServerParameters(command=sys.executable, args=["-B", "-m", "screenatlas.mcp_server", str(self.root)], cwd=REPO_ROOT)
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as client:
                await client.initialize()
                self.root.rename(self.root.parent / "original")
                self.root.mkdir()
                library.init_catalog(self.root)
                result = await client.call_tool("list_facets", {})
                self.assertTrue(result.isError)
                self.assertIn("replaced", result.content[0].text)

    async def test_stdio_pythonpath_works_from_another_directory(self):
        params = StdioServerParameters(command=sys.executable,
            args=["-B", "-m", "screenatlas.mcp_server", str(self.root)],
            cwd=self.root.parent, env={"PYTHONPATH": str(REPO_ROOT)})
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as client:
                await client.initialize()
                response = await client.call_tool("get_screen", {"screenshot_id": 5})
                self.assertFalse(response.isError)
                self.assertEqual(response.structuredContent["id"], 5)

    async def test_running_server_rejects_catalog_symlink(self):
        replacement = self.root.parent / "replacement.sqlite3"
        replacement.write_bytes(self.catalog.read_bytes())
        probe = self.root.parent / "link-probe"
        try:
            probe.symlink_to(replacement)
        except OSError as exc:
            if getattr(exc, "winerror", None) == 1314:
                self.skipTest("Windows does not grant symlink creation privilege")
            raise
        probe.unlink()
        params = StdioServerParameters(command=sys.executable, args=["-B", "-m", "screenatlas.mcp_server", str(self.root)], cwd=REPO_ROOT)
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as client:
                await client.initialize()
                self.catalog.rename(self.root / "original.sqlite3")
                self.catalog.symlink_to(replacement)
                result = await client.call_tool("list_facets", {})
                self.assertTrue(result.isError)
                self.assertIn("symlink or reparse", result.content[0].text)


class ImageReadTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "library"
        (self.root / "screens").mkdir(parents=True)
        self.image = self.root / "screens" / "one.png"
        self.image.write_bytes(PNG_BYTES)

    def test_reads_matching_bytes_and_rejects_symlink_or_tamper(self):
        from screenatlas.mcp_server import read_image_bytes
        digest = hashlib.sha256(PNG_BYTES).hexdigest()
        self.assertEqual(read_image_bytes(self.root, "screens/one.png", digest), PNG_BYTES)
        with self.assertRaisesRegex(ValueError, "do not match"):
            read_image_bytes(self.root, "screens/one.png", "0" * 64)
        with self.assertRaisesRegex(ValueError, "escapes the library"):
            read_image_bytes(self.root, "../one.png")
        with self.assertRaisesRegex(ValueError, "must be relative"):
            read_image_bytes(self.root, str(self.image))
        if os.name == "nt":
            with self.assertRaisesRegex(ValueError, "must be relative"):
                read_image_bytes(self.root, "C:/screens/one.png")
        with self.assertRaisesRegex(ValueError, "not a regular file"):
            read_image_bytes(self.root, "screens")
        link = self.root / "screens" / "link.png"
        try:
            link.symlink_to(self.root.parent / "outside.png")
        except OSError as exc:
            if getattr(exc, "winerror", None) == 1314:
                return
            raise
        with self.assertRaisesRegex(ValueError, "unreadable"):
            read_image_bytes(self.root, "screens/link.png")

    def test_rejects_oversized_empty_and_unsupported_files(self):
        from screenatlas.mcp_server import read_image_bytes
        self.image.write_bytes(PNG_BYTES)
        with patch("screenatlas.mcp_server.MAX_IMAGE_BYTES", 8):
            with self.assertRaisesRegex(ValueError, "exceeds"):
                read_image_bytes(self.root, "screens/one.png")
        self.image.write_bytes(b"")
        with self.assertRaisesRegex(ValueError, "is empty"):
            read_image_bytes(self.root, "screens/one.png")
        from screenatlas.mcp_server import _image_format
        with self.assertRaisesRegex(ValueError, "unsupported image format"):
            _image_format(b"GIF89a")
        self.assertEqual(_image_format(PNG_BYTES), "png")
        self.assertEqual(_image_format(b"\xff\xd8\xff\xe0rest"), "jpeg")
        self.assertEqual(_image_format(b"RIFF\x00\x00\x00\x00WEBPVP8 "), "webp")


class BoundCatalogTests(unittest.TestCase):
    def test_swapped_and_restored_catalog_must_not_be_read(self):
        # Simulate a handle opened on the replacement, with the path already restored.
        from screenatlas.mcp_server import BoundCatalog
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "library"
            other = Path(temp) / "other"
            root.mkdir()
            other.mkdir()
            library.init_catalog(root)
            library.init_catalog(other)
            with closing(sqlite3.connect(root / "catalog.sqlite3")) as db, db:
                db.execute("INSERT INTO screenshots VALUES (1, 'screens/one.png', 'original')")
            with closing(sqlite3.connect(other / "catalog.sqlite3")) as db, db:
                db.execute("INSERT INTO screenshots VALUES (9, 'screens/nine.png', 'replacement')")
            bound = BoundCatalog(root)
            target = root / "catalog.sqlite3"
            original = root / "original.sqlite3"
            replacement = other / "catalog.sqlite3"

            real_open = os.open
            def swap_and_open(path, flags):
                target.rename(original)
                replacement.rename(target)
                try:
                    self.assertEqual(Path(path).read_bytes(), target.read_bytes())
                finally:
                    target.rename(replacement)
                    original.rename(target)
                return real_open(replacement, flags)

            with patch("screenatlas.mcp_server.os.open", side_effect=swap_and_open):
                with self.assertRaisesRegex(ValueError, "opened catalog differs"):
                    bound.read()
            self.assertEqual([row["id"] for row in bound.read()], [1])

    def test_reparse_root_and_catalog_rejected_before_reads(self):
        from screenatlas.mcp_server import BoundCatalog
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "library"
            root.mkdir()
            library.init_catalog(root)
            bound = BoundCatalog(root)
            real_lstat = Path.lstat
            # The server canonicalizes system links above the selected root, so the
            # bound paths are the ones it inspected; a reparse point at either must
            # still be rejected before any read.
            for target in (bound.root, bound.root / "catalog.sqlite3"):
                def fake_lstat(path, *args, **kwargs):
                    if path == target:
                        mode = stat.S_IFDIR if path == root else stat.S_IFREG
                        return SimpleNamespace(st_mode=mode, st_file_attributes=0x400)
                    return real_lstat(path, *args, **kwargs)
                with self.subTest(target=target), patch.object(Path, "lstat", fake_lstat), patch("screenatlas.mcp_server.os.open") as read:
                    with self.assertRaisesRegex(ValueError, "symlink or reparse"):
                        bound.read()
                    read.assert_not_called()

    def test_rejects_wal_and_journal_sidecars(self):
        from screenatlas.mcp_server import BoundCatalog
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "library"
            root.mkdir()
            library.init_catalog(root)
            bound = BoundCatalog(root)
            catalog = root / "catalog.sqlite3"
            for suffix in ("-journal", "-wal", "-shm"):
                sidecar = root / (catalog.name + suffix)
                sidecar.write_bytes(b"test")
                with self.subTest(suffix=suffix), self.assertRaisesRegex(ValueError, "no journal or WAL"):
                    bound.read()
                sidecar.unlink()
            with closing(sqlite3.connect(catalog)) as db:
                self.assertEqual(db.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
            with self.assertRaisesRegex(ValueError, "WAL mode is unsupported"):
                bound.read()

    def test_detects_stat_change_during_snapshot(self):
        from screenatlas.mcp_server import BoundCatalog
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "library"
            root.mkdir()
            library.init_catalog(root)
            bound = BoundCatalog(root)
            real_fstat = os.fstat
            calls = 0
            def changed(fd):
                nonlocal calls
                calls += 1
                result = real_fstat(fd)
                if calls == 2:
                    return SimpleNamespace(st_dev=result.st_dev, st_ino=result.st_ino,
                                           st_size=result.st_size + 1, st_mtime_ns=result.st_mtime_ns,
                                           st_ctime_ns=result.st_ctime_ns)
                return result
            with patch("screenatlas.mcp_server.os.fstat", side_effect=changed):
                with self.assertRaisesRegex(ValueError, "changed during snapshot"):
                    bound.read()
