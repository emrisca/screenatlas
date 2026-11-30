import base64
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from screenatlas import library
from screenatlas.capture import store_capture_bytes
import asyncio
import os
from screenatlas.collect import (
    CollectError,
    CollectOptions,
    _PID_MARKER,
    _capture_one,
    _detect_challenge_page,
    _encode_ws_frame,
    _format_error,
    _sweep_stale_temp_dirs,
    collect_urls,
    find_browser,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
PNG_BYTES = bytes.fromhex(
    "89504e470d0a1a0a"
    "0000000d49484452000000010000000108060000001f15c489"
    "0000000c4944415478da63f8cfc0000003010100f7034143"
    "0000000049454e44ae426082"
)


class CollectTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(temp) / "library"
        self.root.mkdir()
        library.init_catalog(self.root)

    def test_encode_ws_frame_masks_payload_correctly(self):
        payload = b'{"id":1,"method":"Browser.close"}'
        frame = _encode_ws_frame(0x1, payload)
        self.assertEqual(frame[0], 0x81)
        self.assertTrue(frame[1] & 0x80)
        length = frame[1] & 0x7F
        self.assertEqual(length, len(payload))
        mask = frame[2:6]
        unmasked = bytes(b ^ mask[i & 3] for i, b in enumerate(frame[6:]))
        self.assertEqual(unmasked, payload)

        medium = b"x" * 300
        frame_med = _encode_ws_frame(0x1, medium)
        self.assertEqual(frame_med[1] & 0x7F, 126)
        self.assertEqual(struct.unpack("!H", frame_med[2:4])[0], 300)

    def test_collect_skips_existing_urls_without_launching_browser(self):
        store_capture_bytes(
            self.root,
            PNG_BYTES,
            {
                "url": "https://example.test/already",
                "title": "Already",
                "full_page": False,
                "tags": ["existing"],
            },
        )
        events = []
        with patch("screenatlas.collect.find_browser", side_effect=AssertionError("should not launch")):
            summary = collect_urls(
                self.root,
                ["https://example.test/already"],
                CollectOptions(refresh=False),
                on_progress=events.append,
            )
        self.assertEqual(summary["total"], 1)
        self.assertEqual(summary["processed"], 1)
        self.assertEqual(summary["skipped_existing"], 1)
        self.assertEqual(summary["saved"], 0)
        self.assertEqual(events[0]["item"]["status"], "skipped_existing")

    def test_collect_rejects_invalid_urls_and_viewport_bounds(self):
        with self.assertRaises(CollectError):
            collect_urls(self.root, ["javascript:alert(1)"])
        with self.assertRaises(CollectError):
            collect_urls(self.root, ["https://example.test"], CollectOptions(width=100))
        with self.assertRaises(CollectError):
            collect_urls(self.root, ["https://example.test"], CollectOptions(scale=4))

    def test_find_browser_rejects_missing_explicit_path(self):
        with patch("screenatlas.collect.shutil.which", return_value=None), patch.dict(
            "os.environ", {"SCREENATLAS_BROWSER": ""}, clear=False
        ), patch("pathlib.Path.is_file", return_value=False):
            with self.assertRaises(CollectError):
                find_browser("/nonexistent/chrome")

    def test_cli_collect_help_and_stdin_json_dedupe(self):
        help_res = subprocess.run(
            [sys.executable, "-B", "-m", "screenatlas", "collect", "--help"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(help_res.returncode, 0, help_res.stderr)
        self.assertIn("--stdin-json", help_res.stdout)
        self.assertIn("--concurrency", help_res.stdout)

        store_capture_bytes(
            self.root,
            PNG_BYTES,
            {"url": "https://example.test/preloaded", "title": "Preloaded", "full_page": False},
        )
        cli_res = subprocess.run(
            [
                sys.executable,
                "-B",
                "-m",
                "screenatlas",
                "collect",
                "--root",
                str(self.root),
                "--json",
                "--stdin-json",
            ],
            cwd=REPO_ROOT,
            input=json.dumps({"urls": ["https://example.test/preloaded"], "refresh": False}),
            capture_output=True,
            text=True,
        )
        self.assertEqual(cli_res.returncode, 0, cli_res.stderr)
        lines = [json.loads(line) for line in cli_res.stdout.strip().splitlines()]
        self.assertEqual(lines[-1]["type"], "done")
        self.assertEqual(lines[-1]["skipped_existing"], 1)


    def test_format_error_never_returns_empty_for_timeout(self):
        self.assertEqual(_format_error(TimeoutError()), "Timed out")
        self.assertEqual(_format_error(CollectError("  network reset  ")), "network reset")

    def test_detect_challenge_page_catches_walls_without_false_positives(self):
        self.assertIsNotNone(_detect_challenge_page("Just a moment...", "Checking your browser"))
        self.assertIsNotNone(_detect_challenge_page("Attention Required! | Cloudflare", "Ray ID: abc"))
        self.assertIsNotNone(_detect_challenge_page("Vercel Security Checkpoint", "Verifying"))
        self.assertIsNone(_detect_challenge_page("API Reference | Cloudflare API", "Workers KV REST API docs..."))

    def test_sweep_stale_temp_dirs_removes_dead_pids_only(self):
        with tempfile.TemporaryDirectory() as tmp_root:
            tmp_path = Path(tmp_root)
            dead_dir = tmp_path / "screenatlas-cdp-dead"
            dead_dir.mkdir()
            (dead_dir / _PID_MARKER).write_text("999999", encoding="utf-8")

            live_dir = tmp_path / "screenatlas-cdp-live"
            live_dir.mkdir()
            (live_dir / _PID_MARKER).write_text(str(os.getpid()), encoding="utf-8")

            removed = _sweep_stale_temp_dirs(tmp_path)
            self.assertEqual(removed, 1)
            self.assertFalse(dead_dir.exists())
            self.assertTrue(live_dir.exists())

    def test_capture_one_falls_back_after_dom_content_loaded(self):
        b64_png = base64.b64encode(PNG_BYTES).decode("ascii")

        class FakeCDP:
            def __init__(self):
                self.queue = asyncio.Queue()
                self.closed_targets = []

            def subscribe_session(self, _sid):
                return self.queue

            def unsubscribe_session(self, _sid):
                pass

            async def call(self, method, params=None, session_id=None, timeout=30.0):
                if method == "Target.createTarget":
                    return {"targetId": "t1"}
                if method == "Target.attachToTarget":
                    return {"sessionId": "s1"}
                if method == "Page.navigate":
                    self.queue.put_nowait(("Page.domContentEventFired", {}))
                    return {}
                if method == "Runtime.evaluate":
                    expr = (params or {}).get("expression", "")
                    if "bodyText" in expr:
                        return {
                            "result": {
                                "value": json.dumps(
                                    {"url": "https://example.test/dom", "title": "DOM OK", "body_text": "hello"}
                                )
                            }
                        }
                    return {"result": {"value": True}}
                if method == "Page.captureScreenshot":
                    return {"data": b64_png}
                if method == "Target.closeTarget":
                    self.closed_targets.append((params or {}).get("targetId"))
                    return {}
                return {}

        async def run():
            with patch("screenatlas.collect.DEFAULT_DOM_FALLBACK_GRACE_S", 0.05):
                return await _capture_one(
                    FakeCDP(),
                    self.root,
                    "https://example.test/dom",
                    CollectOptions(load_timeout_s=0.5, settle_ms=0),
                    ["dom"],
                    None,
                )

        res = asyncio.run(run())
        self.assertEqual(res["status"], "imported")
        self.assertEqual(res["title"], "DOM OK")

    def test_collect_retries_timeout_sequentially_before_failing(self):
        attempts = {"https://example.test/slow": 0}

        class DummyProc:
            pid = 999998
            def poll(self): return 0

        class DummyCDP:
            def __init__(self, _ws): pass
            async def connect(self): pass
            async def call(self, _method, _params=None, timeout=5.0): return {}
            async def close(self): pass

        attempts["https://example.test/slow2"] = 0
        async def fake_capture_two(_cdp, _root, url, opts, _tags, _notes):
            attempts[url] = attempts.get(url, 0) + 1
            if url.endswith("slow") and attempts[url] == 1:
                raise CollectError("Timed out waiting for page load (25s)")
            return {"url": url, "final_url": url, "title": "OK", "status": "imported", "id": attempts[url]}

        with (
            patch("screenatlas.collect.find_browser", return_value=Path("/usr/bin/true")),
            patch("screenatlas.collect._start_headless_browser", return_value=(DummyProc(), "ws://127.0.0.1:1")),
            patch("screenatlas.collect._CDPClient", DummyCDP),
            patch("screenatlas.collect._capture_one", side_effect=fake_capture_two),
            patch("screenatlas.collect._terminate_process"),
        ):
            summary = collect_urls(
                self.root,
                ["https://example.test/slow", "https://example.test/slow2"],
                CollectOptions(concurrency=2, retry_timeouts=True),
            )
        self.assertEqual(attempts["https://example.test/slow"], 2)
        self.assertEqual(summary["saved"], 2)
        self.assertEqual(summary["failed"], 0)
        self.assertEqual(summary["processed"], 2)


if __name__ == "__main__":
    unittest.main()
