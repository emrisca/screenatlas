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
from http.server import BaseHTTPRequestHandler
import hmac
import json
import os
from pathlib import Path
import secrets
import sqlite3
import struct
import threading
from urllib.parse import urlsplit

from .importer import PNG_SIGNATURE, _import_png_data, _open_writable_catalog, _read_png
from .library import _validate_database, require_catalog, require_catalog_with_identity
from .loopback import LoopbackHTTPServer, host_allowed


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
MAX_AUTO_TAGS = 7
METADATA_LIMITS = {
    "title": 300,
    "site_name": 200,
    "description": 1000,
    "keywords": 500,
    "generator": 200,
    "og_type": 100,
}
CAPTURE_SCHEMES = frozenset({"http", "https", "file"})
QUEUE_SCHEMES = frozenset({"http", "https"})
EXTENSION_ORIGIN_SCHEMES = frozenset(
    {"chrome-extension", "moz-extension", "safari-web-extension", "ms-browser-extension"}
)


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


def _clean_urls(value):
    if not isinstance(value, list):
        raise CaptureError(400, "urls must be an array of strings")
    if not value:
        raise CaptureError(400, "urls must contain at least one URL")
    # No fixed URL count: the request body limit bounds the batch instead, and
    # the extension captures a few tabs at a time so long lists stay cheap.
    urls = []
    for item in value:
        url = _clean_text(item, "url", MAX_URL_LENGTH, required=True)
        try:
            scheme = urlsplit(url).scheme.lower()
        except ValueError:
            raise CaptureError(400, "urls must contain valid URLs") from None
        if scheme not in QUEUE_SCHEMES:
            raise CaptureError(400, "urls must start with http:// or https://")
        if url not in urls:
            urls.append(url)
    return urls


def queue_capture_batch(payload):
    """Validate a batch of URLs handed to the extension by the desktop app."""
    if not isinstance(payload, dict):
        raise CaptureError(400, "queue body must be a JSON object")
    urls = _clean_urls(payload.get("urls"))
    full_page = payload.get("full_page", False)
    if not isinstance(full_page, bool):
        raise CaptureError(400, "full_page must be true or false")
    tags = _clean_tags(payload.get("tags"))
    notes = _clean_text(payload.get("notes"), "notes", MAX_NOTES_LENGTH)
    return {"urls": urls, "full_page": full_page, "tags": tags, "notes": notes,
            "queued_at": _timestamp(), "done": []}


def _pending_urls(batch):
    """URLs in a queued batch that the extension has not acknowledged yet."""
    done = set(batch.get("done") or ())
    return [url for url in batch["urls"] if url not in done]


def _clean_meta_text(value, limit):
    if value is None:
        return None
    if not isinstance(value, str):
        raise CaptureError(400, "metadata values must be strings")
    value = "".join(char if ord(char) >= 32 and ord(char) != 127 else " " for char in value)
    value = " ".join(value.split())[:limit].strip()
    return value or None


def _clean_metadata(value):
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise CaptureError(400, "metadata must be a JSON object")
    unknown = sorted(set(value) - set(METADATA_LIMITS))
    if unknown:
        raise CaptureError(400, f"metadata contains unknown fields: {unknown}")
    metadata = {}
    for name, limit in METADATA_LIMITS.items():
        cleaned = _clean_meta_text(value.get(name), limit)
        if cleaned:
            metadata[name] = cleaned
    return metadata


def _automatic_metadata(metadata, url):
    """Map page metadata into empty catalog fields, or None when none was sent."""
    if not metadata:
        return None
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        scheme = parts.scheme.lower()
    except ValueError:
        host, scheme = "", ""
    if host.startswith("www."):
        host = host[4:]
    tags = []
    for keyword in (metadata.get("keywords") or "").split(","):
        keyword = keyword.strip()[:MAX_TAG_LENGTH]
        if keyword and keyword.casefold() not in {tag.casefold() for tag in tags}:
            tags.append(keyword)
        if len(tags) >= MAX_AUTO_TAGS - 1:
            break
    generator = metadata.get("generator")
    if generator:
        generator = generator.split(" ", 1)[0][:MAX_TAG_LENGTH]
        if generator.casefold() not in {tag.casefold() for tag in tags}:
            tags.append(generator)
    return {
        "app": metadata.get("site_name") or (host or None),
        "screen": metadata.get("title"),
        "platform": "Web" if scheme in QUEUE_SCHEMES else None,
        "notes": metadata.get("description"),
        "tags": tags[:MAX_AUTO_TAGS],
    }


