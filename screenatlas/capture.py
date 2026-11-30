"""A loopback-only bridge for user-triggered captures from a web browser.

The bridge is explicit opt-in: the user starts it, loads a small local
extension, and clicks a capture button for each page. It accepts only a PNG
plus that page's URL and title, and optional tags/notes. It never reads
cookies, credentials, tokens, browser storage, or history, never navigates,
and makes no outbound network requests. A token issued for one server run
separates the bridge from ordinary web-page requests.
"""
from contextlib import closing
from datetime import datetime, timezone
import base64
import binascii
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hmac
import json
import os
from pathlib import Path
import secrets
import sqlite3
import struct
from urllib.parse import urlsplit

from .importer import PNG_SIGNATURE, _import_png_data, _open_writable_catalog, _read_png
from .library import _validate_database, require_catalog
from .loopback import host_allowed


LOOPBACK = "127.0.0.1"
DEFAULT_PORT = 8766
MAX_IMAGE_BYTES = 64 * 1024 * 1024
MAX_REQUEST_BYTES = 90 * 1024 * 1024
MAX_DIMENSION = 20000
MAX_URL_LENGTH = 4096
MAX_TITLE_LENGTH = 512
MAX_NOTES_LENGTH = 4000
MAX_TAGS = 20
MAX_TAG_LENGTH = 64
CAPTURE_SCHEMES = frozenset({"http", "https", "file"})


class CaptureError(ValueError):
    """A capture request that must be answered with a specific HTTP status."""

    def __init__(self, status, detail):
        super().__init__(detail)
        self.status = status


def _timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _clean_text(value, name, limit, required=False):
    if value is None:
        if required:
            raise CaptureError(400, f"{name} is required")
        return None
    if not isinstance(value, str):
        raise CaptureError(400, f"{name} must be a string")
    value = value.strip()
    if required and not value:
        raise CaptureError(400, f"{name} is required")
    if len(value) > limit:
        raise CaptureError(400, f"{name} must be at most {limit} characters")
    if any(ord(char) < 32 or ord(char) == 127 for char in value):
        raise CaptureError(400, f"{name} must not contain control characters")
    return value or None


def _clean_tags(value):
    if value is None:
        return []
    if not isinstance(value, list):
        raise CaptureError(400, "tags must be an array of strings")
    if len(value) > MAX_TAGS:
        raise CaptureError(400, f"tags must contain at most {MAX_TAGS} values")
    tags = []
    for tag in value:
        if not isinstance(tag, str):
            raise CaptureError(400, "tags must be an array of strings")
        tag = tag.strip()
        if not tag:
            raise CaptureError(400, "tags must not be empty")
        if len(tag) > MAX_TAG_LENGTH:
            raise CaptureError(400, f"tags must be at most {MAX_TAG_LENGTH} characters")
        if any(ord(char) < 32 or ord(char) == 127 for char in tag):
            raise CaptureError(400, "tags must not contain control characters")
        if tag not in tags:
            tags.append(tag)
    return tags


