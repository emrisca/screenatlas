"""A small loopback-only browser gallery for one local ScreenAtlas library.

The server uses only the Python standard library, binds to 127.0.0.1, validates
the Host header, and reads images only through the library's managed
``screens/<sha256>.png`` naming convention.
"""
from http.server import BaseHTTPRequestHandler
import json
import os
from pathlib import Path
import re
import sqlite3
from string import Template
from urllib.parse import parse_qs, urlsplit

from .browse import filter_screenshots, full_text_search, read_screenshots
from .importer import import_png_folder
from .library import require_catalog
from .loopback import LoopbackHTTPServer, host_allowed
from .metadata import (delete_screenshot, edit_metadata, find_duplicate_groups,
                       remove_duplicates)
from .similarity import _managed_image


LOOPBACK = "127.0.0.1"
DEFAULT_PORT = 8765
MAX_FORM_BYTES = 64 * 1024
SCREEN_PATH = re.compile(r"/screens/([1-9][0-9]*)")
IMAGE_PATH = re.compile(r"/image/([1-9][0-9]*)")
API_SCREEN_PATH = re.compile(r"/api/screens/([1-9][0-9]*)")
CAPTURE_NOTE = re.compile(
    r'^Browser capture of (?P<label>.+): (?P<width>[0-9]+)x(?P<height>[0-9]+) px (?P<mode>viewport|full page)\.$')
IMPORT_STATUSES = ("imported", "duplicate", "skipped", "failed")


PAGE = Template("""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>$title — ScreenAtlas</title>
<style>
:root { color-scheme: dark; }
* { box-sizing: border-box; }
body { font-family: -apple-system, BlinkMacSystemFont, "Inter", "Segoe UI", system-ui, sans-serif; font-size: 13.5px; margin: 0 auto; max-width: 1320px; padding: 1rem 1.5rem 3rem; line-height: 1.45; background: #09090b; color: #f4f4f5; -webkit-font-smoothing: antialiased; }
a { color: inherit; text-decoration: none; }
a:hover { color: #ffffff; }
header { display: flex; flex-wrap: wrap; gap: .75rem; align-items: baseline; border-bottom: 1px solid rgba(255,255,255,.08); padding-bottom: .85rem; margin-bottom: 1.15rem; }
header a.brand { font-weight: 650; text-decoration: none; font-size: 1.05rem; letter-spacing: -.01em; color: #f4f4f5; }
.muted { color: #a1a1aa; }
form.filters { display: grid; grid-template-columns: repeat(auto-fit, minmax(155px, 1fr)); gap: .65rem .85rem; align-items: end; padding: .9rem 1rem; border: 1px solid rgba(255,255,255,.08); border-radius: 6px; background: #101013; margin-bottom: 1.15rem; }
label { display: flex; flex-direction: column; gap: .25rem; font-size: .78rem; color: #a1a1aa; font-weight: 500; }
input, textarea, button { font: inherit; font-size: .85rem; padding: .4rem .6rem; border-radius: 4px; border: 1px solid rgba(255,255,255,.12); background: #0d0d10; color: #f4f4f5; outline: none; }
input:focus, textarea:focus { border-color: rgba(94,106,210,.55); }
button { cursor: pointer; background: #f4f4f5; border-color: #f4f4f5; color: #09090b; font-weight: 600; }
button:hover { background: #ffffff; }
.actions { display: flex; gap: .65rem; align-items: center; }
.grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(220px, 1fr)); gap: .9rem; }
.card { border: 1px solid rgba(255,255,255,.08); border-radius: 6px; overflow: hidden; text-decoration: none; display: flex; flex-direction: column; background: #101013; transition: border-color .12s ease, background-color .12s ease; }
.card:hover { border-color: rgba(255,255,255,.22); background: #151519; }
.card img { width: 100%; height: 150px; object-fit: cover; object-position: top center; background: #050507; border-bottom: 1px solid rgba(255,255,255,.08); display: block; }
.card .meta { padding: .6rem .75rem; font-size: .82rem; display: flex; flex-direction: column; gap: .18rem; }
.card .meta strong { display: block; color: #f4f4f5; font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.panel { border: 1px solid rgba(255,255,255,.08); border-radius: 6px; padding: 1rem; margin-bottom: 1rem; background: #101013; }
.detail { display: grid; grid-template-columns: minmax(0, 1.35fr) minmax(0, 1fr); gap: 1.5rem; align-items: start; }
.detail img { width: 100%; height: auto; border-radius: 6px; border: 1px solid rgba(255,255,255,.1); background: #050507; }
table { border-collapse: collapse; width: 100%; font-size: .85rem; }
th, td { text-align: left; padding: .45rem .55rem; border-bottom: 1px solid rgba(255,255,255,.07); vertical-align: top; word-break: break-word; }
th { width: 7.5rem; color: #71717a; font-weight: 550; }
textarea { min-height: 5rem; resize: vertical; }
.notice { background: rgba(94,106,210,.14); border: 1px solid rgba(94,106,210,.38); color: #d4d8ff; padding: .6rem .85rem; border-radius: 5px; margin-bottom: 1rem; }
.error { background: rgba(239,68,68,.14); border: 1px solid rgba(248,113,113,.38); color: #fecaca; padding: .6rem .85rem; border-radius: 5px; margin-bottom: 1rem; }
.results { width: 100%; }
.import-results { display: grid; gap: .2rem; }
.import-row { display: flex; gap: .75rem; padding: .35rem 0; border-bottom: 1px solid rgba(255,255,255,.07); font-size: .85rem; }
.import-row strong { min-width: 5.5rem; }
.import-row span:last-child { margin-left: auto; text-align: right; }
@media (max-width: 760px) { .detail { grid-template-columns: 1fr; } }
</style>
</head>
<body>
<header><a class="brand" href="/">ScreenAtlas</a><span class="muted">local gallery</span><span class="muted">loopback only · no uploads</span></header>
""")

