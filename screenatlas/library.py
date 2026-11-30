from contextlib import closing
import os
from pathlib import Path
import sqlite3
import stat
from tempfile import TemporaryDirectory


APPLICATION_ID = 0x5341544C  # SATL
SCHEMA_VERSION = 2
SCREENSHOTS_DDL = """CREATE TABLE screenshots (
            id INTEGER PRIMARY KEY,
            relative_path TEXT NOT NULL,
            sha256 TEXT NOT NULL UNIQUE
        )"""
V2_TABLES = {
    "apps": "CREATE TABLE apps (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE)",
    "flows": "CREATE TABLE flows (id INTEGER PRIMARY KEY, name TEXT NOT NULL, app_id INTEGER REFERENCES apps(id))",
    "tags": "CREATE TABLE tags (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE)",
    "screenshot_metadata": """CREATE TABLE screenshot_metadata (
        screenshot_id INTEGER PRIMARY KEY REFERENCES screenshots(id),
        app_id INTEGER REFERENCES apps(id), flow_id INTEGER REFERENCES flows(id),
        platform TEXT, screen TEXT, notes TEXT, width INTEGER, height INTEGER, file_type TEXT
    )""",
    "screenshot_tags": """CREATE TABLE screenshot_tags (
        screenshot_id INTEGER NOT NULL REFERENCES screenshots(id),
        tag_id INTEGER NOT NULL REFERENCES tags(id), PRIMARY KEY (screenshot_id, tag_id)
    )""",
    "provenance": """CREATE TABLE provenance (
        id INTEGER PRIMARY KEY, screenshot_id INTEGER NOT NULL REFERENCES screenshots(id),
        source_url TEXT, captured_at TEXT, notes TEXT
    )""",
}


def _validate_catalog(catalog, mode):
    if stat.S_ISLNK(mode):
        raise ValueError(f"catalog must not be a symlink: {catalog}")
    if not stat.S_ISREG(mode):
        raise ValueError(f"catalog must be a regular file: {catalog}")
    # Inspect without creating SQLite WAL/SHM sidecars or a missing catalog.
    uri = catalog.absolute().as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        _validate_database(db, catalog)


def _validate_database(db, catalog):
    if db.execute("PRAGMA application_id").fetchone() != (APPLICATION_ID,):
        raise ValueError(f"not a ScreenAtlas catalog: {catalog}")
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if version not in (1, 2):
        raise ValueError(f"unsupported catalog schema: {catalog}")
    _validate_screenshots_schema(db, catalog)
    if version == 2:
        for name, ddl in V2_TABLES.items():
            row = db.execute("SELECT type, sql FROM sqlite_master WHERE name = ?", (name,)).fetchone()
            if row is None or row[0] != "table" or row[1] is None or row[1].split() != ddl.split():
                raise ValueError(f"incompatible {name} schema in ScreenAtlas catalog: {catalog}")
            if db.execute("SELECT 1 FROM sqlite_master WHERE type = 'trigger' AND tbl_name = ?", (name,)).fetchone():
                raise ValueError(f"incompatible {name} schema in ScreenAtlas catalog: {catalog}")
            for _, _, unique, origin, _ in db.execute(f"PRAGMA index_list('{name}')"):
                if unique and origin == "c":
                    raise ValueError(f"incompatible {name} schema in ScreenAtlas catalog: {catalog}")
    return version


