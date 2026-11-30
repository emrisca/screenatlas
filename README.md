# ScreenAtlas

A local-first, personal UI screenshot library with searchable metadata, an MCP server, and agent skills. See [PLAN.md](PLAN.md) for the roadmap.

Version 0.1.0 is the first alpha release; see the [release notes](docs/release-v0.1.md) and [CHANGELOG.md](CHANGELOG.md). The project is intended for screenshots and data you own or are authorized to use. The core design goal is to keep the library on your machine and avoid uploading screenshots by default.

## Install

Python 3.11 or later is required. From the repository root, install the package and its `screenatlas` command:

```sh
python -m pip install .
```

Add the optional extras when you need them: `python -m pip install ".[mcp,similarity]"` installs the MCP SDK and Pillow. The commands below also work without installing, as `python -m screenatlas ...` from the repository root.

## Initialize a local catalog

From the repository root, run:

```sh
python3 -m screenatlas init "path/to/existing-library-directory"
```

This creates `catalog.sqlite3` (schema version 2) in the existing directory. Running the command again leaves an existing version 1 or 2 ScreenAtlas catalog and its rows intact. The command does not create the directory, initialize over other databases, or follow a catalog symlink. Use it when no other program is modifying the catalog or library directory. If initialization is interrupted, an unpublished staging directory may remain; retries create their own staging directory and do not overwrite an existing catalog.

No screenshots are imported and nothing is uploaded.

## Migrate a version 1 catalog

Existing version 1 libraries remain usable without migration. To add the version 2 metadata, app, flow, tag and provenance tables, run `python3 -m screenatlas migrate "library-directory"` with no other program modifying the library. Migration is transactional and can be retried; it preserves screenshot rows and image files. Running it on a version 2 catalog is a no-op. The catalog schema, backup manifest, compatibility rules, and migration policy are documented in [docs/data-format.md](docs/data-format.md).

## Import local PNGs

Import one file with `python3 -m screenatlas import "library-directory" "image.png"`.
To import an explicitly selected folder, run:

```sh
python3 -m screenatlas import-folder "library-directory" "source-folder"
```

Folder import examines only that folder, recognizes `.png` regardless of case, and skips links, junctions, and non-file candidates. Other extensions and nested folders are not scanned. It reports each candidate as imported, duplicate, skipped, or failed, then prints totals; any failed file makes the command exit nonzero. Sources are left in place. Use the command when no other program is changing the source folder or library directory.

PNG is the only supported import format. New version 2 entries record PNG width, height, and type; version 1 imports continue without those fields. Duplicate imports leave existing metadata unchanged, including for older entries that lack dimensions. Each PNG is read into memory and validation checks its structure and compressed stream but is not a complete image decoder. An image published before a catalog write failure may remain in `screens`; retrying can reuse it.

## Edit or remove a catalog entry

For a version 2 library, use `python3 -m screenatlas edit "library-directory" ID --app "App" --flow "Flow" --tag "login" --tag "mobile"`. Options also include `--platform`, `--screen`, `--notes`, and `--source-url`. Omitted fields stay unchanged; `--clear-app`, `--clear-flow`, `--clear-platform`, `--clear-screen`, `--clear-notes`, and `--clear-source-url` clear individual values. Repeated `--tag` options replace the full tag set; `--clear-tags` removes all tags. App changes preserve the flow name and associate it with the new app. Source URL editing updates the earliest provenance record for that screenshot.

To change only tags, use `python3 -m screenatlas tag "library-directory" ID --tag "login" --tag "mobile"` to replace the set, or use `--clear-tags` to clear it. The `edit` tag options remain available.

`python3 -m screenatlas remove "library-directory" ID` removes the screenshot and its dependent catalog records, leaving image and source files in place. Reimporting the same PNG reuses the existing image file and creates a new catalog entry; its previous metadata is not restored. Metadata editing and removal require explicit migration of version 1 libraries. Use these commands when no other program is modifying the library.

## Remove duplicate captures

A repeated batch run can capture the same page more than once. `python3 -m screenatlas duplicates "library-directory"` groups screenshots that share one `source_url` and reports each group's `keep` ID (the oldest) and `remove` IDs. It only reports; add `--apply` to delete the newer catalog entries and their managed `screens/<sha256>.png` files. Screenshots with no source URL are never grouped. Review the report before applying, because the deleted images are not kept and the action cannot be undone. The desktop app's **Remove Duplicates** button runs the same comparison, then lists every affected source URL with its `keep` and `remove` IDs; after you confirm, the removed tiles disappear immediately and the catalog rows and files are deleted in batched statements in the background.