PAGE_TAIL = """</body>
</html>
"""


def _escape(value):
    from html import escape
    return escape("" if value is None else str(value), quote=True)


def _page_start(title):
    return PAGE.substitute(title=_escape(title))


def _page(title, body):
    return _page_start(title) + body + PAGE_TAIL


def _value(params, name):
    return _escape(params.get(name, [""])[0])


def _bound(params, name):
    raw = params.get(name, [""])[0].strip()
    if not raw:
        return None
    try:
        number = int(raw)
    except ValueError:
        raise ValueError(f"{name} must be a positive integer") from None
    if number <= 0:
        raise ValueError(f"{name} must be a positive integer")
    return number


def search_entries(root, params):
    """Run one gallery query and return (matching entries, all entries)."""
    query = params.get("q", [""])[0].strip()
    fts = params.get("fts", [""])[0] == "1"
    filters = {
        "app": params.get("app", [""])[0].strip() or None,
        "platform": params.get("platform", [""])[0].strip() or None,
        "flow": params.get("flow", [""])[0].strip() or None,
        "tags": [tag.strip() for tag in params.get("tag", []) if tag.strip()],
    }
    for name in ("min_width", "max_width", "min_height", "max_height"):
        filters[name] = _bound(params, name)
    all_entries = read_screenshots(root)
    if query and fts:
        entries = full_text_search(root, query)
    elif query:
        entries = read_screenshots(root, query=query)
    else:
        entries = all_entries
    return filter_screenshots(entries, filters), all_entries


def _facets(entries, field):
    values = {entry[field] for entry in entries if isinstance(entry.get(field), str)}
    return sorted(values, key=lambda value: (value.casefold(), value))


def _datalist(name, values):
    options = "".join(f'<option value="{_escape(value)}">' for value in values)
    return f'<datalist id="{name}">{options}</datalist>'


