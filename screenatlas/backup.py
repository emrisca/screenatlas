"""Verified local backups of one library folder."""
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat

from .browse import read_screenshots
from .library import _validate_catalog, require_catalog_with_identity
from .similarity import _managed_image


BACKUP_VERSION = 1
MANIFEST_NAME = "manifest.json"
IMAGE_NAME = re.compile(r"screens/[0-9a-f]{64}\.png")


def _real(path):
    """Resolve links so a containment check cannot be bypassed by a symlink."""
    return Path(os.path.realpath(path))


def _sha256(data):
    return hashlib.sha256(data).hexdigest()


def _copy_catalog(source, destination):
    staged = destination / ".catalog.sqlite3.partial"
    try:
        with closing(sqlite3.connect(source.absolute().as_uri() + "?mode=ro", uri=True)) as reader:
            with closing(sqlite3.connect(staged)) as writer:
                reader.backup(writer)
        os.replace(staged, destination / "catalog.sqlite3")
    finally:
        staged.unlink(missing_ok=True)


def backup_library(root, destination):
    """Copy the catalog and managed PNGs to a new folder, then verify the copy."""
    root = Path(os.path.abspath(root))
    require_catalog_with_identity(root)
    destination = Path(os.path.abspath(destination))
    real_root, real_destination = _real(root), _real(destination)
    if real_destination == real_root or real_root in real_destination.parents:
        raise ValueError("backup destination must be outside the library folder")
    if destination.exists():
        if not destination.is_dir() or any(destination.iterdir()):
            raise ValueError("backup destination must be a new or empty directory")
    else:
        destination.mkdir(parents=True)

    entries = read_screenshots(root)
    files = {}
    screens = destination / "screens"
    if entries:
        screens.mkdir()
    for entry in entries:
        data = _managed_image(root, entry)
        digest = _sha256(data)
        if digest != entry["sha256"]:
            raise ValueError(f"managed image for screenshot {entry['id']} does not match its catalog hash")
        name = f"screens/{digest}.png"
        with open(screens / f"{digest}.png", "xb") as target:
            target.write(data)
        files[name] = digest

    _copy_catalog(root / "catalog.sqlite3", destination)
    catalog = destination / "catalog.sqlite3"
    _validate_catalog(catalog, catalog.lstat().st_mode)

    manifest = {
        "backup_version": BACKUP_VERSION,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "screenshots": len(entries),
        "catalog_sha256": _sha256(catalog.read_bytes()),
        "files": files,
    }
    (destination / MANIFEST_NAME).write_text(
        json.dumps(manifest, ensure_ascii=True, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    verify_backup(destination)
    return manifest


def verify_backup(destination):
    """Check a backup's manifest, catalog, and every listed image."""
    destination = Path(os.path.abspath(destination))
    manifest_path = destination / MANIFEST_NAME
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ValueError(f"not a ScreenAtlas backup (missing {MANIFEST_NAME}): {destination}") from None
    except (OSError, UnicodeError, ValueError) as exc:
        raise ValueError(f"cannot read backup manifest {manifest_path}: {exc}") from exc
    if not isinstance(manifest, dict) or manifest.get("backup_version") != BACKUP_VERSION:
        raise ValueError(f"unsupported backup manifest: {manifest_path}")
    files = manifest.get("files")
    if not isinstance(files, dict) or not isinstance(manifest.get("screenshots"), int):
        raise ValueError(f"invalid backup manifest: {manifest_path}")
    if manifest["screenshots"] != len(files):
        raise ValueError(f"backup manifest count does not match its file list: {manifest_path}")

    catalog = destination / "catalog.sqlite3"
    try:
        if _sha256(catalog.read_bytes()) != manifest.get("catalog_sha256"):
            raise ValueError(f"backup catalog does not match the manifest: {catalog}")
        _validate_catalog(catalog, catalog.lstat().st_mode)
    except FileNotFoundError:
        raise ValueError(f"backup catalog is missing: {catalog}") from None
    except OSError as exc:
        raise ValueError(f"cannot read backup catalog {catalog}: {exc}") from exc

    for name, digest in files.items():
        if not isinstance(name, str) or not isinstance(digest, str) or not IMAGE_NAME.fullmatch(name):
            raise ValueError(f"invalid image entry in backup manifest: {name!r}")
        target = destination / name
        try:
            data = target.read_bytes()
        except FileNotFoundError:
            raise ValueError(f"backup image is missing: {name}") from None
        except OSError as exc:
            raise ValueError(f"cannot read backup image {name}: {exc}") from exc
        if _sha256(data) != digest:
            raise ValueError(f"backup image does not match the manifest: {name}")
    return {"catalog": str(catalog), "screenshots": len(files)}


def restore_backup(source, destination):
    """Restore a verified backup into a new or empty folder, re-checking every byte."""
    source = Path(os.path.abspath(source))
    destination = Path(os.path.abspath(destination))
    real_source, real_destination = _real(source), _real(destination)
    if (real_destination == real_source or real_source in real_destination.parents
            or real_destination in real_source.parents):
        raise ValueError("restore destination must be outside the backup folder")
    if destination.exists():
        info = destination.lstat()
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode) or any(destination.iterdir()):
            raise ValueError("restore destination must be a new or empty directory")
    verify_backup(source)
    try:
        manifest = json.loads((source / MANIFEST_NAME).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError) as exc:
        raise ValueError(f"cannot read backup manifest {source / MANIFEST_NAME}: {exc}") from exc

    catalog_bytes = (source / "catalog.sqlite3").read_bytes()
    if _sha256(catalog_bytes) != manifest["catalog_sha256"]:
        raise ValueError("backup catalog changed after verification")
    managed = {}
    for name, digest in manifest["files"].items():
        data = (source / name).read_bytes()
        if _sha256(data) != digest:
            raise ValueError(f"backup image changed after verification: {name}")
        managed[name] = data

    # The catalog must describe exactly the managed images listed in the manifest.
    source_catalog = source / "catalog.sqlite3"
    with closing(sqlite3.connect(source_catalog.absolute().as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        rows = db.execute("SELECT relative_path, sha256 FROM screenshots").fetchall()
    if len(rows) != manifest["screenshots"] or any(
            managed.get(path) is None or _sha256(managed[path]) != digest for path, digest in rows):
        raise ValueError(f"backup catalog does not match its managed images: {source_catalog}")

    created = not destination.exists()
    if created:
        destination.mkdir(parents=True)
    target_catalog = destination / "catalog.sqlite3"
    written = []
    try:
        with open(target_catalog, "xb") as target:
            target.write(catalog_bytes)
        written.append(target_catalog)
        _validate_catalog(target_catalog, target_catalog.lstat().st_mode)
        if managed:
            screens = destination / "screens"
            screens.mkdir()
            for name, data in managed.items():
                target = destination / name
                with open(target, "xb") as handle:
                    handle.write(data)
                written.append(target)
        with closing(sqlite3.connect(
                target_catalog.absolute().as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
            count = db.execute("SELECT COUNT(*) FROM screenshots").fetchone()[0]
        if count != len(managed):
            raise ValueError("restored catalog image count does not match the backup")
    except BaseException:
        for path in reversed(written):
            path.unlink(missing_ok=True)
        if managed:
            try:
                (destination / "screens").rmdir()
            except OSError:
                pass
        if created:
            try:
                destination.rmdir()
            except OSError:
                pass
        raise
    return {"catalog": str(target_catalog), "screenshots": count}