## Browse the catalog

Use `python3 -m screenatlas list "library-directory"`, `python3 -m screenatlas show "library-directory" ID`, or `python3 -m screenatlas search "library-directory" "text"`. Results are JSON ordered by screenshot ID. Search treats the text as a literal, case-insensitive substring of the screenshot path, app, flow, platform, screen, notes, tags, or provenance. Version 1 catalogs return their available base fields. These commands read catalog data only and do not open image files. Use them when no other program is modifying the library.

For token-based full-text search, use `python3 -m screenatlas search "library-directory" "checkout AND mobile" --fts`. This mode accepts SQLite FTS5 expressions, including quoted phrases, `AND`, `OR`, `NOT`, and prefix `*`; invalid expressions return an error. It indexes the same text fields using SQLite's default Unicode tokenizer, so results can differ from literal substring search. A temporary in-memory index is rebuilt on every query from the current catalog; no catalog upgrade or index files are needed. This requires a Python SQLite build with FTS5 and may use substantial time and memory for large libraries. V1 full-text searches cover its available path field.

Search also accepts `--app`, `--platform`, `--flow`, repeated `--tag`, and `--min-width`, `--max-width`, `--min-height`, `--max-height` filters. For example, `python3 -m screenatlas search "library-directory" --app "Example" --tag "login" --min-width 800` needs no text query. Filters combine with AND; every repeated tag must match. Names and tags match whole values case-insensitively, and dimension bounds are inclusive positive pixel values. Entries missing a requested field do not match, including v1 entries. Filters work with literal and `--fts` queries and preserve ID ordering.

Add `--explain` to include a `match_explanation` object in each search result. Literal searches identify matching fields; full-text searches report the FTS5 expression match against combined text without attributing it to individual fields. Filter-only results have a null query explanation. The object also lists the supplied filters, all of which the result satisfied. Without `--explain`, result JSON is unchanged.

## Set up a library and open the local gallery

For first-run setup, run `python -m screenatlas setup "path/to/library-directory"` (omit the path to be prompted). Setup explains that files stay local, checks read and write access, initializes a catalog only in a new or explicitly confirmed folder, and remembers the library path. It refuses a foreign or incompatible catalog and never moves or deletes existing files. The path is saved in the local application-config directory (`%APPDATA%\ScreenAtlas\settings.json` on Windows, `$XDG_CONFIG_HOME/screenatlas/settings.json` or `~/.config/screenatlas/settings.json` otherwise), or in the file named by `SCREENATLAS_SETTINGS`. That settings file contains only the library path; it is never stored in the library, so an unplugged drive cannot prevent startup. If the selected library is missing, commands report `library unavailable` and make no writes.

Run `python -m screenatlas serve` to open the gallery for the saved library, or pass a library path explicitly: `python -m screenatlas serve "library-directory" --port 8765`. The server binds to `127.0.0.1` only, rejects non-loopback `Host` headers, sends a restrictive Content-Security-Policy, and loads no external assets. It provides search (literal or FTS5), app/platform/flow/tag/dimension filters, screenshot detail, metadata and tag editing, and local folder import. Import results stream to the import page as each file finishes, followed by totals. Screenshot details include a browser-capture panel with the source URL, page title, capture time, and viewport or full-page mode when capture provenance exists. Images are served only from the managed `screens/<sha256>.png` files; catalog paths are never used as file paths. Version 1 catalogs can be browsed but not edited. LAN sharing is not implemented.

## Capture the current browser tab

Browser capture is an explicit, per-page action. Start the local bridge in a terminal:

```sh
python -m screenatlas capture
```

It serves only `127.0.0.1` (default port 8766), prints a token that is valid for that run, and refuses non-loopback `Host` headers. The bridge accepts only a PNG plus the page URL, title, and optional tags/notes, and saves the capture into the selected library. It makes no outbound network requests.

Load `browser-extension/` as an unpacked extension in a Chromium-based browser (`chrome://extensions` → Developer mode → Load unpacked). The popup shows the current tab and two buttons: **Capture viewport** and **Capture full page**. Each click captures that tab once; the extension does not store data, read cookies, passwords, history, tokens, or page storage, and does not navigate tabs you already have open. It fetches the run token from the loopback bridge and sends PNG bytes with an `X-ScreenAtlas-Meta` metadata header (or JSON); the bridge URL is visible in the popup and can be changed for a non-default port. Any program running as your user can also read that token, so the bridge is a same-user trust boundary.