def render_index(root, params, entries, all_entries):
    tags = [tag for tag in params.get("tag", []) if tag.strip()]
    query = params.get("q", [""])[0]
    fts = params.get("fts", [""])[0] == "1"
    cards = []
    for entry in entries:
        title = entry.get("app") or entry.get("flow") or entry["relative_path"].rsplit("/", 1)[-1]
        subtitle = " · ".join(str(entry[name]) for name in ("platform", "flow") if entry.get(name))
        if entry.get("tags"):
            subtitle = f"{subtitle} · {', '.join(entry['tags'])}" if subtitle else ", ".join(entry["tags"])
        notes = entry.get("notes")
        notes_line = ""
        if notes:
            short_notes = notes[:160] + ("…" if len(notes) > 160 else "")
            notes_line = f'<span class="muted">{_escape(short_notes)}</span>'
        cards.append(
            f'<a class="card" href="/screens/{entry["id"]}">'
            f'<img src="/image/{entry["id"]}" alt="Screenshot {entry["id"]}" loading="lazy">'
            f'<span class="meta"><strong>#{entry["id"]} {_escape(title)}</strong>'
            f'<span class="muted">{_escape(subtitle)}</span>{notes_line}'
            f'</span></a>')
    facet_tags = {tag for entry in all_entries for tag in entry.get("tags", [])}
    body = f"""
<div class="actions" style="justify-content: space-between; margin-bottom: 1rem;">
  <p class="muted" style="margin: 0;">Showing {len(entries)} of {len(all_entries)} screenshot(s).</p>
  <a class="muted" href="/import">Import a local folder</a>
</div>
<form class="filters" method="get" action="/">
  <label>Search metadata and notes
    <input type="search" name="q" value="{_escape(query)}" placeholder="checkout, login, notes...">
  </label>
  <label>App
    <input name="app" list="apps" value="{_value(params, 'app')}">
  </label>
  <label>Platform
    <input name="platform" list="platforms" value="{_value(params, 'platform')}">
  </label>
  <label>Flow
    <input name="flow" list="flows" value="{_value(params, 'flow')}">
  </label>
  <label>Tag (all required)
    <input name="tag" list="tags" value="{_escape(tags[0] if tags else '')}">
  </label>
  <label>Min width
    <input name="min_width" inputmode="numeric" value="{_value(params, 'min_width')}">
  </label>
  <label>Max width
    <input name="max_width" inputmode="numeric" value="{_value(params, 'max_width')}">
  </label>
  <label>Min height
    <input name="min_height" inputmode="numeric" value="{_value(params, 'min_height')}">
  </label>
  <label>Max height
    <input name="max_height" inputmode="numeric" value="{_value(params, 'max_height')}">
  </label>
  <label class="muted"><span><input type="checkbox" name="fts" value="1"{' checked' if fts else ''}> FTS5 expression</span></label>
  <div class="actions"><button type="submit">Search</button><a class="muted" href="/">Reset</a></div>
</form>
{_datalist('apps', _facets(all_entries, 'app'))}
{_datalist('platforms', _facets(all_entries, 'platform'))}
{_datalist('flows', _facets(all_entries, 'flow'))}
{_datalist('tags', sorted(facet_tags, key=lambda value: (value.casefold(), value)))}
"""
    if not all_entries:
        body += '<div class="panel">This library has no screenshots yet. <a href="/import">Import a folder of PNGs</a>.</div>'
    elif not entries:
        body += '<div class="panel">No screenshots match these filters.</div>'
    else:
        body += f'<div class="grid">{"".join(cards)}</div>'
    return _page("Gallery", body)


def _safe_link(url):
    try:
        scheme = urlsplit(url).scheme.lower()
    except ValueError:
        return None
    return url if scheme in ("http", "https", "file") else None


def _capture_panel(entry):
    provenance = entry.get("provenance") or []
    record = next((item for item in reversed(provenance)
                   if CAPTURE_NOTE.fullmatch(item.get("notes") or "")), None)
    if record is None:
        record = provenance[-1] if provenance else None
    if record is None:
        return ""
    match = CAPTURE_NOTE.fullmatch(record.get("notes") or "")
    title = mode = dimensions = None
    if match:
        label = match.group("label")
        if len(label) >= 2 and label.startswith('"') and label.endswith('"'):
            title = label[1:-1]
        elif label != "untitled page":
            title = label
        mode = match.group("mode")
        dimensions = f"{match.group('width')} × {match.group('height')} px"
    url = record.get("source_url") or next(
        (item.get("source_url") for item in provenance if item.get("source_url")), "")
    link = _safe_link(url) if url else None
    url_html = (f'<a href="{_escape(link)}" rel="noreferrer noopener" referrerpolicy="no-referrer">'
                f'{_escape(url)}</a>') if link else _escape(url)
    rows = []
    if title:
        rows.append(f"<tr><th>Page title</th><td>{_escape(title)}</td></tr>")
    if url:
        rows.append(f"<tr><th>Source URL</th><td>{url_html}</td></tr>")
    if record.get("captured_at"):
        rows.append(f"<tr><th>Captured</th><td>{_escape(record['captured_at'])}</td></tr>")
    if dimensions:
        rows.append(f"<tr><th>Capture</th><td>{_escape(mode.capitalize())} · {_escape(dimensions)}</td></tr>")
    if not rows:
        return ""
    return (f'<div class="panel"><h2 style="margin-top: 0;">Browser capture</h2>'
            f'<table>{"".join(rows)}</table>'
            '<p class="muted">Page title and dimensions come from the browser-capture provenance note.</p></div>')


