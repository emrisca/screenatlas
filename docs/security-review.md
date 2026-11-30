# Privacy and security review (Milestone 7)

This records the privacy and security review of ScreenAtlas before a v0.1 release. It covers the local gallery, the capture bridge, the MCP snapshot server, backup and restore, settings and the CLI, the browser extension, and the Tauri desktop shell.

## Method

Manual review of every HTTP handler, filesystem boundary, and process boundary, plus the existing test suite and a dependency audit. The review assumed an attacker who controls a web page the user visits, or a local process running as the same user; it did not assume a remote attacker with no local presence.

## Local-only boundaries confirmed

- The gallery (`serve`), the capture bridge (`capture`), and the MCP server bind `127.0.0.1` and never listen on other interfaces. The gallery and bridge reject non-loopback `Host` headers, which blocks DNS-rebinding requests, and send `Cache-Control: no-store`, `X-Content-Type-Options: nosniff`, and a restrictive `Content-Security-Policy`.
- Image reads resolve only through the managed `screens/<sha256>.png` convention; catalog paths are never used as file paths.
- Gallery output is HTML-escaped; capture source links are emitted only for `http`, `https`, and `file` schemes.
- Core functionality makes no outbound network requests. The MCP server serves one explicitly supplied catalog over stdio and withholds image paths and bytes unless it is started with `--allow-images`; that flag adds `get_screen_image`, which reads a regular file below the bound root without following a final link, verifies it against the catalog SHA-256, caps it at 16 MiB, and sends the bytes only over the client's own stdio connection.
- The extension requests only `activeTab`, `debugger`, and `http://127.0.0.1/*`; it has no content scripts or stored data, and its `background.js` service worker runs only for user-initiated capture batches.

## Findings fixed in this review

1. **Desktop capture used the wrong field name.** The Tauri shell posted `image_base64`, but the bridge requires `image`, so every in-app capture failed validation. The shell now posts `image`.
2. **Desktop capture asserted CSS pixels as image pixels.** It sent `window.innerWidth`/`innerHeight` as `viewport_width`/`viewport_height`; on DPI-scaled Windows displays the captured PNG is in device pixels, so the bridge rejected otherwise valid captures. Those optional fields are no longer sent and the bridge derives dimensions from the PNG header.
3. **The gallery accepted cross-site form posts.** A web page could submit a simple `application/x-www-form-urlencoded` POST to the loopback gallery and trigger a local folder import or metadata edit, because that path has no token. POSTs labelled `Sec-Fetch-Site` other than `same-origin`/`none` now return 403. Local tools and the desktop shell (which calls from Rust) send no such header and are unaffected.
4. **No socket timeout on loopback handlers.** The unauthenticated `/capture/pair` and gallery routes could be used to hold connections open. Both handlers now time out idle connections after 30 seconds.
5. **Backup and restore containment checks were lexical.** A destination that was a symlink into the library (or into the backup) passed the "must be outside" check. Both checks now compare resolved paths, and restore still refuses a symlinked destination itself.
6. **MCP refused macOS temporary libraries.** `BoundCatalog` checked every parent directory for links, and macOS routes `/var/folders/...` through the `/var` symlink, so every library or test under the system temporary directory failed before reading. The server now resolves links above the selected root once and binds the resolved components by identity; a link or reparse point at the selected root itself or at the catalog is still refused.

## Accepted risks

- **Same-user trust boundary.** Any program running as the user can read the capture token, call the gallery, or read the library files directly. The bridge and gallery protect against web-page and cross-origin misuse, not against a hostile local account.
- **Capture source URLs are user data.** A `file://` provenance URL is stored verbatim; the gallery renders it as a link but browsers block `file:` navigation from an HTTP page.
- **Desktop launch configuration is trusted.** `SCREENATLAS_REPO_ROOT` and `SCREENATLAS_PYTHON` choose the code and interpreter the shell runs. They are local configuration, not attacker-controlled input.
- **MCP snapshot limits.** WAL mode, journal/WAL/shm sidecars, a symlinked library root or catalog, and detected replacement of the catalog are refused. Links above the selected root are resolved once and bound by identity. Arbitrary in-place mutation during a request cannot be ruled out, and the server takes a fresh snapshot per call.
- **Image fidelity is not a security property.** Full-page captures can omit lazy or fixed content; the documentation asks the user to inspect images before citing them.
- **No CSRF token on the gallery.** Rejecting cross-site `Sec-Fetch-Site` requests is the mitigation; a browser that does not send the header behaves like a local tool, which the same-user boundary already trusts.

## Dependency audit

- **Python runtime:** no third-party dependencies; the standard library only. Optional extras are `mcp>=1.30,<2` and `Pillow>=9.1`, used only by the MCP server and the `similar` command.
- **Desktop npm:** `npm audit` reported 0 vulnerabilities for runtime and development dependencies.
- **Rust crates:** `Cargo.lock` is committed for reproducible builds. `cargo audit` was not available in the review environment; CI runs it against that lockfile in the `rust-audit` job, and that job is the authoritative advisory status.
- **Browser extension:** no third-party code.

## Verification

- GitHub Actions runs the full test suite on Linux, Windows, and macOS with Python 3.11 and 3.13 (`.github/workflows/ci.yml`), installing the package through `pyproject.toml`.
- The suite includes the extension manifest allowlist, capture validation and authentication, host-header rejection, gallery escaping and route confinement, backup/restore tamper detection, and MCP snapshot rejection.
- The suite passed locally on macOS with Python 3.13 (138 tests), including the MCP snapshot checks after the `/var` symlink fix.
- Not exercised in this review: the extension and desktop app in a live browser session, a live WebView2 capture, and an MCP harness other than the Python SDK client. Treat reported browser and harness behavior as documentation-based until verified on the relevant machine. CI runs `cargo audit`; it was not run locally during this review.
