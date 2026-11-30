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
- **Collect from URLs** takes a list of `http://` or `https://` addresses (one
  per line, any number). It captures three at a time: each gets a new
  background tab, which is loaded, captured as the viewport or full page, sent
  to the bridge, and closed before the next page in that batch starts, so a
  long list never opens more than three tabs. A progress bar shows how many
  pages have been processed. It never navigates or closes tabs that you already had open, and it
  does not use your browser session's existing tabs. Tags and notes above apply
  to every collected capture. Use **Stop** to end after the current page. The
  local bridge stores progress for queued desktop batches and for URL lists
  started here, so if the popup closes mid-run, reopen it and click **Resume
  (N left)** to continue after the URLs already processed. Closing the popup
  asks the browser to close any tabs the collection opened.
- **From the desktop app** appears when the ScreenAtlas desktop app queues URLs
  through its capture bridge. Click **Capture queue** to run the same
  background-tab capture for those URLs; the run uses the app's capture mode,
  tags, and notes. Each finished URL is acknowledged to the bridge, so a
  reopened popup offers **Resume (N left)** instead of starting over, and the
  queue is cleared only once every URL is done. **Refresh** reloads the queue
  if the popup was already open when the app sent it. Sending a list from
  **Collect from URLs** replaces the previous queued batch. Saved progress
  belongs to the running bridge process, so restarting the bridge starts the
  batch over. If the desktop app shows a bridge port other than 8766 (it does
  when the default port is already taken), enter that port in the **Capture
  bridge** field above.
- Tags and notes apply to new captures only. A byte-identical capture is
  reported as already in the library and changes nothing.
- Each capture also sends the page metadata the browser exposes (site name,
  title, description, keywords, generator). The bridge uses it only where a
  library field is blank, so app, screen, platform, notes, and tags can fill
  themselves in without overwriting anything you typed.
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