def render_detail(entry, saved=False):
    provenance = entry.get("provenance") or []
    source_url = next((record.get("source_url") for record in provenance if record.get("source_url")), "")
    provenance_rows = "".join(
        f"<tr><th>{_escape(name)}</th><td>{_escape(record.get(name))}</td></tr>"
        for record in provenance for name in ("source_url", "captured_at", "notes") if record.get(name))
    tags = ", ".join(entry.get("tags", []))
    editable = "tags" in entry
    capture_panel = _capture_panel(entry)
    body = f"""
<p><a href="/">← Back to gallery</a></p>
{'<div class="notice">Changes saved.</div>' if saved else ''}
<div class="detail">
  <div><img src="/image/{entry['id']}" alt="Screenshot {entry['id']}"></div>
  <div>
    <h1 style="margin-top: 0;">Screenshot #{entry['id']}</h1>
    <table>
      <tr><th>App</th><td>{_escape(entry.get('app'))}</td></tr>
      <tr><th>Flow</th><td>{_escape(entry.get('flow'))}</td></tr>
      <tr><th>Platform</th><td>{_escape(entry.get('platform'))}</td></tr>
      <tr><th>Screen</th><td>{_escape(entry.get('screen'))}</td></tr>
      <tr><th>Notes</th><td>{_escape(entry.get('notes'))}</td></tr>
      <tr><th>Tags</th><td>{_escape(tags)}</td></tr>
      <tr><th>Dimensions</th><td>{_escape(entry.get('width'))} × {_escape(entry.get('height'))}</td></tr>
      <tr><th>File type</th><td>{_escape(entry.get('file_type'))}</td></tr>
      {provenance_rows}
    </table>
  </div>
</div>
{capture_panel}
"""
    if editable:
        body += f"""
<div class="panel" style="margin-top: 1.5rem;">
  <h2 style="margin-top: 0;">Edit metadata</h2>
  <form method="post" action="/screens/{entry['id']}" style="display: grid; gap: .75rem;">
    <div style="display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: .75rem;">
      <label>App <input name="app" value="{_escape(entry.get('app'))}"></label>
      <label>Flow <input name="flow" value="{_escape(entry.get('flow'))}"></label>
      <label>Platform <input name="platform" value="{_escape(entry.get('platform'))}"></label>
      <label>Screen <input name="screen" value="{_escape(entry.get('screen'))}"></label>
      <label>Source URL <input name="source_url" value="{_escape(source_url)}"></label>
      <label>Tags (comma separated) <input name="tags" value="{_escape(tags)}"></label>
    </div>
    <label>Notes <textarea name="notes">{_escape(entry.get('notes'))}</textarea></label>
    <div class="actions"><button type="submit">Save changes</button>
      <span class="muted">Empty fields clear that value.</span></div>
  </form>
</div>
"""
    else:
        body += '<p class="muted">This version 1 catalog can be browsed but not edited; run migrate first.</p>'
    return _page(f"Screenshot {entry['id']}", body)


def _import_form(folder=""):
    return f"""<form class="filters" method="post" action="/import">
  <label>Folder on this machine
    <input name="folder" value="{_escape(folder)}" placeholder="C:/path/to/screenshots" required>
  </label>
  <div class="actions"><button type="submit">Import PNGs</button></div>
</form>"""


def render_import():
    body = f"""
<p><a href="/">← Back to gallery</a></p>
<h1>Import a local folder</h1>
<p class="muted">Only PNG files directly inside the folder are examined; nested folders and links are skipped.
Files are copied into this library and the originals are left in place. Results stream to this page as each
file finishes.</p>
{_import_form()}
"""
    return _page("Import", body)


