from contextlib import closing
from pathlib import Path

from .importer import _open_writable_catalog
from .library import _validate_database


def _open_v2(root):
    db = _open_writable_catalog(root)
    try:
        db.execute("PRAGMA foreign_keys = ON")
        if _validate_database(db, root / "catalog.sqlite3") != 2:
            raise ValueError("metadata editing and removal require a version 2 catalog; run migrate first")
        return db
    except BaseException:
        db.close()
        raise


def _require_screenshot(db, screenshot_id):
    if db.execute("SELECT 1 FROM screenshots WHERE id = ?", (screenshot_id,)).fetchone() is None:
        raise ValueError(f"unknown screenshot ID: {screenshot_id}")


def edit_metadata(root, screenshot_id, changes, tags=None):
    allowed = {"app", "flow", "platform", "screen", "notes", "source_url"}
    if not set(changes) <= allowed or (not changes and tags is None):
        raise ValueError("specify at least one metadata or tag change")
    if any(value is not None and not value.strip() for value in changes.values()):
        raise ValueError("empty metadata values are not allowed; use the corresponding clear option")
    if tags is not None and any(not tag.strip() for tag in tags):
        raise ValueError("tags must not be empty")
    with closing(_open_v2(root)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        _require_screenshot(db, screenshot_id)
        if set(changes) & {"app", "flow", "platform", "screen", "notes"}:
            db.execute("INSERT OR IGNORE INTO screenshot_metadata (screenshot_id) VALUES (?)", (screenshot_id,))
            row = db.execute("""SELECT m.app_id, f.name FROM screenshot_metadata m
                                LEFT JOIN flows f ON f.id = m.flow_id WHERE m.screenshot_id = ?""",
                             (screenshot_id,)).fetchone()
            app_id, flow_name = row
            if "app" in changes:
                app = changes["app"]
                if app is None:
                    app_id = None
                else:
                    db.execute("INSERT OR IGNORE INTO apps (name) VALUES (?)", (app,))
                    app_id = db.execute("SELECT id FROM apps WHERE name = ?", (app,)).fetchone()[0]
                db.execute("UPDATE screenshot_metadata SET app_id = ? WHERE screenshot_id = ?", (app_id, screenshot_id))
            if "flow" in changes or "app" in changes:
                flow_name = changes.get("flow", flow_name)
                flow_id = None
                if flow_name is not None:
                    found = db.execute("SELECT id FROM flows WHERE name = ? AND app_id IS ? ORDER BY id LIMIT 1",
                                       (flow_name, app_id)).fetchone()
                    if found:
                        flow_id = found[0]
                    else:
                        flow_id = db.execute("INSERT INTO flows (name, app_id) VALUES (?, ?)",
                                             (flow_name, app_id)).lastrowid
                db.execute("UPDATE screenshot_metadata SET flow_id = ? WHERE screenshot_id = ?", (flow_id, screenshot_id))
            for field in ("platform", "screen", "notes"):
                if field in changes:
                    db.execute(f"UPDATE screenshot_metadata SET {field} = ? WHERE screenshot_id = ?",
                               (changes[field], screenshot_id))
        if "source_url" in changes:
            record = db.execute("SELECT id FROM provenance WHERE screenshot_id = ? ORDER BY id LIMIT 1",
                                (screenshot_id,)).fetchone()
            if record:
                db.execute("UPDATE provenance SET source_url = ? WHERE id = ?", (changes["source_url"], record[0]))
            elif changes["source_url"] is not None:
                db.execute("INSERT INTO provenance (screenshot_id, source_url) VALUES (?, ?)",
                           (screenshot_id, changes["source_url"]))
        if tags is not None:
            db.execute("DELETE FROM screenshot_tags WHERE screenshot_id = ?", (screenshot_id,))
            for tag in dict.fromkeys(tags):
                db.execute("INSERT OR IGNORE INTO tags (name) VALUES (?)", (tag,))
                tag_id = db.execute("SELECT id FROM tags WHERE name = ?", (tag,)).fetchone()[0]
                db.execute("INSERT INTO screenshot_tags (screenshot_id, tag_id) VALUES (?, ?)",
                           (screenshot_id, tag_id))


def remove_screenshot(root, screenshot_id):
    with closing(_open_v2(root)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        _require_screenshot(db, screenshot_id)
        for table in ("screenshot_tags", "screenshot_metadata", "provenance"):
            db.execute(f"DELETE FROM {table} WHERE screenshot_id = ?", (screenshot_id,))
        db.execute("DELETE FROM screenshots WHERE id = ?", (screenshot_id,))


def _remove_managed_image(root, relative_path, sha256):
    """Delete one managed ``screens/<sha256>.png`` file without following links."""
    if not relative_path:
        return False
    candidate = Path(root) / relative_path
    if candidate.is_symlink():
        return False
    try:
        resolved = candidate.resolve()
    except OSError:
        return False
    if resolved.parent != (Path(root) / "screens").resolve():
        return False
    if resolved.name != f"{sha256}.png":
        return False
    try:
        resolved.unlink()
    except FileNotFoundError:
        return False
    return True


def delete_screenshot(root, screenshot_id):
    """Remove a screenshot, its catalog rows, and its managed PNG file."""
    row = None
    with closing(_open_v2(root)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        _require_screenshot(db, screenshot_id)
        row = db.execute("SELECT relative_path, sha256 FROM screenshots WHERE id = ?",
                         (screenshot_id,)).fetchone()
        for table in ("screenshot_tags", "screenshot_metadata", "provenance"):
            db.execute(f"DELETE FROM {table} WHERE screenshot_id = ?", (screenshot_id,))
        db.execute("DELETE FROM screenshots WHERE id = ?", (screenshot_id,))
    return {"id": screenshot_id, "relative_path": row[0],
            "file_removed": _remove_managed_image(root, row[0], row[1])}


# SQLite builds accept as few as 999 bound parameters; stay well below that.
_BATCH_SIZE = 400


def _batches(values):
    for start in range(0, len(values), _BATCH_SIZE):
        yield values[start:start + _BATCH_SIZE]


def find_duplicate_groups(root):
    """Group captures that repeat one source URL; the oldest ID is kept."""
    with closing(_open_v2(root)) as db:
        # Let SQLite select the repeated URLs instead of grouping every capture in
        # Python, so large libraries stay cheap to scan.
        duplicate_urls = [row[0] for row in db.execute(
            """SELECT TRIM(p.source_url) AS url
               FROM provenance p JOIN screenshots s ON s.id = p.screenshot_id
               WHERE p.source_url IS NOT NULL AND TRIM(p.source_url) <> ''
               GROUP BY url HAVING COUNT(DISTINCT s.id) > 1
               ORDER BY url""")]
        grouped = {}
        for batch in _batches(duplicate_urls):
            placeholders = ",".join("?" * len(batch))
            for source_url, screenshot_id in db.execute(
                    f"""SELECT TRIM(p.source_url), s.id
                        FROM provenance p JOIN screenshots s ON s.id = p.screenshot_id
                        WHERE p.source_url IS NOT NULL AND TRIM(p.source_url) IN ({placeholders})
                        ORDER BY s.id""", batch):
                grouped.setdefault(source_url, set()).add(screenshot_id)
    groups = []
    for source_url in duplicate_urls:
        ids = sorted(grouped.get(source_url, ()))
        if len(ids) > 1:
            groups.append({"source_url": source_url, "keep": ids[0], "remove": ids[1:]})
    return groups


def remove_duplicates(root, apply=False):
    """Delete captures that repeat a source URL, keeping the oldest of each."""
    groups = find_duplicate_groups(root)
    duplicates = [screenshot_id for group in groups for screenshot_id in group["remove"]]
    if not (apply and duplicates):
        return {"applied": False, "groups": groups, "duplicates": len(duplicates),
                "removed": []}
    files = []
    with closing(_open_v2(root)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        # One statement per table instead of four per screenshot. Each dependent
        # table is scanned once, so cleanup time grows with the library, not with
        # the square of the duplicate count.
        db.execute("CREATE TEMP TABLE _sa_dedupe_ids (id INTEGER PRIMARY KEY)")
        db.executemany("INSERT OR IGNORE INTO _sa_dedupe_ids (id) VALUES (?)",
                       [(screenshot_id,) for screenshot_id in duplicates])
        existing = {row[0] for row in db.execute(
            "SELECT s.id FROM screenshots s JOIN _sa_dedupe_ids d ON d.id = s.id")}
        files = db.execute("""SELECT s.relative_path, s.sha256 FROM screenshots s
                              JOIN _sa_dedupe_ids d ON d.id = s.id""").fetchall()
        for table in ("screenshot_tags", "screenshot_metadata", "provenance"):
            db.execute(f"DELETE FROM {table} WHERE screenshot_id IN "
                       "(SELECT id FROM _sa_dedupe_ids)")
        db.execute("DELETE FROM screenshots WHERE id IN (SELECT id FROM _sa_dedupe_ids)")
    for relative_path, sha256 in files:
        _remove_managed_image(root, relative_path, sha256)
    removed = [screenshot_id for screenshot_id in duplicates if screenshot_id in existing]
    return {"applied": True, "groups": groups, "duplicates": len(duplicates),
            "removed": removed}
