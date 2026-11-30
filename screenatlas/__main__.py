import argparse
import json
import os
from pathlib import Path
import signal
import sqlite3
import sys
import threading

from .collect import CollectError, CollectOptions, collect_urls
from .importer import import_png, import_png_folder
from .library import init_catalog, migrate_catalog
from .metadata import edit_metadata, remove_duplicates, remove_screenshot
from .browse import explain_search, filter_screenshots, full_text_search, read_screenshots
from .settings import selected_library


def positive_integer(value):
    try:
        number = int(value)
        if number > 0:
            return number
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("must be a positive integer")


def port_number(value):
    try:
        number = int(value)
        if 0 <= number <= 65535:
            return number
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("must be a port between 0 and 65535")


def parent_is_alive(pid):
    """Report whether pid still exists, without disturbing it.

    ``os.kill(pid, 0)`` is only a permission probe on POSIX. On Windows any
    non-console signal is passed to ``TerminateProcess``, so probing a live
    parent that way would kill the desktop app; Windows waits on a
    synchronizable process handle with a zero timeout instead.
    """
    if os.name == "nt":
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        kernel32.WaitForSingleObject.restype = ctypes.c_ulong
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        synchronize = 0x00100000
        error_invalid_parameter = 87
        wait_object_0 = 0x00000000
        handle = kernel32.OpenProcess(synchronize, False, pid)
        if not handle:
            # Only a missing process proves absence; access denied still means it exists.
            return ctypes.get_last_error() != error_invalid_parameter
        try:
            return kernel32.WaitForSingleObject(handle, 0) != wait_object_0
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def exit_when_parent_gone(server, parent_pid):
    """Stop a desktop-started bridge once the app that owns it has exited.

    The check runs from the server's own request loop rather than a background
    thread, so a probe that cannot run leaves the bridge serving instead of
    looking healthy while its owner is gone.
    """
    def _shutdown_now():
        try:
            server.server_close()
        except Exception:
            pass
        os._exit(0)

    if not parent_is_alive(parent_pid):
        _shutdown_now()

    def check():
        if not parent_is_alive(parent_pid):
            _shutdown_now()

    server.service_actions = check