def render_import_stream_start(folder):
    body = f"""
<p><a href="/">← Back to gallery</a></p>
<h1>Importing from {_escape(folder)}</h1>
<p class="muted">Only PNG files directly inside the folder are examined; nested folders and links are skipped.
This page updates as each file finishes.</p>
<div class="panel">
  <p class="muted" id="import-progress">Import in progress…</p>
  <div class="import-results">
"""
    return _page_start("Importing") + body


def render_import_row(status, name, detail):
    return (f'<div class="import-row"><strong>{_escape(status)}</strong>'
            f'<span>{_escape(name)}</span>'
            f'<span class="muted">{_escape(detail)}</span></div>\n')


def render_import_stream_end(counts, error=None):
    counts_text = ", ".join(f"{status}={counts[status]}" for status in IMPORT_STATUSES)
    body = "</div></div>"
    if error:
        body += f'<div class="error">Import stopped: {_escape(error)}</div>'
    note = ("Some files failed; the originals were not changed." if counts["failed"]
            else "Originals were left in place.")
    body += f'<div class="panel"><p>Summary: {_escape(counts_text)}. {_escape(note)}</p></div>'
    return body + PAGE_TAIL


def render_error(message, status="Error"):
    return _page(status, f'<h1>{_escape(status)}</h1><div class="error">{_escape(message)}</div>'
                         '<p><a href="/">Back to gallery</a></p>')


