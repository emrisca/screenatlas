# Contributing to ScreenAtlas

ScreenAtlas is a local-first screenshot library with search, a loopback gallery, browser capture, an optional MCP server, and an optional desktop shell. Contributions are welcome: bug reports, documentation fixes, tests, and focused features.

## Before you start

- Open an issue with one of the templates for anything larger than a typo or a one-line fix. Describe the behavior you want and why.
- Never include private screenshots, real library databases, personal URLs, notes, or tags in an issue, commit, or pull request. Reduce examples to a synthetic catalog.
- Report security problems privately to the maintainer through the repository host instead of a public issue. Include the affected surface (gallery, capture bridge, MCP server, extension, desktop), the impact, and a minimal reproduction.
- Do not add dependencies to the core package. The core uses the Python standard library only; `mcp` and `Pillow` are optional extras.

## Development setup

Python 3.11 or newer is required.

```sh
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
python -m pip install -e ".[mcp,similarity]"
```

To work on the desktop shell, install Node 23.6 or newer (verified with Node 23.9; the test script relies on unflagged TypeScript stripping) and the Rust toolchain:

```sh
cd desktop
npm install
```

## Checks

Run the checks that cover your change. Do not skip, weaken, or delete a failing test to make a check pass.

```sh
# Python suite (from the repository root)
python -B -m unittest discover -s tests -t . -v

# Focused modules while iterating
python -B -m unittest tests.test_gallery tests.test_capture tests.test_metadata

# Desktop
cd desktop && npm test && npm run build
cd desktop/src-tauri && cargo check
```

The suite creates temporary libraries and loopback servers. It does not need a real browser, WebView2, or a private library. The browser extension and desktop shell have no automated live-browser coverage, so say what you exercised manually and on which platform.

## Code expectations

- Keep the library local-first. Core functionality must make no outbound network requests and must not upload screenshots, metadata, or settings.
- Loopback servers bind `127.0.0.1`, validate the `Host` header, and never use catalog paths as filesystem paths. Images are read only through the managed `screens/<sha256>.png` convention.
- Do not widen browser-extension permissions. The manifest intentionally requests only `activeTab`, `debugger`, and `http://127.0.0.1/*`, with no content scripts or persistent stored data (`background.js` handles user-triggered batches only).
- Treat capture tokens, settings, and provenance as user data. Do not log them.
- Keep the desktop shell thin: it may call the Python CLI and loopback APIs, but catalog, import, and MCP logic stay in `screenatlas/`.
- A schema change must increment `PRAGMA user_version`, add a migration and tests, and update [docs/data-format.md](docs/data-format.md) and the changelog. Never rewrite an existing catalog in place without an explicit, documented migration.
- Destructive operations must be explicit. Catalog removal keeps image files; duplicate removal deletes managed files only after confirmation.

## Documentation

- User-visible behavior belongs in `README.md`; roadmap state belongs in `PLAN.md`.
- Data layout, schema versions, and migration policy belong in [docs/data-format.md](docs/data-format.md).
- Record every release in `CHANGELOG.md` and add curated notes in `docs/release-vX.Y.md`, including limitations that are still true.
- Describe commands, limits, and error behavior exactly as implemented. Do not claim a platform, browser, or harness was verified unless it was.

## Commits and pull requests

- Keep one topic per pull request. Include tests for behavior changes and update the docs in the same change.
- Do not commit generated output: `.venv/`, `node_modules/`, `dist/`, `build/`, `target/`, `__pycache__/`, catalogs, or `screens/`.
- Write the commit subject in the imperative mood and explain why the change was made, not only which files changed.
- A pull request should state what was tested, on which operating system, and anything that was not tested.

## Release process

1. Set the same version in `pyproject.toml`, `browser-extension/manifest.json`, `desktop/package.json`, `desktop/src-tauri/Cargo.toml`, and `desktop/src-tauri/tauri.conf.json`.
2. Update `CHANGELOG.md` and add or revise `docs/release-vX.Y.md`, including current limitations and the data-format/migration state.
3. Confirm the CI matrix passes: Python 3.11 and 3.13 on Linux, Windows, and macOS, plus the Rust dependency audit.
4. Tag the release as `vX.Y.Z` and push the tag. `.github/workflows/release.yml` builds the sdist and wheel and attaches them to a GitHub release; generated release notes accompany the curated notes in `docs/`.

## License

ScreenAtlas is MIT licensed; see [LICENSE](LICENSE). By contributing, you agree that your contribution is provided under the same license. Screenshots and metadata you import remain your own data and are not covered by the project license.
