# ScreenAtlas Capture extension

A minimal Manifest V3 extension that saves the current tab as a screenshot in a
local ScreenAtlas library. Nothing runs in the background: a capture happens
only when you open the popup and click a capture button.

## Install

1. Start the local bridge in a terminal:

   ```sh
   python -m screenatlas capture
   ```

   It prints the loopback address (default `http://127.0.0.1:8766`) and a token
   valid for that run.

2. In a Chromium-based browser, open `chrome://extensions`, enable **Developer
   mode**, choose **Load unpacked**, and select this `browser-extension`
   directory.

3. Open the extension popup. It connects to the bridge automatically.

## Use

- **Capture viewport** saves what is currently visible, using Chrome's normal
  visible-tab capture.
- **Capture full page** measures the page, captures it in one image with
  Chrome's debugging protocol, and briefly shows a browser banner while it
  runs.
- **Collect from URLs** takes a list of `http://` or `https://` addresses (up
  to 25, one per line), opens each in a new background tab, waits for it to
  load, captures the viewport or full page, sends it to the bridge, and closes
  the tab. It never navigates or closes tabs that you already had open, and it
  does not use your browser session's existing tabs. Tags and notes above apply
  to every collected capture. Use **Stop** to end after the current page. Keep
  the popup open while a collection runs; if it closes, it asks the browser to
  close any tabs the collection opened.
- Tags and notes apply to new captures only. A byte-identical capture is
  reported as already in the library and changes nothing.
- If the bridge restarted, the popup fetches the new run token once and retries
  on a `401`; you can also press **Reconnect**.
- Use the **Capture bridge** field for a non-default host or port. It is not
  saved anywhere.

The extension does not store data, does not use a background service worker,
and has no content scripts. URL collection uses the same `debugger` permission
for background tabs and needs no additional permission. It requests only:

| Permission | Why |
| --- | --- |
| `activeTab` | lets the popup capture the tab you invoked it on |
| `debugger` | full-page capture and URL-list capture through `Page.captureScreenshot` |
| `host_permissions: http://127.0.0.1/*` | send the PNG to the local bridge |

It never reads cookies, passwords, history, bookmarks, or page storage, and it
sends nothing to any server other than the loopback bridge you configured. URL
collection only visits addresses you entered and only captures the tabs it
opened. Any program running as your user can also read the bridge token, so the
bridge is a same-user trust boundary.

## Limitations

- Chrome blocks capture of `chrome://` pages, the Web Store, the PDF viewer, and
  tabs with another debugger attached. The popup shows the browser's error and
  saves nothing.
- Full-page capture is limited to 16,000 pixels per side. Larger pages must be
  captured by viewport, or split manually.
- Very tall pages can render fixed or sticky elements only once, and lazily
  loaded content that has not been scrolled into view may be missing. Check the
  saved image before citing it.
- The page URL, title, and capture time are recorded for new captures. For URL
  collection, the final URL after redirects and the loaded page title are used;
  if the page refuses inspection, the URL you entered and an empty title are
  stored instead. The title and captured pixel dimensions are written to the
  provenance note because the catalog has no dedicated columns for them yet.
- URL collection is sequential and waits for each load, so a site that never
  finishes loading blocks that entry until the 30-second timeout. Lazy content
  and pages that require interaction can be incomplete. Full-page capture still
  has the 16,000 pixel per-side limit.
