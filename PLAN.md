# ScreenAtlas — Project Plan

A local-first design-reference library for your own screenshots and metadata, exposed to AI agents through MCP and guided by reusable skills. The project is inspired by the workflow of searchable interface-reference products; it will use only data you own or are authorized to use.

## Goals

- Keep screenshot files, metadata, and search index on the user's machine by default.
- Make UI references easy to catalog, search, inspect, and compare.
- Expose the library through a small, well-described standards-based MCP server for compatible agent harnesses, without relying on any one harness.
- Provide skills that guide agents through reference discovery, pattern analysis, and evidence-based design critique.
- Make setup and backups understandable; never silently upload private screenshots.

## Non-goals for the first release

- A hosted multi-user service or commercial screenshot catalog.
- Scraping third-party design libraries or bypassing access controls.
- Automatic UI generation or pixel-perfect Figma export.
- Requiring a cloud account or paid API for core local search.

## Proposed architecture

1. **Local library** — user-selected root directory, which may be on an external drive, containing original images and a SQLite catalog. Keep binaries out of Git by default. The app must explain that the drive needs to be mounted to use the library and handle a missing drive without damaging data.
2. **Setup flow** — first-run wizard to create a library or open an existing one, choose a folder (including external storage), validate write/read access, initialize the catalog, and explain backup and privacy behavior. Persist only the selected library path in app settings; allow changing it later without silently moving files.
3. **Ingestion** — import images from a folder; capture dimensions, file type, hash, and optional user-entered app/platform/screen/flow/tags/notes/source URL. Never infer sensitive metadata without user review.
4. **Search** — first ship SQLite full-text search plus filters and deterministic ranking. Add optional local visual embeddings later behind a pluggable interface.
5. **Local interface** — local-only browser UI for a searchable screenshot gallery, detail/edit view, import, and collection browsing. Serve on loopback only by default; make no cloud account or upload required.
6. **Browser capture** — user-initiated capture of a page from a browser session the user has already signed into, via an explicit local browser integration. Capture the rendered viewport or full page and save it into the selected library with URL, title, timestamp, and optional notes. Do not collect passwords, cookies, tokens, or browser storage; do not bypass site access controls. Make the scope visible and require the user to trigger each capture.
7. **MCP server** — a local stdio server for compatible MCP clients, with read-only tools for searching, details, facets, and metadata comparison. The current tools return metadata without image paths or bytes; future image access needs a separately designed, explicit route.
8. **Agent skills** — portable skill instructions for searching, inspecting, citing selected references, and synthesizing patterns without claiming a screenshot proves more than it shows.
9. **Model-assisted workflow** — a compatible harness discovers the library tools, searches with the user's design intent, and receives metadata with screenshot IDs. It can inspect image pixels only if a separate supported image-delivery route is available and explicitly used; the current MCP server supplies neither paths nor image bytes. Skills guide repeatable analysis without implying the model has seen pixels.
10. **Harness integrations** — document generic local MCP stdio launch settings and portable workflows, with Hermes as one example. Other harnesses need compatible stdio and their own configuration format; do not change their settings automatically or claim untested compatibility.

## Milestones

### 0. Project foundation
- [x] Create public repository and local project directory.
- [x] Document scope, architecture, milestones, privacy, and acceptance criteria.
- [x] Choose packaging and supported Python version; add `pyproject.toml`. (setuptools, Python 3.11+, `screenatlas` command.)
- [x] Add a contribution guide and issue templates. (`CONTRIBUTING.md` and `.github/ISSUE_TEMPLATE/`; MIT license added in `LICENSE`.)

### 1. Catalog and ingestion
- [x] Define SQLite schema and migrations for screenshots, apps, flows, tags, and provenance.
- [x] Implement safe directory import with supported image formats, duplicate detection by SHA-256, and clear errors. (PNG only; nonrecursive.)
- [x] Implement metadata editing and deletion without deleting originals by default.
- [x] Add CLI commands for initialize, import, list, show, tag, and search.
- [x] Test paths with spaces, duplicate files, corrupt images, and large folders.

### 2. Search and preview
- [x] Implement FTS search across user-provided metadata and notes.
- [x] Add filters for app, platform, flow, tags, and dimensions.
- [x] Return stable result ordering and explain why each result matched.
- [x] Add optional local visual similarity as a separately installable feature only after baseline benchmarks.

### 3. MCP server
- [x] Implement stdio MCP server and JSON-schema tool definitions.
- [x] Add read-only tools first: search, get details, list facets, compare metadata.
- [x] Validate all requested IDs and paths against the configured library root. (MCP snapshot assumes no concurrent in-place mutation.)
- [x] Avoid arbitrary filesystem access; make write operations opt-in and narrowly scoped. (MCP is read-only.)
- [x] Add tool-level tests and generic stdio launch guidance, including a documented Hermes configuration example.
- [x] Add an opt-in image tool: `--allow-images` registers `get_screen_image`, which keeps paths inside the bound library, verifies the catalog digest, and caps files at 16 MiB. The default server stays metadata-only.

### 4. Skills and model workflows
- [x] Create skills for reference search, pattern comparison, and design critique, with explicit prompts/examples showing how an MCP-capable model uses the tools.
- [x] Document the end-to-end path: user asks → model searches → user/model selects references → client supplies viewable screenshots → model analyzes → response cites catalog-scoped reference IDs. (Image delivery is external to the current server.)
- [x] Define MCP tool schemas, result fields, pagination, errors, and image/path behavior in user-facing docs.
- [x] Require agents to cite local reference IDs/metadata in conclusions and distinguish observations from inferences. (This is guidance, not enforcement of model behavior.)
- [x] State client/model limitations clearly and document a user-initiated, ID-labeled manual image-input route where supported and approved. (No automatic image delivery; other harnesses remain unverified.)
- [x] Test skills with representative queries and a small synthetic fixture set. (Same-assistant self-evaluation; independent-agent and cross-harness behavior unverified.)

