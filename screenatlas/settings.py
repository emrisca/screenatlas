"""Local-only application settings that remember one selected library path.

The settings file holds nothing but the library location. It is written to the
local application-config directory (or ``SCREENATLAS_SETTINGS``) and never to
the library itself, so a disconnected external drive cannot prevent the app
from starting and reporting the problem.
"""
import json
import os
from pathlib import Path
import sqlite3
import stat
from tempfile import NamedTemporaryFile

from .library import require_catalog


SETTINGS_VERSION = 1
SETTINGS_ENV_VAR = "SCREENATLAS_SETTINGS"


def settings_path():
    """Return the local settings file path, honoring the test/portable override."""
    override = os.environ.get(SETTINGS_ENV_VAR)
    if override:
        return Path(override).expanduser()
    if os.name == "nt":
        base = os.environ.get("APPDATA")
        return (Path(base) if base else Path.home() / "AppData" / "Roaming") / "ScreenAtlas" / "settings.json"
    base = os.environ.get("XDG_CONFIG_HOME")
    return (Path(base) if base else Path.home() / ".config") / "screenatlas" / "settings.json"


def load_settings(path=None):
    """Read settings without creating or modifying anything; missing is empty."""
    path = Path(path) if path is not None else settings_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeError, ValueError) as exc:
        raise ValueError(f"cannot read settings file {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"invalid settings file {path}: expected a JSON object")
    if data.get("version") != SETTINGS_VERSION:
        raise ValueError(f"unsupported settings file version in {path}")
    if "library" in data and (not isinstance(data["library"], str) or not data["library"].strip()):
        raise ValueError(f"invalid settings file {path}: library must be a non-empty path string")
    return data


def save_settings(settings, path=None):
    """Atomically replace the settings file with local-only JSON."""
    path = Path(path) if path is not None else settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        pass
    else:
        if stat.S_ISLNK(mode) or not stat.S_ISREG(mode):
            raise ValueError(f"settings path must be a regular file: {path}")
    payload = json.dumps({**settings, "version": SETTINGS_VERSION}, ensure_ascii=True, indent=2) + "\n"
    staged = None
    try:
        with NamedTemporaryFile(dir=path.parent, prefix=".screenatlas-settings-", delete=False) as file:
            staged = Path(file.name)
            file.write(payload.encode("utf-8"))
            file.flush()
            os.fsync(file.fileno())
        if os.name != "nt":
            staged.chmod(0o600)
        os.replace(staged, path)
        staged = None
    finally:
        if staged is not None:
            staged.unlink(missing_ok=True)


def load_library(path=None):
    """Return the selected library path, or None when setup has not run."""
    value = load_settings(path).get("library")
    return Path(value) if value else None


def library_status(root):
    """Describe the selected library and whether it is usable right now."""
    root = Path(root)
    try:
        info = root.lstat()
    except FileNotFoundError:
        return {"state": "missing", "path": str(root),
                "detail": "The library folder is not reachable. Reconnect its drive or choose another library."}
    except OSError as exc:
        return {"state": "invalid", "path": str(root), "detail": f"Cannot inspect the library folder: {exc}"}
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
        return {"state": "invalid", "path": str(root), "detail": "The library folder is a link or reparse point."}
    if not stat.S_ISDIR(info.st_mode):
        return {"state": "invalid", "path": str(root), "detail": "The library path is not a directory."}
    try:
        (root / "catalog.sqlite3").lstat()
    except FileNotFoundError:
        return {"state": "uninitialized", "path": str(root),
                "detail": "The folder has no ScreenAtlas catalog yet."}
    except OSError as exc:
        return {"state": "invalid", "path": str(root), "detail": f"Cannot inspect the catalog: {exc}"}
    try:
        require_catalog(root)
    except sqlite3.Error as exc:
        return {"state": "invalid", "path": str(root), "detail": f"not a ScreenAtlas catalog: {exc}"}
    except (OSError, ValueError) as exc:
        return {"state": "invalid", "path": str(root), "detail": str(exc)}
    return {"state": "ready", "path": str(root), "catalog": str(root / "catalog.sqlite3")}


def select_library(root, path=None):
    """Validate an existing catalog and remember its absolute folder path."""
    root = Path(os.path.abspath(root))
    require_catalog(root)
    settings = load_settings(path)
    settings["library"] = str(root)
    save_settings(settings, path)
    return root


def selected_library(path=None):
    """Return the saved library, failing clearly when it is unset or unavailable."""
    settings_file = Path(path) if path is not None else settings_path()
    root = load_library(settings_file)
    if root is None:
        raise ValueError(f"no library selected; run `python -m screenatlas setup` first (settings: {settings_file})")
    status = library_status(root)
    if status["state"] != "ready":
        raise ValueError(f"library unavailable: {status['detail']} ({root})")
    return root
