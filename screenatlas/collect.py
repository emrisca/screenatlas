"""Headless Chromium CDP batch collector for ScreenAtlas.

Runs a zero-dependency WebSocket + Chrome DevTools Protocol client over a
temporary headless browser profile so URL lists can be captured concurrently
without interrupting the user's interactive browser or encoding PNGs through
HTTP/JSON.
"""
from __future__ import annotations

import asyncio
import atexit
import base64
from dataclasses import dataclass, replace
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import signal
import struct
import subprocess
import tempfile
import threading
import time

from .capture import (
    MAX_DIMENSION,
    CaptureError,
    _clean_tags,
    _clean_text,
    _clean_urls,
    check_existing_urls,
    store_capture_bytes,
)

DEFAULT_WIDTH = 1440
DEFAULT_HEIGHT = 900
DEFAULT_SCALE = 2
DEFAULT_CONCURRENCY = 4
DEFAULT_LOAD_TIMEOUT_S = 25.0
DEFAULT_DOM_FALLBACK_GRACE_S = 8.0
DEFAULT_RETRY_TIMEOUT_S = 35.0
DEFAULT_SETTLE_MS = 500
MAX_FULL_PAGE_HEIGHT = 16000
MAX_WS_FRAME_BYTES = 128 * 1024 * 1024
_PID_MARKER = "screenatlas-browser.pid"
_STALE_TEMP_AGE_S = 3600.0

_LISTENING_RE = re.compile(r"DevTools listening on (ws://\S+)")

_PAGE_METADATA_EXPRESSION = """(() => {
  const meta = (selector) => {
    const node = document.querySelector(selector);
    return node && typeof node.content === "string" ? node.content.trim() : "";
  };
  const bodyText = document.body && typeof document.body.innerText === "string"
    ? document.body.innerText.trim().slice(0, 1000)
    : "";
  return JSON.stringify({
    url: location.href,
    title: (document.title || "").trim(),
    body_text: bodyText,
    site_name: meta('meta[property="og:site_name"]') || meta('meta[name="application-name"]'),
    description: meta('meta[name="description"]') || meta('meta[property="og:description"]'),
    keywords: meta('meta[name="keywords"]'),
    generator: meta('meta[name="generator"]'),
    og_type: meta('meta[property="og:type"]'),
  });
})()"""

_SETTLE_EXPRESSION = """(async (settleMs) => {
  try {
    if (document.fonts && document.fonts.ready) {
      await Promise.race([
        document.fonts.ready,
        new Promise((r) => setTimeout(r, 1500)),
      ]);
    }
  } catch (_) {}
  await new Promise((r) => setTimeout(r, settleMs));
  return true;
})"""


class CollectError(RuntimeError):
    """Raised when headless browser collection cannot start or run."""


def find_browser(explicit: str | Path | None = None) -> Path:
    """Locate an installed Chromium-based browser binary."""
    candidates: list[str] = []
    if explicit:
        candidates.append(str(explicit))
    env_browser = os.environ.get("SCREENATLAS_BROWSER", "").strip()
    if env_browser:
        candidates.append(env_browser)

    for cmd in (
        "google-chrome",
        "google-chrome-stable",
        "chromium",
        "chromium-browser",
        "brave-browser",
        "microsoft-edge",
        "chrome",
        "msedge",
        "brave",
    ):
        found = shutil.which(cmd)
        if found:
            candidates.append(found)

    if os.name == "posix":
        candidates.extend([
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            "/Applications/Chromium.app/Contents/MacOS/Chromium",
            "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            "/Applications/Arc.app/Contents/MacOS/Arc",
            "/Applications/Vivaldi.app/Contents/MacOS/Vivaldi",
            "/usr/bin/google-chrome",
            "/usr/bin/chromium",
            "/usr/bin/chromium-browser",
            "/usr/bin/brave-browser",
        ])
    elif os.name == "nt":
        roots = [
            os.environ.get("PROGRAMFILES", r"C:\Program Files"),
            os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"),
            os.environ.get("LOCALAPPDATA", ""),
        ]
        rel_paths = [
            r"Google\Chrome\Application\chrome.exe",
            r"Microsoft\Edge\Application\msedge.exe",
            r"BraveSoftware\Brave-Browser\Application\brave.exe",
            r"Chromium\Application\chrome.exe",
        ]
        for base in roots:
            if base:
                for rel in rel_paths:
                    candidates.append(os.path.join(base, rel))

    seen: set[str] = set()
    for raw in candidates:
        if not raw or raw in seen:
            continue
        seen.add(raw)
        path = Path(raw)
        if path.is_file() and (os.name == "nt" or os.access(path, os.X_OK)):
            return path
    raise CollectError(
        "No Chromium-based browser (Chrome, Chromium, Brave, or Edge) was found. "
        "Install one or pass --browser / set SCREENATLAS_BROWSER."
    )


