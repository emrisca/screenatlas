# ScreenAtlas 0.1.0 release notes

Released 2026-11-30. This is the first alpha release. It is intended for personal libraries of screenshots and data you own or are authorized to use.

## Install

Python 3.11 or newer is required. There is no bundled runtime and no standalone installer in 0.1.0.

```sh
python -m pip install screenatlas-0.1.0-py3-none-any.whl
```

Or install from a checkout:

```sh
python -m pip install ".[mcp,similarity]"
```

Start with `python -m screenatlas setup` to create or open a library and remember its path, then `python -m screenatlas serve` for the local gallery. Browser capture also needs `python -m screenatlas capture` and the unpacked extension in `browser-extension/`. The desktop shell is built from `desktop/` with `npm install` and `npm run tauri dev`.

## What is included

- Local SQLite catalog with a versioned schema and a version 1 to version 2 migration.
- Literal and FTS5 search, facet filters, dimension filters, and `--explain`.
- Loopback gallery with search, filters, detail and edit pages, streamed import, and capture provenance.
- Browser extension and bridge for user-triggered viewport and full-page capture.
- URL collection and batch capture with a durable queue: any number of URLs, three background tabs at a time, and resume after a closed popup.
- Verified backup, verification, and restore with a manifest and SHA-256 checks.
- Optional read-only MCP server returning catalog metadata only.
- Workflow skills for reference search, pattern comparison, and design critique.
- Optional desktop shell: folder pickers, search, editing, comparison, in-app URL capture on Windows, batch capture, duplicate review, and instant delete.
- Duplicate cleanup grouped by source URL, with instant grid updates and background catalog/file removal.

## Known limitations

### Platform and packaging

- Python 3.11 or newer must already be installed. 0.1.0 has no standalone desktop installer and no bundled Python runtime; that is post-0.1 work.
- The in-app **Capture URL** window uses WebView2 and is implemented on Windows only. macOS and Linux use the browser extension.
- The desktop shell has no automated live-browser coverage. The extension and desktop app were reviewed but not exercised in a live browser session for this release.

### Capture

- Only PNG is supported for import; folder import is non-recursive and skips links and non-files.
- Chrome blocks capture of some pages (`chrome://`, the Web Store, the PDF viewer, and tabs with another debugger attached). ScreenAtlas shows the browser error and saves nothing.
- Full-page capture is limited to 16,000 pixels per side. Fixed or sticky elements can appear once, and content never scrolled into view can be missing. Inspect the image before citing it.
- The extension has no background worker. Keep the popup open during a collection run; closing it stops the run, and reopening offers **Resume (N left)** for a queued batch. A URL that times out after 30 seconds counts as processed and is acknowledged.
- A byte-identical capture reports the existing screenshot ID and adds no provenance row.

### Search, metadata, and data

- A version 1 catalog can be browsed and served to MCP but not edited, captured into, or deduplicated until it is migrated.
- Tags match whole values; literal search is a case-insensitive substring, and FTS5 results can differ from literal results.
- `similar` is a 64-bit difference hash over managed images, not a semantic embedding index. It scans the whole library on each run and stores no index.
- Metadata the browser exposes fills only blank fields; your tags and notes take precedence. App, screen, platform, notes, and tags are length-capped.
- The catalog is a single-writer format. Do not run two ScreenAtlas writers against one library, and keep the library idle while MCP reads, backup, migration, or restore runs.

### Destructive actions

- Duplicate removal deletes newer catalog rows and their managed PNG files. It cannot be undone.
- The desktop Delete button removes the catalog row and the managed PNG. It cannot be undone.
- The CLI `remove` command deletes catalog rows but keeps image files; reimporting creates a new row without the old metadata.

### MCP and harnesses

- The MCP server returns metadata only by default: no image paths and no image bytes. Starting it with `--allow-images` adds `get_screen_image`, which sends one screenshot's pixels to the connected client, capped at 16 MiB and verified against the catalog digest; use it only when the client is authorized to receive those images.
- The server supports rollback-journal catalogs only and refuses WAL mode or journal/WAL/shared-memory sidecars.
- The protocol was tested with the Python MCP SDK client, not every harness. The Hermes example is documentation, not a verified live connection.
- The workflow evaluation is a same-assistant self-evaluation on a synthetic catalog; independent agents and other harnesses remain unverified.

### Network and sharing

- LAN sharing is not implemented. The gallery and bridge bind loopback only.
- Core functionality makes no outbound network requests and has no telemetry.

## Compatibility and migration

- 0.1.0 writes schema version 2. Existing version 1 libraries stay readable without migration; run `python -m screenatlas migrate <library>` before editing, capture, or deduplication.
- The migration is transactional and retryable, preserves screenshot rows and image files, and is a no-op on version 2.
- There is no downgrade path. Keep a verified backup before migrating if an older release must remain usable.
- The full layout, schema, backup manifest, and compatibility policy are in [data-format.md](data-format.md).

## Verification

- The Python suite passes locally: 138 tests on macOS with Python 3.13, including gallery, capture, backup, MCP, and workflow checks.
- CI is configured to run the same suite on Linux, Windows, and macOS with Python 3.11 and 3.13, plus `cargo audit` for `desktop/src-tauri/Cargo.lock`. Check the repository's Actions tab for the result of a specific commit.
- The desktop frontend tests and production build pass, and `cargo check` passes for the Tauri shell.
- Not performed for this release: a live extension capture in Chromium, a live WebView2 capture, a live Hermes connection, and an independent-agent workflow evaluation. Treat browser and harness behavior as documentation-based until verified on the relevant machine.

## Security

The surfaces, fixed findings, accepted risks, and dependency audit are recorded in [security-review.md](security-review.md). The same-user trust boundary applies to the gallery, bridge token, settings, and library files.
