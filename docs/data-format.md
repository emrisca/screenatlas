# Data format and migration policy

This document describes the on-disk format that ScreenAtlas 0.1.0 reads and writes, and the compatibility rules that later versions follow. It is the reference for backups, migrations, and third-party inspection.

## Library folder

A library is an ordinary folder. ScreenAtlas manages exactly two entries inside it:

```
<library>/
  catalog.sqlite3          # SQLite catalog
  screens/<sha256>.png     # managed image files, named by content hash
```

- Imported source files are copied into `screens/`; originals are left in place.
- The catalog's `relative_path` column is never used as an arbitrary filesystem path. Gallery, backup, restore, and similarity reads require the exact `screens/<sha256>.png` form and reject links and reparse points.
- The library folder may live on an external drive. ScreenAtlas reports a missing folder before writing and never guesses a replacement.
- Version 1 catalogs may contain image paths outside this convention; they remain readable, but only managed images are served or backed up.

## Catalog identity

`catalog.sqlite3` is identified by SQLite metadata, not by its file name:

| Field | Value |
| --- | --- |
| `PRAGMA application_id` | `0x5341544C` (`SATL`) |
| `PRAGMA user_version` | `1` or `2`; `2` is current |
| Journal mode | Rollback journal (`DELETE`); MCP snapshots reject WAL |

Opening a catalog validates its identity, version, and canonical table definitions. A catalog with unexpected tables, triggers, extra unique indexes, a symlinked file, or an unknown version is refused rather than repaired.

## Schema version 2

Version 1 has one table:

```sql
CREATE TABLE screenshots (
    id INTEGER PRIMARY KEY,
    relative_path TEXT NOT NULL,
    sha256 TEXT NOT NULL UNIQUE
);
```

Version 2 keeps that table unchanged and adds:

```sql
CREATE TABLE apps (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE);
CREATE TABLE flows (id INTEGER PRIMARY KEY, name TEXT NOT NULL,
                    app_id INTEGER REFERENCES apps(id));
CREATE TABLE tags (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE);
CREATE TABLE screenshot_metadata (
    screenshot_id INTEGER PRIMARY KEY REFERENCES screenshots(id),
    app_id INTEGER REFERENCES apps(id), flow_id INTEGER REFERENCES flows(id),
    platform TEXT, screen TEXT, notes TEXT,
    width INTEGER, height INTEGER, file_type TEXT
);
CREATE TABLE screenshot_tags (
    screenshot_id INTEGER NOT NULL REFERENCES screenshots(id),
    tag_id INTEGER NOT NULL REFERENCES tags(id),
    PRIMARY KEY (screenshot_id, tag_id)
);
CREATE TABLE provenance (
    id INTEGER PRIMARY KEY, screenshot_id INTEGER NOT NULL REFERENCES screenshots(id),
    source_url TEXT, captured_at TEXT, notes TEXT
);
```

Notes:

- `screenshot_metadata` is optional per screenshot; `width`, `height`, and `file_type` are filled for PNGs imported into a version 2 catalog.
- Tags are stored once in `tags` and associated through `screenshot_tags`; a screenshot's tag list is the set of associated names, ordered by stored binary value.
- A screenshot may have several `provenance` rows. Editing a source URL updates the earliest row; capture adds a new row. Provenance notes hold the capture summary.
- `sha256` is the SHA-256 of the exact file bytes in `screens/`. It is unique, so a byte-identical import is a duplicate and adds nothing.
- Foreign keys are declared but SQLite enforcement is per connection. ScreenAtlas deletes dependent rows explicitly inside the same transaction.

## Settings file

The selected library path is the only persisted setting:

```json
{
  "version": 1,
  "library": "/absolute/path/to/library"
}
```

Location:

| Platform | Path |
| --- | --- |
| Windows | `%APPDATA%\ScreenAtlas\settings.json` |
| Linux and other POSIX | `$XDG_CONFIG_HOME/screenatlas/settings.json`, otherwise `~/.config/screenatlas/settings.json` |
| Override (all platforms) | The file named by `SCREENATLAS_SETTINGS` |

The file is written atomically with owner-only permissions where supported. It is never stored inside the library, so an unplugged drive cannot prevent the app from starting and reporting the problem. It contains no credentials, tokens, or history.

## Backup format

`backup` creates an ordinary folder:

```
<backup>/
  catalog.sqlite3
  screens/<sha256>.png
  manifest.json
```

Manifest version 1:

```json
{
  "backup_version": 1,
  "created_at": "2026-11-30T12:00:00+00:00",
  "screenshots": 2,
  "catalog_sha256": "<64 hex characters>",
  "files": {
    "screens/<sha256>.png": "<sha256>"
  }
}
```

- `catalog_sha256` is the hash of the copied catalog file.
- `files` lists every managed image and its content hash. `screenshots` must equal the number of entries.
- `verify-backup` checks the manifest shape, the catalog hash, the catalog schema, and every listed image.
- `restore-backup` verifies the whole backup before writing, re-hashes bytes while copying, requires a new or empty destination outside the backup, and refuses unknown manifest versions.
- Back up an idle library (no other program writing). MCP reads additionally require no journal, WAL, or shared-memory sidecar.

## Migration policy

ScreenAtlas 0.1.0 reads schema versions 1 and 2. Version 2 is the only version it writes.

- **Version 1 stays readable.** List, show, search, filters, the gallery, backup, restore, and MCP metadata calls work. Editing metadata or tags, removal, duplicate deletion, and capture require version 2 and fail with a message to run `migrate`.
- **Migration is explicit.** `python -m screenatlas migrate <library>` adds the version 2 tables, sets `user_version = 2`, and preserves every screenshot row and image file. It runs in one `BEGIN IMMEDIATE` transaction, validates before writing, refuses if any version 2 table name already exists, is retryable after failure, and is a no-op on a version 2 catalog.
- **No downgrade.** A version 2 catalog cannot be opened as version 1. Keep a verified backup before migrating if an older release must remain usable.
- **Future versions.** A schema change increments `user_version`, ships one documented migration, and updates this file, `CHANGELOG.md`, and the release notes. Tools refuse versions they do not know instead of guessing or silently upgrading. The project does not rewrite a catalog in place without the explicit CLI migration.
- **Backup manifests** follow the same rule: a layout change increments `backup_version`; restore refuses versions it does not know.
- **Compatibility intent.** A library created by 0.1.0 is intended to remain readable by later 0.x releases, either directly or through a documented migration. Anything that cannot preserve that intent is called out in the release notes before it ships.

## Quiescence rules

These are single-writer formats with defensive validation, not a multi-client database service:

- Do not run two ScreenAtlas writers against one library at the same time.
- MCP reads take an in-memory snapshot per call. Keep the catalog unchanged while a call runs, and do not use WAL mode or leave journal/WAL/shared-memory sidecars.
- Backups, migrations, restore, and folder import should run while no other program is modifying the library.
- Concurrent in-place filesystem mutation cannot be ruled out by any local process; detected replacement or modification is refused, not repaired.