When the desktop app runs the capture bridge, the **Batch URLs** tab in `+ Capture` can **Send to extension** to queue any number of `http://` or `https://` URLs on the bridge. Open the extension popup and click **Capture queue** to capture them in background tabs. Batch runs execute in the extension's background service worker (`background.js`), so closing the popup does not stop an active batch; the extension also acknowledges each URL to the bridge, so reopening the popup reconnects to the live run or offers **Resume (N left)** if interrupted. Queue, pre-flight dedupe (`/capture/check-urls`), and status endpoints require the run token, and the bridge answers CORS preflights only for browser-extension origins. The app stops the bridge when it exits, and it reports a port other than 8766 if the default is already in use.

**Collect from URLs** accepts any number of `http://` or `https://` addresses, one per line. By default, **Skip URLs already in library** checks `/capture/check-urls` first so exact source URLs already in the catalog are skipped before opening tabs. Remaining URLs run three workers at a time: each address gets its own background tab, which is captured (viewport or full page) and closed before the next starts, so only three tabs are ever open. A progress bar, `processed / total` counter, and log track the run, with a **Stop** button to end early. Existing tabs are never reused, navigated, or closed, and each capture records the entered URL plus the final loaded URL and page title when the page permits inspection. Pages that do not finish loading time out after 25 seconds and the remaining addresses continue.

## Headless batch collection (`collect`)

For public URLs that do not require an interactive login, `python -m screenatlas collect` captures URL lists directly over a temporary headless Chromium/Chrome/Brave/Edge DevTools session without starting the capture bridge or touching your interactive browser:

```sh
python -m screenatlas collect "library-directory" --file urls.txt --full-page --tag reference
```

- Accepts positional URLs, `--file` (or `--file -`), or `--stdin-json` with `--json` NDJSON progress output; supports `--concurrency` (default 4, max 10), `--width` (1440), `--height` (900), `--scale` (2), `--browser`, `--refresh`, and `--parent-pid`.
- Skips exact source URLs already present in `provenance` unless `--refresh` is passed.
- Falls back to `DOMContentLoaded` (`8s` grace) when a page stalls the full `load` event, retries timed-out URLs once sequentially with a `35s` timeout, and rejects common anti-bot challenge interstitials (Cloudflare, Vercel Security Checkpoint, DDoS-Guard) instead of importing them so they can be retried via **Send to extension**.
- Runs the headless browser in its own process group with a temporary `screenatlas-cdp-*` profile, cleans up child processes and temp folders on exit or `SIGTERM`/`SIGINT`, and sweeps abandoned `screenatlas-cdp-*` folders from dead runs on startup.

Captures are saved as managed `screens/<sha256>.png` files. A new capture records the source URL and UTC capture time in the catalog's provenance row, plus a note with the page title and the captured pixel size (`viewport` or `full page`); the existing title-free columns are reused rather than changing the catalog schema. Your tags and notes go to the normal metadata fields. Page metadata the browser exposes (Open Graph or application site name, `<meta name="description">`, keywords, generator, and the page title) fills only the fields you left blank: app (site name, or the host as a fallback), screen (page title), platform (`Web`), notes (description), and tags (keywords plus generator). Your own tags and notes always win, and metadata text is whitespace-collapsed and length-capped. A byte-identical capture reports the existing screenshot ID and adds nothing. Version 1 catalogs are refused with a message to run `migrate`.

Chrome blocks capture of some pages (`chrome://`, the Web Store, the PDF viewer, and tabs where another debugger is attached); the popup shows the browser's error and saves nothing. Full-page capture uses Chrome's debugging protocol, briefly shows a browser banner, and is limited to 16,000 pixels per side; larger pages must be captured by viewport. Very tall pages can show fixed or sticky elements only once and can omit content that was never scrolled into view, so inspect the saved image before citing it.

## Back up and verify a library

Run `python -m screenatlas backup "library-directory" "new-or-empty-backup-folder"`. The destination must be outside the library and must be new or empty. The command copies the catalog through SQLite's backup API, copies each managed PNG only after checking its SHA-256 against the catalog, writes a manifest, and then verifies the copy. Use `python -m screenatlas verify-backup "backup-folder"` to re-check the catalog hash and every image later. A mismatch is reported as an error. Backups are ordinary local folders; nothing is uploaded.