def _encode_ws_frame(opcode: int, payload: bytes) -> bytes:
    """Encode a masked client->server RFC6455 WebSocket frame."""
    header = bytearray([0x80 | (opcode & 0x0F)])
    length = len(payload)
    if length < 126:
        header.append(0x80 | length)
    elif length < 65536:
        header.append(0x80 | 126)
        header.extend(struct.pack("!H", length))
    else:
        header.append(0x80 | 127)
        header.extend(struct.pack("!Q", length))
    mask = secrets.token_bytes(4)
    header.extend(mask)
    masked = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
    return bytes(header) + masked


class _CDPClient:
    """Minimal asyncio RFC6455 WebSocket client for multiplexed CDP commands."""

    def __init__(self, ws_url: str):
        self.ws_url = ws_url
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._reader_task: asyncio.Task[None] | None = None
        self._write_lock = asyncio.Lock()
        self._next_id = 0
        self._pending: dict[int, asyncio.Future[dict]] = {}
        self._event_queues: dict[str, asyncio.Queue[tuple[str, dict]]] = {}
        self._closed = False

    async def connect(self) -> None:
        assert self.ws_url.startswith("ws://"), f"Unsupported WebSocket URL: {self.ws_url}"
        rest = self.ws_url[5:]
        host_port, _, path = rest.partition("/")
        path = "/" + path
        host, _, port_str = host_port.partition(":")
        port = int(port_str or 80)

        reader, writer = await asyncio.open_connection(host, port, limit=MAX_WS_FRAME_BYTES)
        self._reader = reader
        self._writer = writer

        key = base64.b64encode(secrets.token_bytes(16)).decode("ascii")
        expected_accept = base64.b64encode(
            hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")).digest()
        ).decode("ascii")

        handshake = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host_port}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n\r\n"
        ).encode("ascii")
        writer.write(handshake)
        await writer.drain()

        status_line = (await reader.readline()).decode("latin-1").strip()
        if " 101 " not in status_line:
            raise CollectError(f"CDP WebSocket handshake failed: {status_line}")
        headers: dict[str, str] = {}
        while True:
            line = await reader.readline()
            if not line or line in (b"\r\n", b"\n"):
                break
            name, _, val = line.decode("latin-1").partition(":")
            headers[name.strip().lower()] = val.strip()
        if headers.get("sec-websocket-accept") != expected_accept:
            raise CollectError("CDP WebSocket returned invalid Sec-WebSocket-Accept")

        self._reader_task = asyncio.create_task(self._read_loop())

    async def _send_frame(self, opcode: int, payload: bytes) -> None:
        if self._writer is None or self._closed:
            raise CollectError("CDP connection is closed")
        frame = _encode_ws_frame(opcode, payload)
        async with self._write_lock:
            self._writer.write(frame)
            await self._writer.drain()

    async def _read_frame(self) -> tuple[int, bool, bytes]:
        assert self._reader is not None
        head = await self._reader.readexactly(2)
        b1, b2 = head[0], head[1]
        fin = bool(b1 & 0x80)
        opcode = b1 & 0x0F
        masked = bool(b2 & 0x80)
        length = b2 & 0x7F
        if length == 126:
            length = struct.unpack("!H", await self._reader.readexactly(2))[0]
        elif length == 127:
            length = struct.unpack("!Q", await self._reader.readexactly(8))[0]
        if length > MAX_WS_FRAME_BYTES:
            raise CollectError("CDP frame exceeded safety limit")
        mask = await self._reader.readexactly(4) if masked else b""
        payload = await self._reader.readexactly(length) if length else b""
        if masked:
            payload = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
        return opcode, fin, payload

    async def _read_loop(self) -> None:
        frag_opcode = 0
        frag_parts: list[bytes] = []
        try:
            while not self._closed:
                opcode, fin, payload = await self._read_frame()
                if opcode == 0x8:  # close
                    break
                if opcode == 0x9:  # ping
                    await self._send_frame(0xA, payload)
                    continue
                if opcode == 0xA:  # pong
                    continue
                if opcode in (0x1, 0x2):
                    if fin:
                        msg_bytes = payload
                    else:
                        frag_opcode = opcode
                        frag_parts = [payload]
                        continue
                elif opcode == 0x0:
                    frag_parts.append(payload)
                    if not fin:
                        continue
                    msg_bytes = b"".join(frag_parts)
                    frag_parts.clear()
                    opcode = frag_opcode
                else:
                    continue

                if opcode != 0x1:
                    continue
                msg = json.loads(msg_bytes.decode("utf-8"))
                msg_id = msg.get("id")
                if msg_id is not None:
                    fut = self._pending.pop(msg_id, None)
                    if fut is not None and not fut.done():
                        if "error" in msg:
                            err = msg["error"]
                            fut.set_exception(CollectError(err.get("message") or str(err)))
                        else:
                            fut.set_result(msg.get("result") or {})
                else:
                    session_id = msg.get("sessionId") or ""
                    q = self._event_queues.get(session_id)
                    if q is not None:
                        q.put_nowait((msg.get("method") or "", msg.get("params") or {}))
        except (asyncio.IncompleteReadError, ConnectionError, EOFError):
            pass
        finally:
            self._closed = True
            for fut in list(self._pending.values()):
                if not fut.done():
                    fut.set_exception(CollectError("CDP connection closed"))
            self._pending.clear()

    def subscribe_session(self, session_id: str) -> asyncio.Queue[tuple[str, dict]]:
        q: asyncio.Queue[tuple[str, dict]] = asyncio.Queue()
        self._event_queues[session_id] = q
        return q

    def unsubscribe_session(self, session_id: str) -> None:
        self._event_queues.pop(session_id, None)

    async def call(
        self,
        method: str,
        params: dict | None = None,
        session_id: str | None = None,
        timeout: float = 30.0,
    ) -> dict:
        self._next_id += 1
        msg_id = self._next_id
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[dict] = loop.create_future()
        self._pending[msg_id] = fut
        body: dict = {"id": msg_id, "method": method, "params": params or {}}
        if session_id:
            body["sessionId"] = session_id
        try:
            await self._send_frame(0x1, json.dumps(body).encode("utf-8"))
            return await asyncio.wait_for(fut, timeout=timeout)
        finally:
            self._pending.pop(msg_id, None)

    async def close(self) -> None:
        self._closed = True
        if self._writer is not None:
            try:
                self._writer.write(_encode_ws_frame(0x8, b""))
                await self._writer.drain()
            except OSError:
                pass
            self._writer.close()
            try:
                await self._writer.wait_closed()
            except OSError:
                pass
        if self._reader_task is not None:
            self._reader_task.cancel()
            try:
                await self._reader_task
            except (asyncio.CancelledError, OSError):
                pass


