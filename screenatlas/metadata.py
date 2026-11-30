from contextlib import closing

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
