# Changelog

All notable changes to ScreenAtlas are recorded here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- Opt-in MCP image delivery: starting the server with `--allow-images` registers `get_screen_image`, which returns one screenshot's PNG, JPEG, or WebP pixels as MCP image content. Paths stay confined to the bound library, bytes are checked against the catalog SHA-256, and files over 16 MiB are refused. The default server still returns metadata only.
- Zero-dependency headless batch collector (`screenatlas collect` CLI and `Collect headless` in the desktop **Batch URLs** drawer): runs concurrent CDP captures in an isolated temporary Chromium/Chrome/Brave/Edge profile without touching the interactive browser or starting the capture bridge.
- Pre-flight exact-URL dedupe endpoint (`POST /capture/check-urls`) and matching toggles in the extension (`Skip URLs already in library`) and desktop drawer (`Re-capture existing`).
- Binary `image/png` upload support on `POST /capture` (`X-ScreenAtlas-Meta` header), avoiding base64 JSON inflation during browser captures.
- Expandable per-URL batch log (`FAIL`, `SKIP`, `DUP` with IDs and reasons) plus a **Load failed** button in the desktop capture drawer so failed or challenge-blocked URLs can be handed straight to **Send to extension**.

### Changed

- Extension batch collection (`browser-extension/` v0.2.0) now runs in an MV3 `background.js` service worker (`3` concurrent workers, `25s` load timeout) so closing the popup does not stop a running batch, and uploads PNG bytes directly.
- Headless batch collection falls back after `DOMContentLoaded` (`8s` grace) when `Page.loadEventFired` stalls, retries timed-out URLs once sequentially (`35s` timeout), and rejects Cloudflare/Vercel/DDoS-Guard challenge interstitials instead of saving them into the catalog.

### Fixed

- Headless batch runs now report `"Timed out"` instead of blank strings for empty `TimeoutError` exceptions, isolate the browser in its own process group with `--parent-pid` / `SIGTERM` / `atexit` cleanup, sweep abandoned `screenatlas-cdp-*` temp directories on startup, and tear down child servers cleanly when the desktop app exits.

## [0.1.0] - 2026-11-30

First alpha release. Intended for local, personal screenshot libraries and data you are authorized to use.

### Added

- Local SQLite catalog with versioned schema, canonical validation, and a version 1 to version 2 migration.
- CLI commands: `init`, `migrate`, `setup`, `import`, `import-folder`, `edit`, `tag`, `remove`, `duplicates`, `list`, `show`, `search`, `similar`, `serve`, `capture`, `backup`, `verify-backup`, and `restore-backup`.
- Literal and FTS5 search with app, platform, flow, tag, and dimension filters, deterministic ID ordering, and optional `--explain` match details.
- Loopback-only browser gallery with search, filters, detail and edit pages, streamed folder import, and capture provenance.
- Browser capture: an unpacked MV3 extension plus a loopback bridge, with viewport and full-page capture, per-page user action, and no browser storage access.
- URL collection and batch capture: any number of `http://` or `https://` URLs, three background tabs at a time, queued on the bridge so a closed popup can resume the remaining URLs after a reopen.
- Verified backup, verification, and restore using a manifest and SHA-256 checks for the catalog and every managed PNG.
- Optional read-only MCP server over stdio with `search_screens`, `get_screen`, `list_facets`, and `compare_metadata`; it returns metadata and never image paths or bytes.
- Portable workflow skills for reference search, pattern comparison, and design critique, with an explicitly documented metadata-only boundary.
- Optional Tauri v2 + React desktop shell: native folder pickers, search and filters, editing, comparison, in-app URL capture on Windows (WebView2), batch capture handoff, duplicate review, and instant deletion.
- Browser/desktop duplicate cleanup: source URLs are grouped in SQLite and dependent rows are deleted in set-based statements, then managed files are removed.
- Documentation for scope, security review, MCP contracts, the synthetic workflow evaluation, and the data format and migration policy.
- Contribution guide and issue templates.
- CI matrix for Python 3.11 and 3.13 on Linux, Windows, and macOS, plus a Rust dependency audit.
- Tag-driven release workflow that builds the sdist and wheel and attaches them to a GitHub release.

### Changed

- Removing a screenshot or duplicate in the desktop app updates the grid immediately and finishes catalog and file cleanup in the background, without reloading the other thumbnails.
- Duplicate detection groups repeated source URLs inside SQLite instead of grouping every capture in Python.
- Browser and desktop capture record page title and captured pixel dimensions in the provenance note, because the catalog schema has no columns for them.
- The capture bridge reports a free loopback port when the default is occupied, and stops itself when the desktop app exits.

### Fixed

- The MCP server refused every library under a macOS temporary path because `/var` is a system symlink. It now resolves links above the selected root and still refuses a link or reparse point at the selected root itself or at the catalog.
- The import race test checked the wrong argument and never exercised the occupied-destination path; the test now simulates another writer taking the managed image path.

### Security

- Loopback servers validate the `Host` header and send restrictive security headers; the gallery rejects cross-site form posts.
- The extension requests only `activeTab`, `debugger`, and `http://127.0.0.1/*`, with no content scripts, service worker, or stored data.
- Core functionality makes no outbound network requests. The accepted risks and verification gaps are recorded in [docs/security-review.md](docs/security-review.md).