def main():
    parser = argparse.ArgumentParser(prog="screenatlas")
    commands = parser.add_subparsers(dest="command", required=True)
    init = commands.add_parser("init", help="initialize a local library catalog")
    init.add_argument("root", type=Path, help="existing library directory")
    migrate = commands.add_parser("migrate", help="migrate an existing catalog to version 2")
    migrate.add_argument("root", type=Path, help="existing initialized library directory")
    image_import = commands.add_parser("import", help="import one PNG into a local library")
    image_import.add_argument("root", type=Path, help="existing initialized library directory")
    image_import.add_argument("source", type=Path, help="source PNG file")
    folder_import = commands.add_parser("import-folder", help="import PNG files from one local folder")
    folder_import.add_argument("root", type=Path, help="existing initialized library directory")
    folder_import.add_argument("source", type=Path, help="source directory (not recursive)")
    edit = commands.add_parser("edit", help="edit metadata and tags for a screenshot")
    edit.add_argument("root", type=Path, help="existing version 2 library directory")
    edit.add_argument("id", type=int, help="screenshot ID")
    for field in ("app", "flow", "platform", "screen", "notes", "source-url"):
        group = edit.add_mutually_exclusive_group()
        destination = field.replace("-", "_")
        group.add_argument(f"--{field}", dest=destination, default=argparse.SUPPRESS)
        group.add_argument(f"--clear-{field}", dest=destination, action="store_const", const=None,
                           default=argparse.SUPPRESS)
    tags = edit.add_mutually_exclusive_group()
    tags.add_argument("--tag", dest="tags", action="append", default=argparse.SUPPRESS,
                      help="replace tags; repeat for multiple tags")
    tags.add_argument("--clear-tags", dest="tags", action="store_const", const=[], default=argparse.SUPPRESS)
    tag = commands.add_parser("tag", help="replace or clear screenshot tags")
    tag.add_argument("root", type=Path, help="existing version 2 library directory")
    tag.add_argument("id", type=int, help="screenshot ID")
    tag_options = tag.add_mutually_exclusive_group(required=True)
    tag_options.add_argument("--tag", dest="tags", action="append", help="replace tags; repeat for multiple tags")
    tag_options.add_argument("--clear-tags", dest="tags", action="store_const", const=[], help="remove all tags")
    remove = commands.add_parser("remove", help="remove a catalog entry and keep image files")
    remove.add_argument("root", type=Path, help="existing version 2 library directory")
    remove.add_argument("id", type=int, help="screenshot ID")
    duplicates = commands.add_parser("duplicates",
                                    help="find screenshots that repeat one source URL")
    duplicates.add_argument("root", type=Path, help="existing version 2 library directory")
    duplicates.add_argument("--apply", action="store_true",
                           help="delete the newer duplicates and their managed images")
    listing = commands.add_parser("list", help="list screenshots in ID order")
    listing.add_argument("root", type=Path, help="existing library directory")
    show = commands.add_parser("show", help="show a screenshot by ID")
    show.add_argument("root", type=Path, help="existing library directory")
    show.add_argument("id", type=int, help="screenshot ID")
    search = commands.add_parser("search", help="search screenshot paths and metadata")
    search.add_argument("root", type=Path, help="existing library directory")
    search.add_argument("query", nargs="?", help="literal case-insensitive substring")
    search.add_argument("--fts", action="store_true", help="interpret query using SQLite FTS5 syntax")
    search.add_argument("--explain", action="store_true", help="include match explanations")
    for field in ("app", "platform", "flow"):
        search.add_argument(f"--{field}", help=f"exact case-insensitive {field} name")
    search.add_argument("--tag", dest="tags", action="append", help="require this tag; repeat to require all")
    for name in ("min-width", "max-width", "min-height", "max-height"):
        search.add_argument(f"--{name}", type=positive_integer, help="inclusive pixel bound")
    similar = commands.add_parser("similar", help="find visually similar managed screenshots (optional Pillow)")
    similar.add_argument("root", type=Path, help="existing library directory")
    similar.add_argument("id", type=int, help="reference screenshot ID")
    similar.add_argument("--limit", type=positive_integer, default=10, help="maximum results, 1 to 100 (default 10)")
    setup = commands.add_parser("setup", help="create or open a local library and remember it")
    setup.add_argument("root", nargs="?", type=Path, help="library folder (prompts when omitted)")
    serve = commands.add_parser("serve", help="serve the local gallery on loopback")
    serve.add_argument("root", nargs="?", type=Path, help="library folder (defaults to the saved selection)")
    serve.add_argument("--port", type=port_number, default=8765, help="loopback port, 0 for any free port (default 8765)")
    serve.add_argument("--parent-pid", type=positive_integer,
                       help="exit when this process is gone (used by the desktop app)")
    capture = commands.add_parser("capture", help="serve the loopback browser-capture bridge")
    capture.add_argument("root", nargs="?", type=Path, help="library folder (defaults to the saved selection)")
    capture.add_argument("--port", type=port_number, default=8766, help="loopback port, 0 for any free port (default 8766)")
    capture.add_argument("--parent-pid", type=positive_integer,
                         help="exit when this process is gone (used by the desktop app)")
    collect = commands.add_parser("collect", help="capture URLs headlessly with an installed Chromium browser")
    collect.add_argument("urls", nargs="*", help="http:// or https:// URLs to capture")
    collect.add_argument("--root", type=Path, help="library folder (defaults to the saved selection)")
    collect.add_argument("--file", type=Path, help="read URLs from a text file (one per line, - for stdin)")
    collect.add_argument("--stdin-json", action="store_true", help="read batch config JSON from stdin")
    collect.add_argument("--full-page", action="store_true", help="capture the full scrollable page height")
    collect.add_argument("--tag", dest="tags", action="append", help="apply this tag to every capture")
    collect.add_argument("--notes", help="notes applied to every capture")
    collect.add_argument("--concurrency", type=positive_integer, default=4, help="parallel browser tabs (default 4)")
    collect.add_argument("--width", type=positive_integer, default=1440, help="viewport width (default 1440)")
    collect.add_argument("--height", type=positive_integer, default=900, help="viewport height (default 900)")
    collect.add_argument("--scale", type=positive_integer, default=2, help="device scale factor 1-3 (default 2)")
    collect.add_argument("--refresh", action="store_true", help="re-capture URLs already present in the library")
    collect.add_argument("--browser", help="explicit Chrome/Chromium/Brave/Edge executable path")
    collect.add_argument("--json", action="store_true", dest="json_output", help="stream NDJSON progress and summary")
    collect.add_argument("--parent-pid", type=positive_integer,
                         help="exit and clean up when this parent process ID stops running")
    backup = commands.add_parser("backup", help="copy a library to a new folder and verify it")
    backup.add_argument("root", type=Path, help="existing library directory")
    backup.add_argument("destination", type=Path, help="new or empty backup directory")
    verify_backup = commands.add_parser("verify-backup", help="re-check a ScreenAtlas backup")
    verify_backup.add_argument("destination", type=Path, help="backup directory to verify")
    restore = commands.add_parser("restore-backup", help="restore a verified backup into a new library")
    restore.add_argument("source", type=Path, help="verified backup directory")
    restore.add_argument("destination", type=Path, help="new or empty library directory")
    args = parser.parse_args()
    if args.command == "search":
        filters = {name: getattr(args, name) for name in
                   ("app", "platform", "flow", "tags", "min_width", "max_width", "min_height", "max_height")}
        if args.query is None and not any(value is not None for value in filters.values()):
            search.error("provide a query or at least one filter")
    try:
        if args.command == "init":
            init_catalog(args.root)
        elif args.command == "migrate":
            print("Migrated catalog to version 2." if migrate_catalog(args.root) else "Catalog is already version 2.")
        elif args.command == "import":
            import_png(args.root, args.source)
        elif args.command == "edit":
            changes = {field: getattr(args, field) for field in
                       ("app", "flow", "platform", "screen", "notes", "source_url") if hasattr(args, field)}
            edit_metadata(args.root, args.id, changes, getattr(args, "tags", None))
            print(f"Updated screenshot {args.id}.")
        elif args.command == "tag":
            edit_metadata(args.root, args.id, {}, args.tags)
            print(f"Updated tags for screenshot {args.id}.")
        elif args.command == "remove":
            remove_screenshot(args.root, args.id)
            print(f"Removed screenshot {args.id} from the catalog; image files were kept.")
        elif args.command == "duplicates":
            result = remove_duplicates(args.root, apply=args.apply)
            if not result["groups"]:
                print("No duplicate source URLs found.")
            elif result["applied"]:
                print(f"Removed {len(result['removed'])} duplicate(s) across "
                      f"{len(result['groups'])} source URL(s).")
            else:
                print(json.dumps(result["groups"], ensure_ascii=True, indent=2))
                print(f"{result['duplicates']} duplicate(s) across {len(result['groups'])} source "
                      f"URL(s); re-run with --apply to remove them.")
        elif args.command == "similar":
            from .similarity import find_similar
            print(json.dumps(find_similar(args.root, args.id, args.limit), ensure_ascii=True, indent=2))
        elif args.command in ("list", "show", "search"):
            if args.command == "search" and args.fts and args.query is not None:
                results = full_text_search(args.root, args.query)
            else:
                results = read_screenshots(args.root, screenshot_id=args.id if args.command == "show" else None,
                                           query=args.query if args.command == "search" else None)
            if args.command == "search":
                results = filter_screenshots(results, filters)
                if args.explain:
                    results = explain_search(results, args.query, args.fts, filters)
            print(json.dumps(results[0] if args.command == "show" else results, ensure_ascii=True, indent=2))
        elif args.command == "setup":
            from .setup import run_setup
            run_setup(args.root)
        elif args.command == "serve":
            from .gallery import http_server
            root = args.root if args.root is not None else selected_library()
            server = http_server(root, args.port)
            if args.parent_pid is not None:
                exit_when_parent_gone(server, args.parent_pid)
            host, port = server.server_address[:2]
            print(f"Serving {root} at http://{host}:{port}/ (loopback only; press Ctrl+C to stop)")
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                print("\nStopped.")
            finally:
                server.server_close()
        elif args.command == "collect":
            root = args.root if args.root is not None else selected_library()
            if args.stdin_json:
                cfg = json.loads(sys.stdin.read() or "{}")
                if not isinstance(cfg, dict):
                    raise CollectError("stdin JSON must be an object")
                urls = list(cfg.get("urls") or [])
                opts = CollectOptions(
                    full_page=bool(cfg.get("full_page", args.full_page)),
                    tags=cfg.get("tags") if cfg.get("tags") is not None else args.tags,
                    notes=cfg.get("notes") if cfg.get("notes") is not None else args.notes,
                    concurrency=int(cfg.get("concurrency") or args.concurrency),
                    width=int(cfg.get("width") or args.width),
                    height=int(cfg.get("height") or args.height),
                    scale=int(cfg.get("scale") or args.scale),
                    refresh=bool(cfg.get("refresh", args.refresh)),
                    browser=cfg.get("browser") or args.browser,
                    parent_pid=cfg.get("parent_pid") if cfg.get("parent_pid") is not None else args.parent_pid,
                )
            else:
                urls = list(args.urls)
                if args.file is not None:
                    raw = sys.stdin.read() if str(args.file) == "-" else args.file.read_text(encoding="utf-8")
                    for line in raw.splitlines():
                        item = line.strip()
                        if item and not item.startswith("#"):
                            urls.append(item)
                if not urls:
                    collect.error("provide URLs, --file, or --stdin-json")
                opts = CollectOptions(
                    full_page=args.full_page,
                    tags=args.tags,
                    notes=args.notes,
                    concurrency=args.concurrency,
                    width=args.width,
                    height=args.height,
                    scale=args.scale,
                    refresh=args.refresh,
                    browser=args.browser,
                    parent_pid=args.parent_pid,
                )

            def _emit(event):
                if args.json_output:
                    print(json.dumps(event, ensure_ascii=True), flush=True)
                else:
                    item = event["item"]
                    status = item["status"]
                    if event.get("type") == "status":
                        reason = f" ({item['error']})" if item.get("error") else ""
                        print(f"[retry] {item['url']}{reason}", flush=True)
                    else:
                        detail = f" (#{item['id']})" if "id" in item else f" - {item.get('error', '')}"
                        print(f"[{event['processed']}/{event['total']}] {status}: {item['url']}{detail}", flush=True)

            stop_event = threading.Event()
            prev_handlers = {}
            for sig_name in ("SIGTERM", "SIGINT"):
                sig = getattr(signal, sig_name, None)
                if sig is not None:
                    try:
                        prev_handlers[sig] = signal.signal(sig, lambda _s, _f: stop_event.set())
                    except ValueError:
                        pass
            try:
                summary = collect_urls(root, urls, opts, on_progress=_emit, stop_event=stop_event)
            finally:
                for sig, prev in prev_handlers.items():
                    try:
                        signal.signal(sig, prev)
                    except (ValueError, OSError):
                        pass
            if args.json_output:
                print(json.dumps({"type": "done", **summary}, ensure_ascii=True), flush=True)
            else:
                print(
                    f"Collected {summary['processed']} URL(s): "
                    f"{summary['saved']} saved, {summary['skipped_existing']} skipped, "
                    f"{summary['duplicates']} duplicate, {summary['failed']} failed."
                )
        elif args.command == "capture":
            from .capture import capture_server
            root = args.root if args.root is not None else selected_library()
            server = capture_server(root, args.port)
            if args.parent_pid is not None:
                exit_when_parent_gone(server, args.parent_pid)
            host, port = server.server_address[:2]
            print(f"Capture bridge for {root} at http://{host}:{port}/ (loopback only; press Ctrl+C to stop)")
            print("Pairing token (valid for this run): " + server.token)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                print("\nStopped.")
            finally:
                server.server_close()
        elif args.command == "backup":
            from .backup import backup_library
            manifest = backup_library(args.root, args.destination)
            print(f"Verified backup of {manifest['screenshots']} screenshot(s) in {args.destination}.")
        elif args.command == "verify-backup":
            from .backup import verify_backup
            result = verify_backup(args.destination)
            print(f"Backup OK: {result['screenshots']} screenshot(s), catalog {result['catalog']}.")
        elif args.command == "restore-backup":
            from .backup import restore_backup
            result = restore_backup(args.source, args.destination)
            print(f"Restored {result['screenshots']} screenshot(s) into {args.destination}.")
        else:
            counts = {status: 0 for status in ("imported", "duplicate", "skipped", "failed")}
            for status, name, detail in import_png_folder(args.root, args.source):
                counts[status] += 1
                print(f"{status}: {name!r}" + (f" — {detail}" if detail else ""))
            print("Summary: " + ", ".join(f"{status}={count}" for status, count in counts.items()))
            if counts["failed"]:
                parser.exit(1)
    except (CollectError, OSError, ValueError, sqlite3.Error) as exc:
        parser.exit(1, f"screenatlas: {exc}\n")


if __name__ == "__main__":
    main()