To restore, run `python -m screenatlas restore-backup "backup-folder" "new-or-empty-library-folder"`. The whole backup is verified before anything is written, every byte is re-hashed while copying, and the destination must be outside the backup and new or empty, so an existing library is never overwritten. The restored folder is an ordinary library: it contains the catalog and managed PNGs but not the backup manifest. If a copy fails partway, the files created by that attempt are removed. Keep the restored library unchanged until the command finishes.

## Optional visual similarity

Install the optional image decoder separately with `python3 -m pip install "Pillow>=9.1"`, then run `python3 -m screenatlas similar "library-directory" ID --limit 10`. The command runs locally, reads managed PNGs, and returns JSON ordered by 64-bit difference-hash distance (lower is more similar), then screenshot ID. It excludes the reference and accepts limits from 1 to 100. This simple grayscale hash measures visual structure, not semantic similarity; different flat colors may tie. It scans all entries on every run and fails clearly if an image is missing, corrupt, linked, or outside the app's managed `screens/<sha256>.png` naming convention. No index is stored. Use it when no other program is changing the library directory.

To reproduce the synthetic search baseline, run `py -3.12 -B -m benchmarks.search_baseline` from the repository root. It checks expected results and reports timings for literal, full-text, and filtered searches using temporary local catalogs.

## Project status

Version 0.1.0 is an alpha release. The catalog, CLI, search, local gallery, browser capture, backup/restore, MCP server, skills, and desktop shell are implemented. Known limitations are listed in [docs/release-v0.1.md](docs/release-v0.1.md); remaining work is tracked in [PLAN.md](PLAN.md); the on-disk formats are documented in [docs/data-format.md](docs/data-format.md).

## Optional local MCP server

Install the optional Python SDK in the Python environment used to run the server: `python -m pip install "mcp>=1.30,<2"`. Start it from an MCP client as `python -m screenatlas.mcp_server "library-directory"`, with the repository available on that Python environment's module path. Each process serves only that explicitly supplied library over stdio. The read-only `search_screens` and `get_screen` tools return catalog metadata without image bytes or image paths. `search_screens` performs literal case-insensitive matching and defaults to 20 results, with a maximum of 100. Both v1 and v2 catalogs are supported. Keep the library unchanged by other programs while serving it. A client receiving metadata cannot infer that it can see the screenshot pixels.

Image access is a separate opt-in: start the server with `--allow-images` to add `get_screen_image`, which returns one screenshot's pixels as MCP image content. The tool only serves PNG, JPEG, or WebP files below the bound library, refuses paths outside it, verifies the bytes against the catalog's SHA-256, and refuses files over 16 MiB. Without the flag the tool is not registered and the server stays metadata-only.

### Connecting an agent harness

ScreenAtlas uses standard local MCP stdio, rather than depending on one agent harness. For a harness that can launch a local stdio MCP server, map these values to that harness's own configuration format:

| Setting | Value |
| --- | --- |
| Command | Absolute path to the Python interpreter with the optional MCP SDK installed |
| Arguments | `-B`, `-m`, `screenatlas.mcp_server`, then the absolute path to the existing library; append `--allow-images` only if the client should receive screenshot pixels |
| Environment | Set `PYTHONPATH` to the absolute checkout directory containing the `screenatlas` package, unless that package is already installed in the interpreter environment |

Use paths accessible to the machine running the harness. Consult that harness's documentation for how to enter these settings; ScreenAtlas does not change harness configuration. Harnesses without local MCP stdio support cannot use this server directly. The protocol connection has been tested with the Python MCP SDK client, not every harness.

A portable workflow is to discover the tools, search for references, select screenshot IDs, and compare the returned metadata. The current tools do not provide image paths or bytes, so metadata alone does not give a model access to pixels. Image inspection requires a separate image-capable route supported by the client and explicitly used by the user; do not describe pixels as observed unless they were actually supplied.

Repository-local workflow guides cover [reference search](skills/screenatlas-reference-search/SKILL.md), [pattern comparison](skills/screenatlas-pattern-comparison/SKILL.md), and [design critique](skills/screenatlas-design-critique/SKILL.md). They are portable instructions and are not installed into any harness automatically. As a plain prompt alternative, ask: “Search my connected ScreenAtlas catalog for checkout references, cite the returned screenshot IDs, and distinguish catalog metadata from anything visually observed. If I have not supplied viewable images mapped to IDs, stop at metadata and say so.”