def _decode_image(payload):
    image = payload.get("image")
    if not isinstance(image, str) or not image:
        raise CaptureError(400, "image must be a base64 PNG string")
    try:
        data = base64.b64decode(image, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise CaptureError(400, "image must be valid base64") from exc
    if len(data) > MAX_IMAGE_BYTES:
        raise CaptureError(413, f"image must be at most {MAX_IMAGE_BYTES // (1024 * 1024)} MiB")
    if not data.startswith(PNG_SIGNATURE) or len(data) < 24:
        raise CaptureError(400, "image is not a PNG")
    width, height = struct.unpack(">II", data[16:24])
    if not (1 <= width <= MAX_DIMENSION and 1 <= height <= MAX_DIMENSION):
        raise CaptureError(400, f"image dimensions must be between 1 and {MAX_DIMENSION} pixels")
    try:
        data = _read_png("browser capture", data)
    except ValueError as exc:
        raise CaptureError(400, str(exc)) from exc
    return data, width, height


def _provenance_note(title, width, height, full_page):
    kind = "full page" if full_page else "viewport"
    label = f'"{title}"' if title else "untitled page"
    return f"Browser capture of {label}: {width}x{height} px {kind}."


def store_capture(root, payload):
    """Validate one capture payload, import it, and return a JSON-ready result."""
    if not isinstance(payload, dict):
        raise CaptureError(400, "capture body must be a JSON object")
    data, width, height = _decode_image(payload)
    url = _clean_text(payload.get("url"), "url", MAX_URL_LENGTH, required=True)
    try:
        scheme = urlsplit(url).scheme.lower()
    except ValueError:
        raise CaptureError(400, "url is not a valid URL") from None
    if scheme not in CAPTURE_SCHEMES:
        raise CaptureError(400, "url must start with http://, https://, or file://")
    title = _clean_text(payload.get("title"), "title", MAX_TITLE_LENGTH)
    notes = _clean_text(payload.get("notes"), "notes", MAX_NOTES_LENGTH)
    tags = _clean_tags(payload.get("tags"))
    full_page = payload.get("full_page", False)
    if not isinstance(full_page, bool):
        raise CaptureError(400, "full_page must be true or false")
    for name, expected in (("viewport_width", width), ("viewport_height", height)):
        value = payload.get(name)
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_DIMENSION:
            raise CaptureError(400, f"{name} must be an integer between 1 and {MAX_DIMENSION}")
        if value != expected:
            raise CaptureError(400, f"{name} does not match the captured PNG dimensions")

    root = Path(os.path.abspath(root))
    catalog = root / "catalog.sqlite3"
    # Refuse v1 before importing, so a rejected capture cannot add a raw row.
    with closing(_open_writable_catalog(root)) as db:
        if _validate_database(db, catalog) != 2:
            raise CaptureError(409, "browser capture requires a version 2 catalog; "
                                    "run `python -m screenatlas migrate` first")

    digest = hashlib.sha256(data).hexdigest()
    imported = _import_png_data(root, data)
    captured_at = _timestamp()
    with closing(_open_writable_catalog(root)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT id FROM screenshots WHERE sha256 = ?", (digest,)).fetchone()
        if row is None:
            raise CaptureError(500, "the captured image was not cataloged")
        screenshot_id = row[0]
        if not imported:
            return {"status": "duplicate", "id": screenshot_id, "sha256": digest}
        summary = _provenance_note(title, width, height, full_page)
        db.execute("INSERT INTO provenance (screenshot_id, source_url, captured_at, notes) "
                   "VALUES (?, ?, ?, ?)", (screenshot_id, url, captured_at, summary))
        if notes is not None:
            db.execute("INSERT OR IGNORE INTO screenshot_metadata (screenshot_id) VALUES (?)",
                       (screenshot_id,))
            db.execute("UPDATE screenshot_metadata SET notes = ? WHERE screenshot_id = ?",
                       (notes, screenshot_id))
        for tag in tags:
            db.execute("INSERT OR IGNORE INTO tags (name) VALUES (?)", (tag,))
            tag_id = db.execute("SELECT id FROM tags WHERE name = ?", (tag,)).fetchone()[0]
            db.execute("INSERT INTO screenshot_tags (screenshot_id, tag_id) VALUES (?, ?)",
                       (screenshot_id, tag_id))
    return {"status": "imported", "id": screenshot_id, "sha256": digest,
            "width": width, "height": height, "url": url, "title": title,
            "captured_at": captured_at, "full_page": full_page}


class CaptureHandler(BaseHTTPRequestHandler):
    server_version = "ScreenAtlasCapture"
    sys_version = ""
    timeout = 30

    def do_GET(self):
        if not self._host_allowed():
            return self._error(403, "the Host header is not loopback")
        path = urlsplit(self.path).path
        if path == "/capture/pair":
            return self._json(200, {"token": self.server.token, "library": str(self.server.root),
                                    "max_image_bytes": MAX_IMAGE_BYTES})
        if path == "/capture/health":
            return self._json(200, {"status": "ok", "library": str(self.server.root)})
        return self._error(404, "not found")

    def do_POST(self):
        if not self._host_allowed():
            return self._error(403, "the Host header is not loopback")
        if urlsplit(self.path).path != "/capture":
            return self._error(404, "not found")
        if not self._authorized():
            return self._error(401, "capture token missing or invalid; start the bridge again "
                                    "and reopen the extension popup")
        try:
            payload = self._read_json()
            result = store_capture(self.server.root, payload)
        except CaptureError as exc:
            return self._error(exc.status, str(exc))
        except (OSError, sqlite3.Error) as exc:
            return self._error(500, f"the local library could not be updated: {exc}")
        return self._json(200, result)

    def _host_allowed(self):
        return host_allowed(self.headers.get("Host", ""), self.server.server_port)

    def _authorized(self):
        provided = self.headers.get("X-ScreenAtlas-Token", "")
        return bool(provided) and hmac.compare_digest(provided, self.server.token)

    def _read_json(self):
        content_type = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        if content_type != "application/json":
            raise CaptureError(415, "capture body must be application/json")
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            raise CaptureError(411, "missing Content-Length")
        try:
            length = int(raw_length)
        except ValueError:
            raise CaptureError(400, "invalid Content-Length") from None
        if length <= 0:
            raise CaptureError(400, "empty capture body")
        if length > MAX_REQUEST_BYTES:
            raise CaptureError(413, f"capture body must be at most {MAX_REQUEST_BYTES // (1024 * 1024)} MiB")
        body = self.rfile.read(length)
        if len(body) != length:
            raise CaptureError(400, "incomplete capture body")
        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise CaptureError(400, "capture body is not valid JSON") from exc
        if not isinstance(payload, dict):
            raise CaptureError(400, "capture body must be a JSON object")
        return payload

    def _error(self, status, detail):
        return self._json(status, {"error": "capture failed", "detail": detail})

    def _json(self, status, payload):
        body = json.dumps(payload, ensure_ascii=True).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'none'")
        self.end_headers()
        self.wfile.write(body)


def capture_server(root, port=DEFAULT_PORT):
    """Bind the capture bridge to loopback; port 0 selects a free port."""
    if not isinstance(port, int) or isinstance(port, bool) or not 0 <= port <= 65535:
        raise ValueError("port must be between 0 and 65535")
    root = Path(os.path.abspath(root))
    require_catalog(root)
    server = ThreadingHTTPServer((LOOPBACK, port), CaptureHandler)
    server.daemon_threads = True
    server.root = root
    server.token = secrets.token_urlsafe(32)
    return server