@dataclass
class CollectOptions:
    full_page: bool = False
    tags: list[str] | None = None
    notes: str | None = None
    width: int = DEFAULT_WIDTH
    height: int = DEFAULT_HEIGHT
    scale: int = DEFAULT_SCALE
    concurrency: int = DEFAULT_CONCURRENCY
    load_timeout_s: float = DEFAULT_LOAD_TIMEOUT_S
    settle_ms: int = DEFAULT_SETTLE_MS
    refresh: bool = False
    browser: str | Path | None = None
    retry_timeouts: bool = True
    parent_pid: int | None = None


_ACTIVE_LOCK = threading.Lock()
_ACTIVE_BROWSERS: dict[int, tuple[subprocess.Popen, str | None]] = {}


def _pid_is_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        kernel32.WaitForSingleObject.restype = ctypes.c_ulong
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        synchronize = 0x00100000
        error_invalid_parameter = 87
        wait_object_0 = 0x00000000
        handle = kernel32.OpenProcess(synchronize, False, pid)
        if not handle:
            return ctypes.get_last_error() != error_invalid_parameter
        try:
            return kernel32.WaitForSingleObject(handle, 0) != wait_object_0
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _format_error(exc: BaseException) -> str:
    msg = str(exc).strip()
    if msg:
        return msg
    if isinstance(exc, (TimeoutError, asyncio.TimeoutError)):
        return "Timed out"
    return type(exc).__name__