See the [MCP tool contract and example workflow](docs/mcp-workflow.md) for schemas, result fields, limits, errors, and a copyable prompt for [manually supplying an ID-labeled image](docs/mcp-workflow.md#manually-supply-an-image) when the harness supports it.

`list_facets` lists distinct app, flow, platform and tag values used by catalog entries, sorted case-insensitively with a deterministic tie-break. `compare_metadata` returns metadata in ID order for 2 to 20 distinct positive IDs; unknown or repeated IDs are errors. Version 1 catalogs have empty facets and comparisons return their available base fields. Neither tool returns image paths or bytes. When `--allow-images` is set, `get_screen_image` takes one positive ID and returns the image itself; the harness then receives the pixels and may describe them.

### Example: Hermes

This is an example entry in `~/.hermes/config.yaml`; replace **all three** placeholder paths with absolute paths on the machine running Hermes. The interpreter must have the optional MCP SDK installed, the checkout path must contain `screenatlas`, and the library must already exist. Nothing is configured automatically. The structure follows the [Hermes MCP configuration guide](https://github.com/NousResearch/hermes-agent/blob/main/website/docs/user-guide/features/mcp.md). A live Hermes connection has not been verified.

```yaml
mcp_servers:
  screenatlas:
    command: 'C:/REPLACE/python/python.exe'
    args: ['-B', '-m', 'screenatlas.mcp_server', 'C:/REPLACE/library']
    env:
      PYTHONPATH: 'C:/REPLACE/screenatlas-checkout'
```

The server resolves links above the selected library folder (macOS routes temporary paths through `/var`), rejects a link or reparse point at the selected folder itself or at the catalog, and verifies the opened catalog's identity before reading a fresh in-memory snapshot for each request. It supports app-created v1 and v2 catalogs in rollback-journal mode, with completed edits between requests. WAL-mode catalogs and any journal, WAL, or shared-memory sidecar are rejected; close other programs and resolve the catalog's journal state before starting or querying. Python 3.11 or later with SQLite deserialization support is required. Snapshot memory use grows with catalog size. Detected concurrent modification is rejected, but arbitrary in-place filesystem mutation cannot be ruled out: keep the library stable while a request runs. Restart the server after deliberately replacing the library or catalog.

## Desktop app (Tauri + React)

An optional thin desktop shell lives in `desktop/` (Tauri v2 + React + TypeScript). It spawns `python -m screenatlas serve` and `capture` over `127.0.0.1` without duplicating catalog, import, or MCP logic, and adds:

- Native folder pickers for opening or initializing a local library (including external drives) and importing PNG folders.
- Search, FTS5 expression mode, facet filters, metadata editing, and side-by-side comparison.
- A **+ Capture** drawer with two tabs: **Built-in Window** (`Open URL`, `Capture Viewport`, and `Capture Full Page` via WebView2 on Windows) and **Batch URLs**.
- **Batch URLs** supports both **Collect headless** (runs `python -m screenatlas collect` in the background without starting the bridge, with **Re-capture existing**, **Stop headless**, live progress, an expandable per-URL `FAIL` / `SKIP` / `DUP` log, and **Load failed** to push failed/challenge URLs back into the box) and **Send to extension** (hands the list to the Chrome extension through the capture bridge for logged-in or anti-bot-protected pages). If `127.0.0.1:8766` is already taken, the app picks a free loopback port and shows it next to the bridge state; enter that port in the extension popup's Bridge field.
- Exiting the desktop app terminates its child gallery server, capture bridge, and any active headless collector process group cleanly.
- **Remove Duplicates** in the top bar deletes newer screenshots that share one source URL (the oldest is kept) after confirmation; the grid updates instantly and cleanup finishes in the background without reloading the other thumbnails. The selected screenshot's **Delete** button removes the catalog entry and its managed PNG file. Neither can be undone.

```sh
cd desktop
npm install
npm run tauri dev
```

Milestones and acceptance criteria are tracked in `PLAN.md`.

## Security review

The Milestone 7 privacy and security review records the reviewed surfaces, fixed findings, accepted risks, and the dependency audit in [docs/security-review.md](docs/security-review.md).

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for development setup, the checks to run, documentation rules, and the release process. Use the issue templates for bug reports and feature requests, and report security problems privately.

## License

MIT; see [LICENSE](LICENSE). Screenshots and metadata you import are your own data and are not part of this repository or its license.
