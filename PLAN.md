# ScreenAtlas — Project Plan

A local-first design-reference library for your own screenshots and metadata, exposed to AI agents through MCP and guided by reusable skills. The project is inspired by the workflow of searchable interface-reference products; it will use only data you own or are authorized to use.

## Goals

- Keep screenshot files, metadata, and search index on the user's machine by default.
- Make UI references easy to catalog, search, inspect, and compare.
- Expose the library through a small, well-described MCP server.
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
7. **MCP server** — Python server using stdio transport, with tools such as `search_screens`, `get_screen`, `list_apps`, `list_flows`, and `compare_screens`. Return metadata and paths resolved within the selected library root; do not copy or expose image bytes unnecessarily.
8. **Agent skills** — portable skill instructions for searching, inspecting, citing selected references, and synthesizing patterns without claiming a screenshot proves more than it shows.
9. **Model-assisted workflow** — an MCP-capable model discovers the library tools, searches with the user's design intent, receives relevant metadata and local screenshot references, inspects the selected screenshots when the client supports image viewing, then compares patterns and reports conclusions with reference IDs. Skills provide the repeatable workflow and constraints; the MCP server provides the data/actions. The interface must explain that image visibility depends on the connected model/client and never imply the model can see a file it only received as a path.
10. **Hermes integration** — document the local MCP config and skill installation/use; do not modify a user's Hermes configuration automatically.

## Milestones

### 0. Project foundation
- [x] Create public repository and local project directory.
- [x] Document scope, architecture, milestones, privacy, and acceptance criteria.
- [ ] Choose packaging and supported Python version; add `pyproject.toml`.
- [ ] Add license, contribution guide, and issue templates.

### 1. Catalog and ingestion
- [ ] Define SQLite schema and migrations for screenshots, apps, flows, tags, and provenance.
- [ ] Implement safe directory import with supported image formats, duplicate detection by SHA-256, and clear errors.
- [ ] Implement metadata editing and deletion without deleting originals by default.
- [ ] Add CLI commands for initialize, import, list, show, tag, and search.
- [ ] Test paths with spaces, duplicate files, corrupt images, and large folders.

### 2. Search and preview
- [ ] Implement FTS search across user-provided metadata and notes.
- [ ] Add filters for app, platform, flow, tags, and dimensions.
- [ ] Return stable result ordering and explain why each result matched.
- [ ] Add optional local visual similarity as a separately installable feature only after baseline benchmarks.

### 3. MCP server
- [ ] Implement stdio MCP server and JSON-schema tool definitions.
- [ ] Add read-only tools first: search, get details, list facets, compare metadata.
- [ ] Validate all requested IDs and paths against the configured library root.
- [ ] Avoid arbitrary filesystem access; make write operations opt-in and narrowly scoped.
- [ ] Add tool-level tests and a documented Hermes configuration example.

### 4. Skills and model workflows
- [ ] Create skills for reference search, pattern comparison, and design critique, with explicit prompts/examples showing how an MCP-capable model uses the tools.
- [ ] Document the end-to-end path: user asks → model searches → user/model selects references → client supplies viewable screenshots → model analyzes → response cites stable reference IDs.
- [ ] Define MCP tool schemas, result fields, pagination, errors, and image/path behavior in user-facing docs.
- [ ] Require agents to cite local reference IDs/metadata in conclusions and distinguish observations from inferences.
- [ ] State client/model limitations clearly: local paths alone do not guarantee the model can inspect image pixels; provide an image-capable route only where supported and approved.
- [ ] Test skills with representative queries and a small synthetic fixture set.

### 5. Setup and interface
- [ ] Build a first-run setup wizard to create/open a library, select its location (including an external drive), check access, and explain local storage.
- [ ] Store the selected library path in app settings; support switching libraries without silently moving or deleting data.
- [ ] Handle disconnected external drives gracefully and never initialize over an existing library without explicit confirmation.
- [ ] Build a local browser gallery with search, filters, screenshot detail, metadata editing, and import progress.
- [ ] Bind the UI to loopback by default; document any future LAN sharing as an explicit opt-in with security warnings.
- [ ] Add backup/export and restore checks.

### 6. Browser capture
- [ ] Design an explicit opt-in integration with the user's existing browser; prefer a small extension or other user-controlled bridge over reading browser profile files.
- [ ] Let the user capture the current tab's viewport or full page and save the rendered screenshot to the configured library.
- [ ] Save capture provenance (URL, title, time, viewport dimensions) and let the user add tags/notes.
- [ ] Do not read/export cookies, credentials, tokens, or browser storage; do not navigate around access controls.
- [ ] Handle unsupported pages, blocked captures, and browser disconnects with clear errors; never claim a partial capture is complete.

### 7. Release readiness
- [ ] Add privacy/security review, dependency audit, and cross-platform CI.
- [ ] Publish a v0.1 release with limitations, data format, and migration policy.

## Initial acceptance criteria

- A user can initialize a library and import a folder of screenshots without uploading them.
- Search finds expected screenshots by app, tags, flow, and notes, with deterministic results.
- MCP client can discover and call the read-only tools over stdio.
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

## Open decisions

- Python version floor and packaging tool.
- Whether the first UI is CLI-only or includes a local browser gallery.
- Whether visual embeddings run via a local model, remain an optional plugin, or are deferred.
- Which metadata fields are required versus optional.
- License choice for code and separate policy for user-contributed sample data.

## Suggested first implementation slice

Build the SQLite schema, safe image-folder importer, CLI search, and tests before adding MCP. Then wrap the stable read-only search APIs as MCP tools. This keeps the MCP layer thin and makes core behavior useful without an agent.
