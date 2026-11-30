"""Optional read-only MCP server bound to one explicitly selected library."""
import argparse
import os
from pathlib import Path
import sqlite3
import stat
import sys
from typing import Annotated, Any
from contextlib import closing

from .browse import read_screenshots_from_db


def _public_entry(entry):
    # Catalog paths are untrusted data, and no tool needs to expose file paths.
    return {key: value for key, value in entry.items() if key != "relative_path"}


class BoundCatalog:
    """Reject redirection or replacement of the selected root and catalog."""
    def __init__(self, root):
        selected = Path(os.path.abspath(root))
        try:
            info = selected.lstat()
        except FileNotFoundError:
            raise ValueError(f"library root does not exist: {selected}") from None
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise ValueError(f"library path contains a symlink or reparse point: {selected}")
        # Resolve links above the selected root once (macOS routes every temporary
        # path through the /var symlink), then bind the resolved components by
        # identity. A link at the selected root itself is still refused above.
        self.root = Path(os.path.realpath(selected))
        self.paths = tuple(reversed((self.root, *self.root.parents))) + (self.root / "catalog.sqlite3",)
        self.identities = self._identities()
        self.read()

    def _identities(self):
        identities = []
        for index, path in enumerate(self.paths):
            info = path.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                raise ValueError(f"library path contains a symlink or reparse point: {path}")
            expected_type = stat.S_ISREG if index == len(self.paths) - 1 else stat.S_ISDIR
            if not expected_type(info.st_mode):
                raise ValueError(f"library path has an unexpected file type: {path}")
            identities.append((info.st_dev, info.st_ino))
        return tuple(identities)

    def check(self):
        if self._identities() != self.identities:
            raise ValueError("bound library root or catalog was replaced")

    def read(self, **kwargs):
        self.check()
        self._check_journals()
        path = self.paths[-1]
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(path, flags)
        with os.fdopen(fd, "rb") as file:
            before = os.fstat(file.fileno())
            if ((before.st_dev, before.st_ino) != self.identities[-1] or not stat.S_ISREG(before.st_mode)
                    or getattr(before, "st_file_attributes", 0) & 0x400):
                raise ValueError("opened catalog differs from bound catalog")
            data = file.read()
            after = os.fstat(file.fileno())
            if ((before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns, before.st_ctime_ns) !=
                    (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns)
                    or len(data) != before.st_size):
                raise ValueError("catalog changed during snapshot")
        self._check_journals()
        self.check()
        if len(data) < 100 or data[:16] != b"SQLite format 3\x00":
            raise ValueError("catalog is not a valid SQLite database")
        if data[18:20] != b"\x01\x01":
            raise ValueError("MCP snapshot requires a rollback-journal catalog; WAL mode is unsupported")
        with closing(sqlite3.connect(":memory:")) as db:
            if not hasattr(db, "deserialize"):
                raise ValueError("MCP snapshot requires SQLite deserialization support")
            db.deserialize(data)
            db.execute("PRAGMA query_only = ON")
            return read_screenshots_from_db(db, path, **kwargs)

    def _check_journals(self):
        for suffix in ("-journal", "-wal", "-shm"):
            sidecar = self.paths[-1].with_name(self.paths[-1].name + suffix)
            try:
                sidecar.lstat()
            except FileNotFoundError:
                continue
            raise ValueError(f"MCP snapshot requires no journal or WAL sidecars: {sidecar.name}")


def create_server(root):
    try:
        from mcp.server.fastmcp import FastMCP
        from mcp.types import ToolAnnotations
        from pydantic import Field
    except ImportError as exc:
        raise RuntimeError('MCP server requires the optional SDK: python -m pip install "mcp>=1.30,<2"') from exc

    # Verify before serving and bind an absolute path for the server lifetime.
    catalog = BoundCatalog(root)
    server = FastMCP("ScreenAtlas", instructions="Read-only access to one selected local screenshot catalog.")
    read_only = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)

    @server.tool(annotations=read_only, structured_output=True)
    def search_screens(query: str, limit: Annotated[int, Field(ge=1, le=100)] = 20) -> dict[str, Any]:
        """Search catalog text by case-insensitive literal substring; return at most 100 entries in ID order."""
        results = catalog.read(query=query)
        return {"screenshots": [_public_entry(entry) for entry in results[:limit]],
                "total": len(results)}

    @server.tool(annotations=read_only, structured_output=True)
    def get_screen(screenshot_id: Annotated[int, Field(ge=1)]) -> dict[str, Any]:
        """Get catalog metadata for one positive screenshot ID. Image bytes and paths are not returned."""
        return _public_entry(catalog.read(screenshot_id=screenshot_id)[0])

    @server.tool(annotations=read_only, structured_output=True)
    def list_facets() -> dict[str, Any]:
        """List distinct app, flow, platform and tag values currently used by screenshots."""
        entries = catalog.read()
        facets = {}
        for output, field in (("apps", "app"), ("flows", "flow"), ("platforms", "platform")):
            values = {entry[field] for entry in entries if isinstance(entry.get(field), str)}
            facets[output] = sorted(values, key=lambda value: (value.casefold(), value))
        facets["tags"] = sorted({tag for entry in entries for tag in entry.get("tags", [])},
                                key=lambda value: (value.casefold(), value))
        return facets

    @server.tool(annotations=read_only, structured_output=True)
    def compare_metadata(screenshot_ids: Annotated[list[Annotated[int, Field(strict=True, ge=1)]],
                                                     Field(min_length=2, max_length=20)]) -> dict[str, Any]:
        """Return metadata for 2 to 20 distinct positive IDs, sorted by ID; paths and image bytes are omitted."""
        if len(set(screenshot_ids)) != len(screenshot_ids):
            raise ValueError("screenshot IDs must be distinct")
        selected = set(screenshot_ids)
        entries = [entry for entry in catalog.read() if entry["id"] in selected]
        missing = sorted(selected - {entry["id"] for entry in entries})
        if missing:
            raise ValueError(f"unknown screenshot IDs: {missing}")
        return {"screenshots": [_public_entry(entry) for entry in entries]}

    return server


def main():
    parser = argparse.ArgumentParser(description="Serve one local ScreenAtlas catalog over MCP stdio")
    parser.add_argument("root", type=Path, help="existing ScreenAtlas library directory")
    args = parser.parse_args()
    try:
        server = create_server(args.root)
        server.run(transport="stdio")
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"screenatlas MCP: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