class GalleryHandler(BaseHTTPRequestHandler):
    server_version = "ScreenAtlas"
    sys_version = ""
    timeout = 30

    def do_GET(self):
        if not self._host_allowed():
            return self._error(403, "Forbidden: the Host header is not loopback.")
        parts = urlsplit(self.path)
        is_api = parts.path.startswith("/api/")
        try:
            if parts.path == "/":
                params = parse_qs(parts.query, keep_blank_values=True)
                entries, all_entries = search_entries(self.server.root, params)
                return self._html(200, render_index(self.server.root, params, entries, all_entries))
            if parts.path == "/import":
                return self._html(200, render_import())
            if parts.path == "/api/screens":
                params = parse_qs(parts.query, keep_blank_values=True)
                entries, all_entries = search_entries(self.server.root, params)
                return self._json(200, {
                    "root": str(self.server.root),
                    "total": len(all_entries),
                    "screens": entries,
                    "facets": {
                        "apps": _facets(all_entries, "app"),
                        "flows": _facets(all_entries, "flow"),
                        "platforms": _facets(all_entries, "platform"),
                        "tags": sorted(
                            {tag for entry in all_entries for tag in entry.get("tags", ()) if isinstance(tag, str)},
                            key=lambda value: (value.casefold(), value),
                        ),
                    },
                })
            if parts.path == "/api/duplicates":
                groups = find_duplicate_groups(self.server.root)
                return self._json(200, {"groups": groups,
                                        "duplicates": sum(len(group["remove"])
                                                          for group in groups)})
            match = API_SCREEN_PATH.fullmatch(parts.path)
            if match:
                return self._api_detail(int(match.group(1)))
            match = SCREEN_PATH.fullmatch(parts.path)
            if match:
                return self._detail(int(match.group(1)), parse_qs(parts.query))
            match = IMAGE_PATH.fullmatch(parts.path)
            if match:
                return self._image(int(match.group(1)))
            if parts.path == "/healthz":
                return self._send(200, b"ok\n", "text/plain; charset=utf-8")
            return self._json_error(404, "Not found.") if is_api else self._error(404, "Not found.")
        except ValueError as exc:
            return self._json_error(400, str(exc)) if is_api else self._error(400, str(exc))
        except OSError as exc:
            msg = f"Cannot read the library: {exc}"
            return self._json_error(500, msg) if is_api else self._error(500, msg)

    def do_POST(self):
        if not self._host_allowed():
            return self._error(403, "Forbidden: the Host header is not loopback.")
        parts = urlsplit(self.path)
        is_api = parts.path.startswith("/api/")
        if self._cross_site():
            message = "Forbidden: cross-site form submissions are rejected."
            return self._json_error(403, message) if is_api else self._error(403, message)
        try:
            if parts.path == "/api/import":
                payload = self._read_json()
                folder = str(payload.get("folder", "")).strip()
                if not folder:
                    raise ValueError("enter a folder path to import")
                return self._api_import(folder)
            if parts.path == "/api/duplicates":
                self._read_json()
                return self._json(200, remove_duplicates(self.server.root, apply=True))
            match = API_SCREEN_PATH.fullmatch(parts.path)
            if match:
                payload = self._read_json()
                screenshot_id = int(match.group(1))
                self._edit_json(screenshot_id, payload)
                return self._api_detail(screenshot_id)
            fields = self._read_form()
            if parts.path == "/import":
                folder = fields.get("folder", [""])[0].strip()
                if not folder:
                    raise ValueError("enter a folder path to import")
                return self._stream_import(folder)
            match = SCREEN_PATH.fullmatch(parts.path)
            if match:
                self._edit(int(match.group(1)), fields)
                self.send_response(303)
                self.send_header("Location", f"/screens/{match.group(1)}?saved=1")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            return self._json_error(404, "Not found.") if is_api else self._error(404, "Not found.")
        except ValueError as exc:
            return self._json_error(400, str(exc)) if is_api else self._error(400, str(exc))
        except OSError as exc:
            msg = f"Cannot update the library: {exc}"
            return self._json_error(500, msg) if is_api else self._error(500, msg)

    def do_DELETE(self):
        if not self._host_allowed():
            return self._error(403, "Forbidden: the Host header is not loopback.")
        parts = urlsplit(self.path)
        is_api = parts.path.startswith("/api/")
        if self._cross_site():
            message = "Forbidden: cross-site form submissions are rejected."
            return self._json_error(403, message) if is_api else self._error(403, message)
        try:
            match = API_SCREEN_PATH.fullmatch(parts.path)
            if not match:
                return self._json_error(404, "Not found.") if is_api else self._error(404, "Not found.")
            return self._json(200, delete_screenshot(self.server.root, int(match.group(1))))
        except ValueError as exc:
            status = 404 if "unknown screenshot ID" in str(exc) else 400
            return self._json_error(status, str(exc)) if is_api else self._error(status, str(exc))
        except OSError as exc:
            message = f"Cannot update the library: {exc}"
            return self._json_error(500, message) if is_api else self._error(500, message)

    def _host_allowed(self):
        return host_allowed(self.headers.get("Host", ""), self.server.server_port)

    def _cross_site(self):
        # Browsers label cross-site form posts; same-origin pages and local tools omit the header.
        site = self.headers.get("Sec-Fetch-Site", "").strip().lower()
        return bool(site) and site not in ("same-origin", "none")

    def _stream_import(self, folder):
        source = Path(folder).expanduser()
        results = import_png_folder(self.server.root, source)
        try:
            first = next(results, None)
        except FileNotFoundError:
            raise ValueError(f"source folder does not exist: {source}") from None
        # Headers are sent only after the folder and catalog are known to be usable.
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self._security_headers()
        self.end_headers()
        self.close_connection = True
        counts = dict.fromkeys(IMPORT_STATUSES, 0)
        error = None
        try:
            self.wfile.write(render_import_stream_start(folder).encode("utf-8"))
            self.wfile.flush()
            pending = [first] if first is not None else []
            for status, name, detail in pending:
                counts[status] += 1
                self.wfile.write(render_import_row(status, name, detail).encode("utf-8"))
                self.wfile.flush()
            for status, name, detail in results:
                counts[status] += 1
                self.wfile.write(render_import_row(status, name, detail).encode("utf-8"))
                self.wfile.flush()
        except (OSError, ValueError, sqlite3.Error) as exc:
            error = str(exc)
        try:
            self.wfile.write(render_import_stream_end(counts, error).encode("utf-8"))
            self.wfile.flush()
        except OSError:
            pass

    def _read_form(self):
        content_type = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        if content_type != "application/x-www-form-urlencoded":
            raise ValueError("unsupported form content type")
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            raise ValueError("missing form body")
        try:
            length = int(raw_length)
        except ValueError:
            raise ValueError("invalid form body length") from None
        if length < 0 or length > MAX_FORM_BYTES:
            raise ValueError("form body is too large")
        try:
            body = self.rfile.read(length).decode("utf-8")
        except UnicodeDecodeError:
            raise ValueError("form body is not valid UTF-8") from None
        return parse_qs(body, keep_blank_values=True, max_num_fields=20)

    def _edit(self, screenshot_id, fields):
        allowed = ("app", "flow", "platform", "screen", "notes", "source_url")
        changes = {field: (fields[field][0].strip() or None) for field in allowed if field in fields}
        tags = [tag.strip() for tag in fields.get("tags", [""])[0].split(",") if tag.strip()]
        edit_metadata(self.server.root, screenshot_id, changes, tags)

    def _detail(self, screenshot_id, query):
        try:
            entry = read_screenshots(self.server.root, screenshot_id=screenshot_id)[0]
        except ValueError as exc:
            if "unknown screenshot ID" in str(exc):
                return self._error(404, f"Unknown screenshot ID: {screenshot_id}")
            raise
        saved = query.get("saved", [""])[0] == "1"
        return self._html(200, render_detail(entry, saved))

    def _image(self, screenshot_id):
        try:
            entry = read_screenshots(self.server.root, screenshot_id=screenshot_id)[0]
        except ValueError:
            return self._error(404, "Unknown screenshot ID.")
        try:
            data = _managed_image(self.server.root, entry)
        except (OSError, ValueError):
            return self._error(404, "This screenshot has no readable managed image.")
        return self._send(200, data, "image/png")

    def _read_json(self):
        content_type = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        if content_type != "application/json":
            raise ValueError("unsupported JSON content type")
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            raise ValueError("missing JSON body")
        try:
            length = int(raw_length)
        except ValueError:
            raise ValueError("invalid JSON body length") from None
        if length < 0 or length > MAX_FORM_BYTES:
            raise ValueError("JSON body is too large")
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise ValueError(f"invalid JSON body: {exc}") from None
        if not isinstance(data, dict):
            raise ValueError("JSON body must be an object")
        return data

    def _edit_json(self, screenshot_id, payload):
        allowed = ("app", "flow", "platform", "screen", "notes", "source_url")
        changes = {}
        for field in allowed:
            if field in payload:
                val = payload[field]
                changes[field] = (str(val).strip() or None) if val is not None else None
        raw_tags = payload.get("tags", [])
        if isinstance(raw_tags, str):
            tags = [tag.strip() for tag in raw_tags.split(",") if tag.strip()]
        elif isinstance(raw_tags, list):
            tags = [str(tag).strip() for tag in raw_tags if str(tag).strip()]
        else:
            raise ValueError("tags must be a list or comma-separated string")
        edit_metadata(self.server.root, screenshot_id, changes, tags)

    def _api_detail(self, screenshot_id):
        try:
            entry = read_screenshots(self.server.root, screenshot_id=screenshot_id)[0]
        except ValueError as exc:
            if "unknown screenshot ID" in str(exc):
                return self._json_error(404, f"Unknown screenshot ID: {screenshot_id}")
            raise
        return self._json(200, {"screen": entry})

    def _api_import(self, folder):
        source = Path(folder).expanduser()
        try:
            rows = list(import_png_folder(self.server.root, source))
        except FileNotFoundError:
            raise ValueError(f"source folder does not exist: {source}") from None
        counts = dict.fromkeys(IMPORT_STATUSES, 0)
        results = []
        for status, name, detail in rows:
            counts[status] += 1
            results.append({"status": status, "name": name, "detail": detail})
        return self._json(200, {"folder": str(source), "counts": counts, "results": results})

    def _html(self, status, text):
        return self._send(status, text.encode("utf-8"), "text/html; charset=utf-8")

    def _json(self, status, payload):
        return self._send(status, json.dumps(payload).encode("utf-8"), "application/json; charset=utf-8")

    def _json_error(self, status, message):
        return self._json(status, {"error": message})

    def _error(self, status, message):
        label = "Forbidden" if status == 403 else "Not found" if status == 404 else "Request failed"
        return self._html(status, render_error(message, label))

    def _send(self, status, body, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self._security_headers()
        self.end_headers()
        self.wfile.write(body)

    def _security_headers(self):
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; "
                         "form-action 'self'; base-uri 'none'; frame-ancestors 'none'")


def http_server(root, port=DEFAULT_PORT):
    """Bind a gallery server to loopback only; port 0 selects a free port."""
    if not isinstance(port, int) or isinstance(port, bool) or not 0 <= port <= 65535:
        raise ValueError("port must be between 0 and 65535")
    root = Path(os.path.abspath(root))
    require_catalog(root)
    server = LoopbackHTTPServer((LOOPBACK, port), GalleryHandler)
    server.daemon_threads = True
    server.root = root
    return server