### 5. Setup and interface
- [x] Build a first-run setup wizard to create/open a library, select its location (including an external drive), check access, and explain local storage. (CLI wizard; non-empty folders and missing folders require explicit confirmation.)
- [x] Store the selected library path in app settings; support switching libraries without silently moving or deleting data. (Only the path is stored, in a local settings file outside the library.)
- [x] Handle disconnected external drives gracefully and never initialize over an existing library without explicit confirmation. (A missing library is reported before any write.)
- [x] Build a local browser gallery with search, filters, screenshot detail, metadata editing, and import progress. (Gallery, search, filters, detail, edit, capture provenance, and per-file import results are implemented; import results stream to the page as each file finishes.)
- [x] Bind the UI to loopback by default; document any future LAN sharing as an explicit opt-in with security warnings. (127.0.0.1 only; no LAN option yet.)
- [x] Add backup/export and restore checks. (Manifest-based backup, verify command, and restore into a new or empty library; unmanaged image paths and mismatched catalogs are rejected.)

### 6. Browser capture
- [x] Design an explicit opt-in integration with the user's existing browser; prefer a small extension or other user-controlled bridge over reading browser profile files. (Unpacked MV3 extension plus a loopback bridge; no browser profile files are read.)
- [x] Let the user capture the current tab's viewport or full page and save the rendered screenshot to the configured library. (Viewport uses Chrome's visible-tab capture; full page uses the debugging protocol, capped at 16,000 px per side. The extension can also collect any number of user-supplied http/https URLs, three background tabs at a time.)
- [x] Save capture provenance (URL, title, time, viewport dimensions) and let the user add tags/notes. (URL and UTC time go in the provenance row; title and captured pixel dimensions go in its note because the schema has no columns for them; notes/tags use existing metadata fields.)
- [x] Do not read/export cookies, credentials, tokens, or browser storage; do not navigate around access controls. (Permissions are activeTab, debugger, and loopback host access only; no content scripts or stored data.)
- [x] Handle unsupported pages, blocked captures, and browser disconnects with clear errors; never claim a partial capture is complete. (Browser errors and bridge failures are shown in the popup; the server rejects malformed, incomplete, oversized, unpaired, or v1-catalog captures without writing. Fixed or lazy full-page content can still be missing from an otherwise valid image, which the docs state.)

### 7. Release readiness
- [x] Add privacy/security review, dependency audit, and cross-platform CI. (Review and accepted risks in `docs/security-review.md`; GitHub Actions runs the suite on Linux, Windows, and macOS with Python 3.11 and 3.13.)
- [x] Publish a v0.1 release with limitations, data format, and migration policy. (`docs/release-v0.1.md`, `docs/data-format.md`, and `CHANGELOG.md`; the `v*` tag workflow builds the sdist and wheel and creates the GitHub release.)

### 8. Desktop shell (Tauri + React)
- [x] Scaffold a thin Tauri v2 + React desktop app in `desktop/` that wraps `python -m screenatlas serve` and `capture` over loopback without duplicating catalog, import, or MCP logic.
- [x] Add native folder pickers for opening/creating a library and importing PNG folders, plus search, facet filters, metadata editing, and side-by-side comparison.
- [x] Add an in-app **Capture URL** window (WebView2 on Windows) for user-triggered viewport and full-page captures without needing the browser extension.
- [ ] Package standalone desktop installers with a bundled Python runtime (post-v0.1).

## Initial acceptance criteria

- A user can initialize a library and import a folder of screenshots without uploading them.
- Search finds expected screenshots by app, tags, flow, and notes, with deterministic results.
- A compatible MCP client can discover and call the read-only tools over stdio; support varies by harness and has not been verified for every client.
- Every returned screenshot is identified by a stable ID and its path is constrained to the configured library.
- Tests cover duplicate detection, invalid files, path traversal attempts, and empty libraries.
- Documentation explains exactly what remains local and what (if anything) leaves the machine.

## Privacy and safety principles

- Local-first; no telemetry or network calls in core functionality.
- No screenshots or personal metadata committed to the public repository.
- `.gitignore` excludes local databases, imported image collections, caches, and secrets.
- Treat source URLs and notes as user data; do not publish them by default.
- MCP tools should be read-only by default and expose only the configured library.
- Any future remote inference or sync must be explicit, documented, and opt-in.

## Remaining open decisions

- Whether visual embeddings run via a local model, remain an optional plugin, or stay deferred. The shipped `similar` command is a 64-bit difference hash, not an embedding index.
- Which metadata fields later versions require versus keep optional.

Resolved choices (setuptools, Python 3.11+, a local browser gallery, and the MIT license) are recorded in `pyproject.toml`, `LICENSE`, and [docs/data-format.md](docs/data-format.md).

## After v0.1

- Package standalone desktop installers with a bundled Python runtime (Milestone 8).
- Extend the opt-in image route (no thumbnailing, multi-image responses, or client-specific negotiation yet); the default server still returns metadata only.
- Consider opt-in LAN sharing with security warnings; loopback only today.
- Evaluate semantic visual embeddings behind a pluggable interface.
- Exercise the browser extension and desktop shell in a live session and record the result, replacing the documentation-based claims.
- Verify the Hermes connection and at least one other MCP harness.