def _is_timeout_error(exc: BaseException) -> bool:
    if isinstance(exc, (TimeoutError, asyncio.TimeoutError)):
        return True
    if isinstance(exc, CollectError):
        return str(exc).lower().startswith("timed out")
    return False


def _detect_challenge_page(title: str, body_text: str) -> str | None:
    title_l = title.strip().lower()
    body_l = body_text.strip().lower()
    if "just a moment..." in title_l or "attention required! | cloudflare" in title_l:
        return "Blocked by Cloudflare challenge (use Send to extension)"
    if "vercel security checkpoint" in title_l:
        return "Blocked by Vercel Security Checkpoint (use Send to extension)"
    if "ddos-guard" in title_l:
        return "Blocked by DDoS-Guard challenge (use Send to extension)"
    if "access denied" in title_l and (
        len(body_l) < 800 or "cloudflare" in body_l or "reference #" in body_l or "edgesuite" in body_l
    ):
        return "Blocked by Access Denied interstitial (use Send to extension)"
    if "verify you are human" in title_l or (
        len(body_l) < 600
        and (
            "verify you are human" in body_l
            or "enable javascript and cookies to continue" in body_l
            or "checking your browser" in body_l
        )
    ):
        return "Blocked by anti-bot check (use Send to extension)"
    return None


def _register_active_browser(proc: subprocess.Popen, user_data_dir: str | None) -> None:
    with _ACTIVE_LOCK:
        _ACTIVE_BROWSERS[proc.pid] = (proc, user_data_dir)


def _unregister_active_browser(proc: subprocess.Popen) -> None:
    with _ACTIVE_LOCK:
        _ACTIVE_BROWSERS.pop(proc.pid, None)


def _cleanup_all_active() -> None:
    with _ACTIVE_LOCK:
        entries = list(_ACTIVE_BROWSERS.values())
        _ACTIVE_BROWSERS.clear()
    for proc, user_data_dir in entries:
        _terminate_process(proc)
        if user_data_dir:
            shutil.rmtree(user_data_dir, ignore_errors=True)


atexit.register(_cleanup_all_active)


def _sweep_stale_temp_dirs(temp_root: str | Path | None = None) -> int:
    """Remove abandoned screenatlas-cdp-* profile dirs left behind by crashed runs."""
    base = Path(temp_root) if temp_root is not None else Path(tempfile.gettempdir())
    removed = 0
    now = time.time()
    try:
        entries = list(base.glob("screenatlas-cdp-*"))
    except OSError:
        return 0
    for entry in entries:
        if not entry.is_dir():
            continue
        pid_file = entry / _PID_MARKER
        should_remove = False
        if pid_file.is_file():
            try:
                pid = int(pid_file.read_text(encoding="utf-8").strip())
                if not _pid_is_alive(pid):
                    should_remove = True
            except (OSError, ValueError):
                should_remove = True
        else:
            try:
                if now - entry.stat().st_mtime > _STALE_TEMP_AGE_S:
                    should_remove = True
            except OSError:
                pass
        if should_remove:
            try:
                shutil.rmtree(entry)
                removed += 1
            except OSError:
                pass
    return removed


def _start_headless_browser(browser_path: Path, user_data_dir: str) -> tuple[subprocess.Popen, str]:
    args = [
        str(browser_path),
        "--headless=new",
        "--remote-debugging-port=0",
        f"--user-data-dir={user_data_dir}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-background-networking",
        "--disable-renderer-backgrounding",
        "--disable-component-update",
        "--disable-gpu",
        "--hide-scrollbars",
        "--mute-audio",
        "about:blank",
    ]
    popen_kwargs: dict = {
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.PIPE,
        "text": True,
    }
    if os.name == "posix":
        popen_kwargs["start_new_session"] = True
    elif os.name == "nt":
        popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
    proc = subprocess.Popen(args, **popen_kwargs)
    _register_active_browser(proc, user_data_dir)
    try:
        (Path(user_data_dir) / _PID_MARKER).write_text(str(proc.pid), encoding="utf-8")
    except OSError:
        pass
    ws_url_box: list[str] = []
    ready = threading.Event()

    def _drain_stderr() -> None:
        assert proc.stderr is not None
        try:
            for line in proc.stderr:
                if not ws_url_box:
                    match = _LISTENING_RE.search(line)
                    if match:
                        ws_url_box.append(match.group(1))
                        ready.set()
        except OSError:
            pass
        finally:
            ready.set()

    threading.Thread(target=_drain_stderr, daemon=True).start()
    if not ready.wait(timeout=15.0) or not ws_url_box:
        _terminate_process(proc)
        _unregister_active_browser(proc)
        raise CollectError(f"Timed out waiting for headless browser {browser_path.name} DevTools endpoint")
    return proc, ws_url_box[0]


