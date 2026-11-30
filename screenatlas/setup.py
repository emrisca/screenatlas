"""First-run setup flow for one local library."""
import os
from pathlib import Path
import stat
from tempfile import NamedTemporaryFile

from .library import init_catalog
from .settings import library_status, select_library, settings_path


WELCOME = (
    "ScreenAtlas keeps screenshots, metadata, and the search catalog in a folder you choose.",
    "Nothing is uploaded and there is no telemetry. The settings file stores only that folder path.",
)


def _ask(prompt, input_fn):
    return input_fn(prompt).strip()


def _confirm(prompt, input_fn):
    return _ask(prompt, input_fn).casefold() in {"y", "yes"}


def _check_access(path):
    try:
        with os.scandir(path) as entries:
            any(True for _ in entries)
    except OSError as exc:
        raise ValueError(f"cannot read library folder {path}: {exc}") from exc
    try:
        with NamedTemporaryFile(dir=path, prefix=".screenatlas-access-", delete=True) as probe:
            probe.write(b"ScreenAtlas access check")
            probe.flush()
    except OSError as exc:
        raise ValueError(f"cannot write to library folder {path}: {exc}") from exc


def run_setup(root=None, *, input_fn=input, output=print, settings_file=None):
    """Create or open a library and save its path. Returns the library or None if cancelled."""
    for line in WELCOME:
        output(line)
    if root is None:
        answer = _ask("Library folder path (blank to cancel): ", input_fn)
        if not answer:
            output("Setup cancelled; nothing was changed.")
            return None
        root = Path(answer).expanduser()
    root = Path(os.path.abspath(root))
    output(f"Selected folder: {root}")

    if not root.exists():
        if not _confirm(f"{root} does not exist. Create it? [y/N] ", input_fn):
            output("Setup cancelled; nothing was changed.")
            return None
        try:
            root.mkdir()
        except OSError as exc:
            raise ValueError(f"cannot create library folder {root}: {exc}") from exc

    status = library_status(root)
    if status["state"] == "invalid":
        raise ValueError(status["detail"])
    if status["state"] == "uninitialized":
        try:
            with os.scandir(root) as entries:
                occupied = next(entries, None) is not None
        except OSError as exc:
            raise ValueError(f"cannot read library folder {root}: {exc}") from exc
        if occupied and not _confirm(
                f"{root} contains other files and no ScreenAtlas catalog. Initialize a library here? [y/N] ", input_fn):
            output("Setup cancelled; nothing was changed.")
            return None
        _check_access(root)
        init_catalog(root)
        output(f"Initialized a new version 2 catalog in {root}.")
    else:
        _check_access(root)
        output(f"Found an existing ScreenAtlas catalog in {root}; it was not modified.")

    settings_file = Path(settings_file) if settings_file is not None else settings_path()
    select_library(root, settings_file)
    output(f"Saved library selection in {settings_file}.")
    output(f"Images imported later are copied to {root / 'screens'}.")
    output("Back up the whole library folder; use `python -m screenatlas backup` for a verified copy.")
    output("If this folder is on an external drive, connect the drive before browsing. "
           "ScreenAtlas never writes to a library it cannot reach.")
    output("Open the local gallery with `python -m screenatlas serve`.")
    return root
