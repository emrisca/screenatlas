from contextlib import closing
import hashlib
import os
from pathlib import Path
import sqlite3
import stat
import struct
from tempfile import NamedTemporaryFile
import zlib

from .library import require_catalog_with_identity


PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _read_png(source, data=None):
    if data is None:
        data = source.read_bytes()
    if not data.startswith(PNG_SIGNATURE):
        raise ValueError(f"source is not a valid PNG: {source}")

    position = len(PNG_SIGNATURE)
    saw_ihdr = saw_idat = False
    idat_parts = []
    idat_closed = False
    while position < len(data):
        if len(data) - position < 12:
            break
        length, = struct.unpack(">I", data[position:position + 4])
        chunk_end = position + 12 + length
        if chunk_end > len(data):
            break
        kind = data[position + 4:position + 8]
        payload = data[position + 8:position + 8 + length]
        checksum, = struct.unpack(">I", data[position + 8 + length:chunk_end])
        if zlib.crc32(kind + payload) & 0xffffffff != checksum:
            break
        if not saw_ihdr:
            if kind != b"IHDR" or length != 13:
                break
            width, height, bit_depth, color_type, compression, filtering, interlace = struct.unpack(
                ">IIBBBBB", payload)
            valid_depths = {0: {1, 2, 4, 8, 16}, 2: {8, 16}, 3: {1, 2, 4, 8},
                            4: {8, 16}, 6: {8, 16}}
            if (not width or not height or bit_depth not in valid_depths.get(color_type, set())
                    or compression != 0 or filtering != 0 or interlace not in (0, 1)):
                break
            saw_ihdr = True
        elif kind == b"IDAT":
            if idat_closed:
                break
            saw_idat = True
            idat_parts.append(payload)
        elif kind == b"IHDR":
            break
        elif kind == b"IEND" and length == 0 and saw_idat and chunk_end == len(data):
            try:
                stream = zlib.decompressobj()
                stream.decompress(b"".join(idat_parts))
                stream.flush()
            except zlib.error:
                break
            if stream.eof and not stream.unused_data:
                return data
            break
        elif saw_idat:
            idat_closed = True
        position = chunk_end
    raise ValueError(f"source is not a valid PNG: {source}")


def _publish_image(staged, target):
    if os.name == "nt":
        # Windows rename fails if the destination is already occupied.
        staged.rename(target)
    else:
        # POSIX rename can overwrite; hard-link creation cannot.
        target.hardlink_to(staged)


def _stage_image(screens, data):
    staged_path = None
    staged = None
    try:
        staged = NamedTemporaryFile(dir=screens, prefix=".screenatlas-import-", delete=False)
        staged_path = Path(staged.name)
        try:
            staged.write(data)
            staged.flush()
            os.fsync(staged.fileno())
        finally:
            staged.close()
        return staged_path
    except BaseException:
        if staged is not None:
            try:
                staged.close()
            except OSError:
                pass
        if staged_path is not None:
            staged_path.unlink(missing_ok=True)
        raise


def _open_writable_catalog(root):
    catalog, identity = require_catalog_with_identity(root)
    uri = catalog.absolute().as_uri() + "?mode=rw"
    db = sqlite3.connect(uri, uri=True)
    try:
        current = catalog.lstat()
        if (current.st_dev, current.st_ino) != identity:
            raise ValueError(f"catalog changed before writable open: {catalog}")
    except BaseException:
        db.close()
        raise
    return db


def import_png(root, source):
    data = _read_png(source)
    return _import_png_data(root, data)


def _import_png_data(root, data, db=None):
    digest = hashlib.sha256(data).hexdigest()
    relative_path = Path("screens") / f"{digest}.png"

    if db is not None:
        return _import_png_data_with_db(root, data, digest, relative_path, db)
    with closing(_open_writable_catalog(root)) as owned_db:
        return _import_png_data_with_db(root, data, digest, relative_path, owned_db)


def _import_png_data_with_db(root, data, digest, relative_path, db):
    db.execute("PRAGMA foreign_keys = ON")
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if db.execute("SELECT 1 FROM screenshots WHERE sha256 = ?", (digest,)).fetchone():
        return False

    screens = root / relative_path.parent
    try:
        mode = screens.lstat().st_mode
    except FileNotFoundError:
        try:
            screens.mkdir()
        except FileExistsError:
            mode = screens.lstat().st_mode
            if not stat.S_ISDIR(mode) or stat.S_ISLNK(mode):
                raise ValueError(f"image directory must be a regular directory: {screens}")
    else:
        if not stat.S_ISDIR(mode) or stat.S_ISLNK(mode):
            raise ValueError(f"image directory must be a regular directory: {screens}")

    target = root / relative_path
    staged_path = _stage_image(screens, data)
    try:
        try:
            _publish_image(staged_path, target)
        except FileExistsError:
            try:
                matches_target = target.read_bytes() == data
            except OSError:
                matches_target = False
            if not matches_target:
                raise ValueError(f"image path is already occupied: {target}") from None
        with db:
            cursor = db.execute(
                "INSERT OR IGNORE INTO screenshots (relative_path, sha256) VALUES (?, ?)",
                (relative_path.as_posix(), digest),
            )
            if cursor.rowcount == 1 and version == 2:
                width, height = struct.unpack(">II", data[16:24])
                db.execute("INSERT INTO screenshot_metadata (screenshot_id, width, height, file_type) VALUES (?, ?, ?, ?)",
                           (cursor.lastrowid, width, height, "PNG"))
            return cursor.rowcount == 1
    finally:
        staged_path.unlink(missing_ok=True)


def _is_reparse_or_link(info):
    return (stat.S_ISLNK(info.st_mode) or
            bool(getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)))


def _read_folder_candidate(path):
    # Open the entry itself, never a link target, even if it changes after scanning.
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        import msvcrt

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        create = kernel.CreateFileW
        create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                           wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        create.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.CloseHandle.restype = wintypes.BOOL
        handle = create(str(path), 0x80000000, 7, None, 3, 0x00200000, None)
        if handle == wintypes.HANDLE(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
        except BaseException:
            kernel.CloseHandle(handle)
            raise
    else:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(source.fileno())
        if _is_reparse_or_link(info) or not stat.S_ISREG(info.st_mode):
            raise ValueError(f"candidate is not a regular file: {path}")
        return source.read()


def import_png_folder(root, folder):
    """Yield (status, name, detail) in a deterministic order for one folder."""
    info = folder.lstat()
    if _is_reparse_or_link(info) or not stat.S_ISDIR(info.st_mode):
        raise ValueError(f"source must be a regular directory: {folder}")
    # Validate even for an empty folder, before reporting success.
    with closing(_open_writable_catalog(root)):
        pass
    with os.scandir(folder) as entries:
        candidates = sorted((entry.name for entry in entries if entry.name.lower().endswith(".png")),
                            key=lambda name: (name.casefold(), name))
    for name in candidates:
        path = folder / name
        try:
            info = path.lstat()
            if _is_reparse_or_link(info) or not stat.S_ISREG(info.st_mode):
                yield "skipped", name, "not a regular file"
                continue
            data = _read_png(path, _read_folder_candidate(path))
            imported = _import_png_data(root, data)
            yield ("imported" if imported else "duplicate"), name, ""
        except (OSError, ValueError, sqlite3.Error) as exc:
            yield "failed", name, str(exc)
