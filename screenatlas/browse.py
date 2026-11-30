from contextlib import closing
import sqlite3

from .library import require_catalog_with_identity, _validate_database


def read_screenshots(root, screenshot_id=None, query=None):
    catalog, identity = require_catalog_with_identity(root)
    uri = catalog.absolute().as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        current = catalog.lstat()
        if (current.st_dev, current.st_ino) != identity:
            raise ValueError(f"catalog changed before reading: {catalog}")
        return read_screenshots_from_db(db, catalog, screenshot_id, query)


def read_screenshots_from_db(db, catalog, screenshot_id=None, query=None):
    version = _validate_database(db, catalog)
    sql = "SELECT id, relative_path, sha256 FROM screenshots"
    params = ()
    if screenshot_id is not None:
        sql += " WHERE id = ?"
        params = (screenshot_id,)
    sql += " ORDER BY id"
    results = []
    for identifier, path, digest in db.execute(sql, params):
        entry = {"id": identifier, "relative_path": path, "sha256": digest}
        if version == 2:
            metadata = db.execute("""SELECT a.name, f.name, m.platform, m.screen, m.notes,
                                           m.width, m.height, m.file_type
                FROM screenshot_metadata m LEFT JOIN apps a ON a.id = m.app_id
                LEFT JOIN flows f ON f.id = m.flow_id WHERE m.screenshot_id = ?""", (identifier,)).fetchone()
            fields = ("app", "flow", "platform", "screen", "notes", "width", "height", "file_type")
            entry.update(zip(fields, metadata or (None,) * len(fields)))
            entry["tags"] = [row[0] for row in db.execute("""SELECT t.name FROM screenshot_tags st
                JOIN tags t ON t.id = st.tag_id WHERE st.screenshot_id = ? ORDER BY t.name COLLATE BINARY""",
                (identifier,))]
            entry["provenance"] = [dict(zip(("source_url", "captured_at", "notes"), row)) for row in db.execute(
                "SELECT source_url, captured_at, notes FROM provenance WHERE screenshot_id = ? ORDER BY id",
                (identifier,))]
        if query is None or _matches(entry, query):
            results.append(entry)
    if screenshot_id is not None and not results:
        raise ValueError(f"unknown screenshot ID: {screenshot_id}")
    return results


def _matches(entry, query):
    needle = query.casefold()
    return any(needle in value.casefold() for _, value in _search_fields(entry) if isinstance(value, str))


def _search_fields(entry):
    for name in ("relative_path", "app", "flow", "platform", "screen", "notes"):
        yield name, entry.get(name)
    for tag in entry.get("tags", []):
        yield "tags", tag
    for provenance in entry.get("provenance", []):
        for name, value in provenance.items():
            yield "provenance." + name, value


def explain_search(entries, query, fts, filters):
    explanations = []
    for entry in entries:
        if query is None:
            query_match = None
        elif fts:
            query_match = {"mode": "fts", "expression": query,
                           "detail": "SQLite FTS5 matched the combined searchable text; individual fields are not attributed."}
        else:
            needle = query.casefold()
            fields = list(dict.fromkeys(name for name, value in _search_fields(entry)
                                        if isinstance(value, str) and needle in value.casefold()))
            query_match = {"mode": "literal", "text": query, "fields": fields}
        explanations.append({**entry, "match_explanation": {
            "query": query_match,
            "filters": {name: value for name, value in filters.items() if value is not None},
        }})
    return explanations


def filter_screenshots(entries, filters):
    for axis in ("width", "height"):
        minimum = filters.get("min_" + axis)
        maximum = filters.get("max_" + axis)
        if minimum is not None and maximum is not None and minimum > maximum:
            raise ValueError(f"minimum {axis} cannot exceed maximum {axis}")
    for field in ("app", "platform", "flow"):
        value = filters.get(field)
        if value is not None and not value.strip():
            raise ValueError(f"{field} filter must not be empty")
    tags = filters.get("tags") or []
    if any(not tag.strip() for tag in tags):
        raise ValueError("tag filter must not be empty")
    def matches(entry):
        for field in ("app", "platform", "flow"):
            expected = filters.get(field)
            value = entry.get(field)
            if expected is not None and (not isinstance(value, str) or value.casefold() != expected.casefold()):
                return False
        present = {tag.casefold() for tag in entry.get("tags", [])}
        if any(tag.casefold() not in present for tag in tags):
            return False
        for axis in ("width", "height"):
            value = entry.get(axis)
            for prefix in ("min_", "max_"):
                bound = filters.get(prefix + axis)
                if bound is not None and (not isinstance(value, int) or
                    (prefix == "min_" and value < bound) or (prefix == "max_" and value > bound)):
                    return False
        return True
    return [entry for entry in entries if matches(entry)]


def full_text_search(root, query):
    if not query.strip() or "\x00" in query:
        raise ValueError("invalid full-text query: enter a non-empty FTS5 expression")
    entries = read_screenshots(root)
    # Rebuild a private in-memory index for each query, so existing catalogs need
    # no migration and committed edits are reflected without index maintenance.
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("PRAGMA temp_store = MEMORY")
        try:
            db.execute("CREATE VIRTUAL TABLE documents USING fts5(content)")
        except sqlite3.OperationalError as exc:
            raise ValueError(f"full-text search requires SQLite FTS5: {exc}") from exc
        for entry in entries:
            fields = [entry.get(name) for name in ("relative_path", "app", "flow", "platform", "screen", "notes")]
            fields.extend(entry.get("tags", []))
            for provenance in entry.get("provenance", []):
                fields.extend(provenance.values())
            content = "\n".join(value for value in fields if isinstance(value, str))
            db.execute("INSERT INTO documents (rowid, content) VALUES (?, ?)", (entry["id"], content))
        try:
            ids = {row[0] for row in db.execute("SELECT rowid FROM documents WHERE documents MATCH ?", (query,))}
        except sqlite3.OperationalError as exc:
            raise ValueError(f"invalid full-text query: {exc}") from exc
    return [entry for entry in entries if entry["id"] in ids]