def _validate_screenshots_schema(db, catalog):
    # Inspect metadata only: validation must not modify an existing catalog.
    table = db.execute(
        "SELECT type, sql FROM sqlite_master WHERE name = 'screenshots'"
    ).fetchone()
    canonical_table = (table is not None and table[0] == "table" and table[1] is not None
                       and table[1].split() == SCREENSHOTS_DDL.split())
    triggers = db.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'trigger' AND tbl_name = 'screenshots' LIMIT 1"
    ).fetchone()
    columns = db.execute("PRAGMA table_xinfo('screenshots')").fetchall()
    expected = [
        (0, "id", "INTEGER", 0, None, 1, 0),
        (1, "relative_path", "TEXT", 1, None, 0, 0),
        (2, "sha256", "TEXT", 1, None, 0, 0),
    ]
    # Type names are case-insensitive in SQLite.
    normalized = [row[:2] + (row[2].upper(),) + row[3:] for row in columns]
    unique_hash = False
    separate_primary_key = False
    additional_unique_index = False
    for _, name, unique, origin, partial in db.execute("PRAGMA index_list('screenshots')"):
        if origin == "pk":
            separate_primary_key = True
        if unique and origin != "u":
            additional_unique_index = True
        if unique and not partial:
            keys = [row for row in db.execute(
                "SELECT * FROM pragma_index_xinfo(?)", (name,)
            ) if row[5]]
            if len(keys) == 1 and keys[0][2] == "sha256" and keys[0][4] == "BINARY":
                unique_hash = True
    if (not canonical_table or triggers is not None or normalized != expected
            or not unique_hash or separate_primary_key or additional_unique_index):
        raise ValueError(f"incompatible screenshots schema in ScreenAtlas catalog: {catalog}")


def _create_catalog(staged):
    with closing(sqlite3.connect(staged)) as db:
        with db:
            db.execute("BEGIN")
            db.execute(SCREENSHOTS_DDL)
            _create_v2_tables(db)
            db.execute(f"PRAGMA application_id = {APPLICATION_ID}")
            db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")


def _create_v2_tables(db):
    for ddl in V2_TABLES.values():
        db.execute(ddl)


def migrate_catalog(root):
    catalog, identity = require_catalog_with_identity(root)
    # Reject conflicting v1 objects before opening the database for writing.
    uri = catalog.absolute().as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        version = _validate_database(db, catalog)
        if version == 2:
            return False
        for name in V2_TABLES:
            if db.execute("SELECT 1 FROM sqlite_master WHERE name = ? COLLATE NOCASE", (name,)).fetchone():
                raise ValueError(f"cannot migrate catalog: schema object {name} already exists")
    with closing(sqlite3.connect(catalog.absolute().as_uri() + "?mode=rw", uri=True)) as db:
        current = catalog.lstat()
        if (current.st_dev, current.st_ino) != identity:
            raise ValueError(f"catalog changed before migration: {catalog}")
        with db:
            db.execute("BEGIN IMMEDIATE")
            version = _validate_database(db, catalog)
            if version == 2:
                return False
            _create_v2_tables(db)
            db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    return True


def _publish_catalog(staged, catalog):
    if os.name == "nt":
        # Windows rename fails if the destination is already occupied.
        staged.rename(catalog)
    else:
        # POSIX rename can overwrite; hard-link creation cannot.
        catalog.hardlink_to(staged)


def require_catalog(root):
    return require_catalog_with_identity(root)[0]


def require_catalog_with_identity(root):
    if not root.is_dir():
        raise ValueError(f"library root must be an existing directory: {root}")
    catalog = root / "catalog.sqlite3"
    try:
        catalog_stat = catalog.lstat()
    except FileNotFoundError:
        raise ValueError(f"not a ScreenAtlas catalog: {catalog}") from None
    _validate_catalog(catalog, catalog_stat.st_mode)
    current = catalog.lstat()
    if (current.st_dev, current.st_ino) != (catalog_stat.st_dev, catalog_stat.st_ino):
        raise ValueError(f"catalog changed during validation: {catalog}")
    return catalog, (catalog_stat.st_dev, catalog_stat.st_ino)


def init_catalog(root):
    if not root.is_dir():
        raise ValueError(f"library root must be an existing directory: {root}")
    catalog = root / "catalog.sqlite3"
    try:
        mode = catalog.lstat().st_mode
    except FileNotFoundError:
        pass
    else:
        _validate_catalog(catalog, mode)
        return

    # Stage on the same volume and clean up only this invocation's directory.
    with TemporaryDirectory(dir=root, prefix=".screenatlas-init-") as directory:
        staged = Path(directory) / catalog.name
        _create_catalog(staged)
        try:
            _publish_catalog(staged, catalog)
        except FileExistsError:
            _validate_catalog(catalog, catalog.lstat().st_mode)