def _terminate_process(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        if os.name == "posix":
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except OSError:
                try:
                    proc.terminate()
                except OSError:
                    pass
        else:
            try:
                proc.terminate()
            except OSError:
                pass
        try:
            proc.wait(timeout=3.0)
        except (OSError, subprocess.TimeoutExpired):
            if os.name == "posix":
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except OSError:
                    pass
            try:
                proc.kill()
                proc.wait(timeout=3.0)
            except (OSError, subprocess.TimeoutExpired):
                pass
    _unregister_active_browser(proc)


async def _capture_one(
    cdp: _CDPClient,
    root: Path,
    url: str,
    options: CollectOptions,
    tags: list[str],
    notes: str | None,
) -> dict:
    created = await cdp.call("Target.createTarget", {"url": "about:blank"})
    target_id = created["targetId"]
    session_id = ""
    try:
        attached = await cdp.call("Target.attachToTarget", {"targetId": target_id, "flatten": True})
        session_id = attached["sessionId"]
        events = cdp.subscribe_session(session_id)

        await cdp.call("Page.enable", session_id=session_id)
        await cdp.call("Runtime.enable", session_id=session_id)
        await cdp.call(
            "Emulation.setDeviceMetricsOverride",
            {
                "width": options.width,
                "height": options.height,
                "deviceScaleFactor": options.scale,
                "mobile": False,
            },
            session_id=session_id,
        )

        deadline = time.monotonic() + options.load_timeout_s
        try:
            nav = await cdp.call(
                "Page.navigate",
                {"url": url},
                session_id=session_id,
                timeout=options.load_timeout_s,
            )
        except (TimeoutError, asyncio.TimeoutError) as exc:
            raise CollectError(f"Timed out navigating ({options.load_timeout_s:.0f}s)") from exc
        if nav.get("errorText"):
            raise CollectError(nav["errorText"])

        saw_dom_content = False
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                if saw_dom_content:
                    break
                raise CollectError(f"Timed out waiting for page load ({options.load_timeout_s:.0f}s)")
            wait_limit = min(remaining, DEFAULT_DOM_FALLBACK_GRACE_S) if saw_dom_content else remaining
            try:
                method, _params = await asyncio.wait_for(events.get(), timeout=wait_limit)
            except (TimeoutError, asyncio.TimeoutError) as exc:
                if saw_dom_content:
                    break
                raise CollectError(f"Timed out waiting for page load ({options.load_timeout_s:.0f}s)") from exc
            if method == "Page.loadEventFired":
                break
            if method == "Page.domContentEventFired":
                saw_dom_content = True

        await cdp.call(
            "Runtime.evaluate",
            {
                "expression": f"{_SETTLE_EXPRESSION}({int(options.settle_ms)})",
                "awaitPromise": True,
                "returnByValue": True,
            },
            session_id=session_id,
            timeout=10.0,
        )

        page_meta: dict = {}
        final_url = url
        title = ""
        body_text = ""
        try:
            eval_res = await cdp.call(
                "Runtime.evaluate",
                {"expression": _PAGE_METADATA_EXPRESSION, "returnByValue": True},
                session_id=session_id,
                timeout=5.0,
            )
            raw_val = (eval_res.get("result") or {}).get("value")
            if isinstance(raw_val, str):
                parsed = json.loads(raw_val)
                if isinstance(parsed.get("url"), str) and parsed["url"]:
                    final_url = parsed["url"]
                if isinstance(parsed.get("title"), str):
                    title = parsed["title"]
                if isinstance(parsed.get("body_text"), str):
                    body_text = parsed["body_text"]
                for key in ("site_name", "description", "keywords", "generator", "og_type"):
                    val = parsed.get(key)
                    if isinstance(val, str) and val.strip():
                        page_meta[key] = val.strip()
        except Exception:
            pass

        challenge_reason = _detect_challenge_page(title, body_text)
        if challenge_reason:
            raise CollectError(challenge_reason)

        shot_params: dict = {"format": "png"}
        if options.full_page:
            metrics = await cdp.call("Page.getLayoutMetrics", session_id=session_id)
            size = metrics.get("cssContentSize") or metrics.get("contentSize") or {}
            content_w = max(1, min(int(size.get("width") or options.width), MAX_FULL_PAGE_HEIGHT))
            content_h = max(1, min(int(size.get("height") or options.height), MAX_FULL_PAGE_HEIGHT))
            # DeviceMetricsOverride already applies options.scale; keep clip.scale=1
            # and fall back to 1x DPR if the scaled full page would exceed MAX_DIMENSION.
            if (content_w * options.scale > MAX_DIMENSION or content_h * options.scale > MAX_DIMENSION) and options.scale > 1:
                await cdp.call(
                    "Emulation.setDeviceMetricsOverride",
                    {
                        "width": options.width,
                        "height": options.height,
                        "deviceScaleFactor": 1,
                        "mobile": False,
                    },
                    session_id=session_id,
                )
                await asyncio.sleep(0.05)
            shot_params = {
                "format": "png",
                "captureBeyondViewport": True,
                "clip": {
                    "x": 0,
                    "y": 0,
                    "width": content_w,
                    "height": content_h,
                    "scale": 1,
                },
            }

        try:
            shot = await cdp.call("Page.captureScreenshot", shot_params, session_id=session_id, timeout=30.0)
        except (TimeoutError, asyncio.TimeoutError) as exc:
            raise CollectError("Timed out capturing screenshot (30s)") from exc
        b64 = shot.get("data")
        if not b64:
            raise CollectError("Browser returned empty screenshot data")
        png_bytes = base64.b64decode(b64)
        stored = store_capture_bytes(
            root,
            png_bytes,
            {
                "url": final_url,
                "title": title,
                "full_page": options.full_page,
                "tags": tags,
                "notes": notes,
                "metadata": page_meta,
            },
        )
        return {
            "url": url,
            "final_url": final_url,
            "title": title,
            "status": stored["status"],
            "id": stored["id"],
        }
    finally:
        if session_id:
            cdp.unsubscribe_session(session_id)
        try:
            await cdp.call("Target.closeTarget", {"targetId": target_id}, timeout=5.0)
        except Exception:
            pass


async def _collect_async(
    root: Path,
    urls: list[str],
    options: CollectOptions,
    tags: list[str],
    notes: str | None,
    on_progress,
    stop_event: threading.Event | None,
) -> dict:
    total = len(urls)
    summary = {
        "total": total,
        "processed": 0,
        "saved": 0,
        "skipped_existing": 0,
        "duplicates": 0,
        "failed": 0,
        "stopped": False,
        "results": [],
    }

    todo = list(urls)
    if not options.refresh:
        checked = check_existing_urls(root, urls)
        existing = checked["existing"]
        todo = checked["missing"]
        for url in urls:
            if url in existing:
                summary["processed"] += 1
                summary["skipped_existing"] += 1
                item = {
                    "url": url,
                    "status": "skipped_existing",
                    "id": existing[url],
                }
                summary["results"].append(item)
                if on_progress:
                    on_progress({"type": "item", "item": item, **summary})

    if not todo or (stop_event and stop_event.is_set()):
        if stop_event and stop_event.is_set():
            summary["stopped"] = True
        return summary

    _sweep_stale_temp_dirs()
    browser_path = find_browser(options.browser)
    concurrency = max(1, min(options.concurrency, len(todo), 10))
    effective_stop = stop_event or threading.Event()
    parent_stop = threading.Event()

    if options.parent_pid is not None:
        def _watch_parent() -> None:
            while not effective_stop.is_set() and not parent_stop.is_set():
                if not _pid_is_alive(options.parent_pid):
                    effective_stop.set()
                    return
                parent_stop.wait(0.5)

        threading.Thread(target=_watch_parent, daemon=True).start()

    with tempfile.TemporaryDirectory(prefix="screenatlas-cdp-", ignore_cleanup_errors=True) as user_data_dir:
        proc, ws_url = _start_headless_browser(browser_path, user_data_dir)
        cdp = _CDPClient(ws_url)
        timed_out_urls: list[str] = []
        active_tasks: list[asyncio.Task] = []

        async def _watch_stop() -> None:
            while not effective_stop.is_set():
                await asyncio.sleep(0.25)
            for task in active_tasks:
                task.cancel()

        stop_task = asyncio.create_task(_watch_stop())
        try:
            await cdp.connect()
            queue: asyncio.Queue[str] = asyncio.Queue()
            for url in todo:
                queue.put_nowait(url)

            async def worker() -> None:
                while not effective_stop.is_set():
                    try:
                        url = queue.get_nowait()
                    except asyncio.QueueEmpty:
                        return
                    item = None
                    try:
                        item = await _capture_one(cdp, root, url, options, tags, notes)
                        if item["status"] == "imported":
                            summary["saved"] += 1
                        else:
                            summary["duplicates"] += 1
                        summary["processed"] += 1
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        if options.retry_timeouts and concurrency > 1 and _is_timeout_error(exc):
                            timed_out_urls.append(url)
                            if on_progress:
                                on_progress({
                                    "type": "status",
                                    "item": {"url": url, "status": "retrying", "error": _format_error(exc)},
                                    **summary,
                                })
                        else:
                            summary["failed"] += 1
                            summary["processed"] += 1
                            item = {
                                "url": url,
                                "status": "failed",
                                "error": _format_error(exc),
                            }
                    finally:
                        queue.task_done()
                    if item is not None:
                        summary["results"].append(item)
                        if on_progress:
                            on_progress({"type": "item", "item": item, **summary})

            workers = [asyncio.create_task(worker()) for _ in range(concurrency)]
            active_tasks.extend(workers)
            await asyncio.gather(*workers, return_exceptions=True)

            if timed_out_urls and not effective_stop.is_set():
                retry_opts = replace(
                    options,
                    concurrency=1,
                    load_timeout_s=max(options.load_timeout_s, DEFAULT_RETRY_TIMEOUT_S),
                    retry_timeouts=False,
                )

                async def retry_worker() -> None:
                    for url in timed_out_urls:
                        if effective_stop.is_set():
                            break
                        if on_progress:
                            on_progress({
                                "type": "status",
                                "item": {"url": url, "status": "retrying"},
                                **summary,
                            })
                        try:
                            item = await _capture_one(cdp, root, url, retry_opts, tags, notes)
                            if item["status"] == "imported":
                                summary["saved"] += 1
                            else:
                                summary["duplicates"] += 1
                        except asyncio.CancelledError:
                            raise
                        except Exception as exc:
                            summary["failed"] += 1
                            item = {
                                "url": url,
                                "status": "failed",
                                "error": _format_error(exc),
                            }
                        summary["processed"] += 1
                        summary["results"].append(item)
                        if on_progress:
                            on_progress({"type": "item", "item": item, **summary})

                retry_task = asyncio.create_task(retry_worker())
                active_tasks.append(retry_task)
                await asyncio.gather(retry_task, return_exceptions=True)

            if effective_stop.is_set():
                summary["stopped"] = True
            try:
                await cdp.call("Browser.close", timeout=2.0)
            except Exception:
                pass
        finally:
            parent_stop.set()
            stop_task.cancel()
            try:
                await stop_task
            except (asyncio.CancelledError, Exception):
                pass
            await cdp.close()
            _terminate_process(proc)
    return summary


def collect_urls(
    root: str | Path,
    urls: list[str],
    options: CollectOptions | None = None,
    on_progress=None,
    stop_event: threading.Event | None = None,
) -> dict:
    """Validate inputs and run headless batch capture into a v2 ScreenAtlas library."""
    opts = options or CollectOptions()
    try:
        clean_urls = _clean_urls(urls)
        clean_tags = _clean_tags(opts.tags)
        clean_notes = _clean_text(opts.notes, "notes", 4000)
    except CaptureError as exc:
        raise CollectError(str(exc)) from exc
    if not 320 <= opts.width <= 3840 or not 240 <= opts.height <= 3840:
        raise CollectError("Viewport width/height must be between 320x240 and 3840x3840")
    if opts.scale not in (1, 2, 3):
        raise CollectError("Scale must be 1, 2, or 3")
    root_path = Path(os.path.abspath(root))
    return asyncio.run(
        _collect_async(root_path, clean_urls, opts, clean_tags, clean_notes, on_progress, stop_event)
    )