def _validate_png_bytes(data):
    if not isinstance(data, (bytes, bytearray)) or not data:
        raise CaptureError(400, "image must be PNG bytes")
    data = bytes(data)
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


def _decode_image(payload):
    image = payload.get("image")
    if not isinstance(image, str) or not image:
        raise CaptureError(400, "image must be a base64 PNG string")
    try:
        data = base64.b64decode(image, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise CaptureError(400, "image must be valid base64") from exc
    return _validate_png_bytes(data)


def _provenance_note(title, width, height, full_page):
    kind = "full page" if full_page else "viewport"
    label = f'"{title}"' if title else "untitled page"
    return f"Browser capture of {label}: {width}x{height} px {kind}."


def check_existing_urls(root, urls):
    """Return which supplied URLs already exist in catalog provenance."""
    urls = _clean_urls(urls)
    root = Path(os.path.abspath(root))
    catalog, identity = require_catalog_with_identity(root)
    uri = catalog.absolute().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        current = catalog.lstat()
        if (current.st_dev, current.st_ino) != identity:
            raise CaptureError(500, f"catalog changed before reading: {catalog}")
        version = _validate_database(db, catalog)
        if version != 2:
            return {"existing": {}, "missing": list(urls)}
        existing = {}
        for index in range(0, len(urls), 200):
            chunk = urls[index:index + 200]
            placeholders = ",".join("?" for _ in chunk)
            rows = db.execute(
                f"SELECT source_url, MIN(screenshot_id) FROM provenance "
                f"WHERE source_url IN ({placeholders}) GROUP BY source_url",
                chunk,
            ).fetchall()
            for source_url, screenshot_id in rows:
                existing[source_url] = screenshot_id
        missing = [url for url in urls if url not in existing]
        return {"existing": existing, "missing": missing}


def store_capture_bytes(root, data, payload):
    """Validate PNG bytes and capture metadata, import them, and return a JSON-ready result."""
    if not isinstance(payload, dict):
        raise CaptureError(400, "capture metadata must be a JSON object")
    data, width, height = _validate_png_bytes(data)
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
    metadata = _clean_metadata(payload.get("metadata"))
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
    digest = hashlib.sha256(data).hexdigest()
    captured_at = _timestamp()
    with closing(_open_writable_catalog(root)) as db:
        # Refuse v1 before importing, so a rejected capture cannot add a raw row.
        if _validate_database(db, catalog) != 2:
            raise CaptureError(409, "browser capture requires a version 2 catalog; "
                                    "run `python -m screenatlas migrate` first")
        imported = _import_png_data(root, data, db=db)
        with db:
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
            auto = _automatic_metadata(metadata, url)
            effective_notes = notes if notes is not None else (auto["notes"] if auto else None)
            effective_tags = list(tags)
            if auto:
                for tag in auto["tags"]:
                    if tag.casefold() not in {existing.casefold() for existing in effective_tags}:
                        effective_tags.append(tag)
            effective_tags = effective_tags[:MAX_TAGS]
            if effective_notes is not None or (auto and (auto["app"] or auto["screen"] or auto["platform"])):
                db.execute("INSERT OR IGNORE INTO screenshot_metadata (screenshot_id) VALUES (?)",
                           (screenshot_id,))
                if auto and auto["app"]:
                    db.execute("INSERT OR IGNORE INTO apps (name) VALUES (?)", (auto["app"],))
                    app_id = db.execute("SELECT id FROM apps WHERE name = ?", (auto["app"],)).fetchone()[0]
                    db.execute("UPDATE screenshot_metadata SET app_id = ? WHERE screenshot_id = ?",
                               (app_id, screenshot_id))
                for field in ("platform", "screen"):
                    if auto and auto[field]:
                        db.execute(f"UPDATE screenshot_metadata SET {field} = ? WHERE screenshot_id = ?",
                                   (auto[field], screenshot_id))
                if effective_notes is not None:
                    db.execute("UPDATE screenshot_metadata SET notes = ? WHERE screenshot_id = ?",
                               (effective_notes, screenshot_id))
            for tag in effective_tags:
                db.execute("INSERT OR IGNORE INTO tags (name) VALUES (?)", (tag,))
                tag_id = db.execute("SELECT id FROM tags WHERE name = ?", (tag,)).fetchone()[0]
                db.execute("INSERT INTO screenshot_tags (screenshot_id, tag_id) VALUES (?, ?)",
                           (screenshot_id, tag_id))
    return {"status": "imported", "id": screenshot_id, "sha256": digest,
            "width": width, "height": height, "url": url, "title": title,
            "captured_at": captured_at, "full_page": full_page}


def store_capture(root, payload):
    """Validate one JSON capture payload, import it, and return a JSON-ready result."""
    if not isinstance(payload, dict):
        raise CaptureError(400, "capture body must be a JSON object")
    data, _width, _height = _decode_image(payload)
    return store_capture_bytes(root, data, payload)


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
        if path in ("/capture/status", "/capture/queue"):
            if not self._authorized():
                return self._error(401, "capture token missing or invalid; start the bridge again "
                                        "and reopen the extension popup")
            with self.server.queue_lock:
                batch = self.server.queue
            if path == "/capture/queue":
                return self._json(200, {"queue": batch})
            with self.server.stats_lock:
                stats = dict(self.server.stats)
            return self._json(200, {"status": "ok", "library": str(self.server.root),
                                    "queued": len(_pending_urls(batch)) if batch else 0,
                                    "completed": len(batch["done"]) if batch else 0, **stats})
        return self._error(404, "not found")

    def do_OPTIONS(self):
        if not self._host_allowed():
            return self._error(403, "the Host header is not loopback")
        origin = self._origin()
        self.send_response(204)
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Vary", "Origin")
        if origin:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-ScreenAtlas-Token, X-ScreenAtlas-Meta")
            self.send_header("Access-Control-Max-Age", "600")
            if self.headers.get("Access-Control-Request-Private-Network", "").lower() == "true":
                self.send_header("Access-Control-Allow-Private-Network", "true")
        self.end_headers()

    def do_POST(self):
        if not self._host_allowed():
            return self._error(403, "the Host header is not loopback")
        path = urlsplit(self.path).path
        if path not in ("/capture", "/capture/queue", "/capture/queue/ack", "/capture/check-urls"):
            return self._error(404, "not found")
        if not self._authorized():
            return self._error(401, "capture token missing or invalid; start the bridge again "
                                    "and reopen the extension popup")
        if path == "/capture/queue":
            try:
                batch = queue_capture_batch(self._read_json())
            except CaptureError as exc:
                return self._error(exc.status, str(exc))
            with self.server.queue_lock:
                self.server.queue = batch
            return self._json(200, {"queued": len(batch["urls"]), "queue": batch})
        if path == "/capture/queue/ack":
            try:
                url = _clean_text(self._read_json().get("url"), "url", MAX_URL_LENGTH,
                                  required=True)
            except CaptureError as exc:
                return self._error(exc.status, str(exc))
            with self.server.queue_lock:
                batch = self.server.queue
                if batch is None:
                    return self._error(409, "there is no queued batch to mark as done")
                if url not in batch["urls"]:
                    return self._error(400, "url is not part of the queued batch")
                done = batch.setdefault("done", [])
                if url not in done:
                    done.append(url)
                remaining = len(_pending_urls(batch))
                completed = len(done)
            return self._json(200, {"queued": remaining, "completed": completed,
                                    "queue": batch})
        if path == "/capture/check-urls":
            try:
                body = self._read_json()
                result = check_existing_urls(self.server.root, body.get("urls"))
            except CaptureError as exc:
                return self._error(exc.status, str(exc))
            except (OSError, sqlite3.Error) as exc:
                return self._error(500, f"the local library could not be read: {exc}")
            return self._json(200, result)
        try:
            content_type = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
            if content_type in ("image/png", "application/octet-stream"):
                raw_png, payload = self._read_binary_capture()
                result = store_capture_bytes(self.server.root, raw_png, payload)
            else:
                payload = self._read_json()
                result = store_capture(self.server.root, payload)
        except CaptureError as exc:
            return self._error(exc.status, str(exc))
        except (OSError, sqlite3.Error) as exc:
            return self._error(500, f"the local library could not be updated: {exc}")
        with self.server.stats_lock:
            self.server.stats["captures"] += 1
            self.server.stats["last_capture_at"] = _timestamp()
            self.server.stats["last_url"] = payload.get("url")
        return self._json(200, result)

    def do_DELETE(self):
        if not self._host_allowed():
            return self._error(403, "the Host header is not loopback")
        if urlsplit(self.path).path != "/capture/queue":
            return self._error(404, "not found")
        if not self._authorized():
            return self._error(401, "capture token missing or invalid; start the bridge again "
                                    "and reopen the extension popup")
        with self.server.queue_lock:
            self.server.queue = None
        return self._json(200, {"queue": None})

    def _host_allowed(self):
        return host_allowed(self.headers.get("Host", ""), self.server.server_port)

    def _authorized(self):
        provided = self.headers.get("X-ScreenAtlas-Token", "")
        return bool(provided) and hmac.compare_digest(provided, self.server.token)

    def _origin(self):
        """Return a browser-extension origin, or None for anything else."""
        origin = self.headers.get("Origin")
        if not origin:
            return None
        try:
            scheme = urlsplit(origin).scheme.lower()
        except ValueError:
            return None
        return origin if scheme in EXTENSION_ORIGIN_SCHEMES else None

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

    def _read_binary_capture(self):
        raw_meta = self.headers.get("X-ScreenAtlas-Meta")
        if raw_meta is None or not raw_meta.strip():
            raise CaptureError(400, "missing X-ScreenAtlas-Meta header")
        if len(raw_meta) > 32768:
            raise CaptureError(400, "X-ScreenAtlas-Meta header is too large")
        try:
            # HTTP headers arrive decoded as latin-1; recover UTF-8 if sent directly.
            meta_text = raw_meta.encode("latin-1").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            meta_text = raw_meta
        try:
            payload = json.loads(meta_text)
        except ValueError as exc:
            raise CaptureError(400, "X-ScreenAtlas-Meta is not valid JSON") from exc
        if not isinstance(payload, dict):
            raise CaptureError(400, "X-ScreenAtlas-Meta must be a JSON object")
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            raise CaptureError(411, "missing Content-Length")
        try:
            length = int(raw_length)
        except ValueError:
            raise CaptureError(400, "invalid Content-Length") from None
        if length <= 0:
            raise CaptureError(400, "empty capture body")
        if length > MAX_IMAGE_BYTES:
            raise CaptureError(413, f"image must be at most {MAX_IMAGE_BYTES // (1024 * 1024)} MiB")
        data = self.rfile.read(length)
        if len(data) != length:
            raise CaptureError(400, "incomplete capture body")
        return data, payload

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
        origin = self._origin()
        if origin:
            self.send_header("Access-Control-Allow-Origin", origin)
        self.send_header("Vary", "Origin")
        self.end_headers()
        self.wfile.write(body)


def capture_server(root, port=DEFAULT_PORT):
    """Bind the capture bridge to loopback; port 0 selects a free port."""
    if not isinstance(port, int) or isinstance(port, bool) or not 0 <= port <= 65535:
        raise ValueError("port must be between 0 and 65535")
    root = Path(os.path.abspath(root))
    require_catalog(root)
    server = LoopbackHTTPServer((LOOPBACK, port), CaptureHandler)
    server.daemon_threads = True
    server.root = root
    server.token = secrets.token_urlsafe(32)
    server.queue = None
    server.queue_lock = threading.Lock()
    server.stats = {"captures": 0, "last_capture_at": None, "last_url": None}
    server.stats_lock = threading.Lock()
    return server
