"use strict";

const DEFAULT_BRIDGE = "http://127.0.0.1:8766";
const MAX_FULL_PAGE_SIDE = 16000;
const MAX_TAGS = 20;
const CHUNK_SIZE = 3;
const COLLECTION_SETTLE_MS = 750;
const LOAD_TIMEOUT_MS = 30000;

const elements = {};
const openTabs = new Set();
let tab = null;
let token = null;
let collecting = false;
let pendingQueue = null;

function bridgeUrl() {
  return (elements.bridge.value.trim() || DEFAULT_BRIDGE).replace(/\/+$/, "");
}

function setStatus(message, kind) {
  elements.status.textContent = message;
  elements.status.className = kind || "muted";
}

function describe(error) {
  return error && error.message ? error.message : String(error);
}

function setProgress(done, total) {
  const wrap = elements["bar-wrap"];
  if (!wrap || !elements.bar || !elements["bar-label"]) {
    return;
  }
  if (total > 0) {
    wrap.hidden = false;
  }
  elements.bar.max = Math.max(total, 1);
  elements.bar.value = Math.min(done, total);
  elements["bar-label"].textContent = `${done} / ${total} processed`;
}

function setBusy(busy) {
  elements.connect.disabled = busy;
  elements.viewport.disabled = busy || !token;
  elements.full.disabled = busy || !token;
  elements.collect.disabled = busy || !token;
  elements["batch-run"].disabled = busy || !token || !pendingQueue;
  elements["batch-refresh"].disabled = busy || !token;
  elements.stop.disabled = true;
}

async function connect() {
  const response = await fetch(`${bridgeUrl()}/capture/pair`, { cache: "no-store" });
  if (!response.ok) {
    throw new Error(`The local bridge answered HTTP ${response.status}.`);
  }
  const payload = await response.json();
  if (!payload.token) {
    throw new Error("The local bridge did not issue a token.");
  }
  token = payload.token;
  return payload;
}

async function loadTab() {
  const [current] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (!current || current.id === undefined) {
    throw new Error("No active tab is available.");
  }
  tab = current;
  elements.page.textContent = `${current.title || "(untitled)"} — ${current.url || "(no URL)"}`;
}

function pngDimensions(base64) {
  const bytes = Uint8Array.from(atob(base64.slice(0, 40)), (char) => char.charCodeAt(0));
  if (bytes.length < 24 || bytes[0] !== 0x89 || bytes[1] !== 0x50 ||
      bytes[2] !== 0x4e || bytes[3] !== 0x47) {
    throw new Error("The browser returned data that is not a PNG.");
  }
  const view = new DataView(bytes.buffer);
  return { width: view.getUint32(16), height: view.getUint32(20) };
}

async function viewportImage() {
  const dataUrl = await chrome.tabs.captureVisibleTab(tab.windowId, { format: "png" });
  const comma = dataUrl.indexOf(",");
  if (comma < 0) {
    throw new Error("The browser returned an unexpected capture format.");
  }
  return { base64: dataUrl.slice(comma + 1), fullPage: false };
}

async function screenshotFromTarget(target, full) {
  if (!full) {
    const shot = await chrome.debugger.sendCommand(target, "Page.captureScreenshot", { format: "png" });
    if (!shot || !shot.data) {
      throw new Error("The browser returned no image data.");
    }
    return { base64: shot.data, fullPage: false };
  }
  const metrics = await chrome.debugger.sendCommand(target, "Page.getLayoutMetrics");
  const size = metrics.cssContentSize || metrics.contentSize;
  if (!size || !size.width || !size.height) {
    throw new Error("The page did not report a capture size.");
  }
  const width = Math.ceil(size.width);
  const height = Math.ceil(size.height);
  if (width > MAX_FULL_PAGE_SIDE || height > MAX_FULL_PAGE_SIDE) {
    throw new Error(`This page is ${width}×${height} CSS pixels; full-page capture is limited to ` +
      `${MAX_FULL_PAGE_SIDE} pixels per side. Capture the viewport instead.`);
  }
  await chrome.debugger.sendCommand(target, "Emulation.setDeviceMetricsOverride", {
    width,
    height,
    deviceScaleFactor: 1,
    mobile: false,
  });
  try {
    await new Promise((resolve) => setTimeout(resolve, 150));
    const shot = await chrome.debugger.sendCommand(target, "Page.captureScreenshot", {
      format: "png",
      captureBeyondViewport: true,
    });
    if (!shot || !shot.data) {
      throw new Error("The browser returned no image data.");
    }
    return { base64: shot.data, fullPage: true };
  } finally {
    await chrome.debugger.sendCommand(target, "Emulation.clearDeviceMetricsOverride").catch(() => {});
  }
}

async function fullPageImage() {
  const target = { tabId: tab.id };
  let attached = false;
  try {
    await chrome.debugger.attach(target, "1.3");
    attached = true;
    return await screenshotFromTarget(target, true);
  } finally {
    if (attached) {
      await chrome.debugger.detach(target).catch(() => {});
    }
  }
}

function waitForLoad(tabId) {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      cleanup();
      reject(new Error("Timed out waiting for the page to finish loading."));
    }, LOAD_TIMEOUT_MS);
    function onEvent(source, method) {
      if (source.tabId !== tabId || method !== "Page.loadEventFired") {
        return;
      }
      cleanup();
      resolve();
    }
    function cleanup() {
      clearTimeout(timer);
      chrome.debugger.onEvent.removeListener(onEvent);
    }
    chrome.debugger.onEvent.addListener(onEvent);
  });
}

const PAGE_METADATA_EXPRESSION = `(() => {
  const meta = (selector) => {
    const node = document.querySelector(selector);
    return node && typeof node.content === "string" ? node.content.trim() : "";
  };
  return JSON.stringify({
    url: location.href,
    title: (document.title || "").trim(),
    site_name: meta('meta[property="og:site_name"]') || meta('meta[name="application-name"]'),
    description: meta('meta[name="description"]') || meta('meta[property="og:description"]'),
    keywords: meta('meta[name="keywords"]'),
    generator: meta('meta[name="generator"]'),
    og_type: meta('meta[property="og:type"]'),
  });
})()`;

async function readPageMetadata(target, fallbackUrl) {
  const page = { url: fallbackUrl, title: "", metadata: {} };
  try {
    const evaluated = await chrome.debugger.sendCommand(target, "Runtime.evaluate", {
      expression: PAGE_METADATA_EXPRESSION,
      returnByValue: true,
    });
    const value = evaluated && evaluated.result ? evaluated.result.value : null;
    if (typeof value === "string") {
      const parsed = JSON.parse(value);
      if (parsed && typeof parsed.url === "string" && parsed.url) {
        page.url = parsed.url;
      }
      if (parsed && typeof parsed.title === "string") {
        page.title = parsed.title;
      }
      for (const key of ["site_name", "description", "keywords", "generator", "og_type"]) {
        if (parsed && typeof parsed[key] === "string" && parsed[key].trim()) {
          page.metadata[key] = parsed[key].trim();
        }
      }
    }
  } catch (error) {
    // Restricted pages can refuse evaluation; the supplied URL remains correct.
  }
  return page;
}

// Phase one: open a background tab and wait until the page has loaded. The tab
// stays open so a later phase can capture it without loading it twice.
async function openCollectPage(url) {
  const created = await chrome.tabs.create({ url: "about:blank", active: false });
  if (!created || created.id === undefined) {
    throw new Error("The browser would not open a background tab.");
  }
  openTabs.add(created.id);
  const target = { tabId: created.id };
  let attached = false;
  try {
    await chrome.debugger.attach(target, "1.3");
    attached = true;
    await chrome.debugger.sendCommand(target, "Page.enable");
    const loaded = waitForLoad(created.id);
    try {
      const navigation = await chrome.debugger.sendCommand(target, "Page.navigate", { url });
      if (navigation && navigation.errorText) {
        throw new Error(navigation.errorText);
      }
      await loaded;
    } catch (error) {
      loaded.catch(() => {});
      throw error;
    }
    return { target, tabId: created.id, url };
  } catch (error) {
    if (attached) {
      await chrome.debugger.detach(target).catch(() => {});
    }
    await chrome.tabs.remove(created.id).catch(() => {});
    openTabs.delete(created.id);
    throw error;
  }
}

// Phase two: capture an already loaded tab, then close it.
async function captureOpenPage(handle, full) {
  const { target, tabId, url } = handle;
  try {
    await new Promise((resolve) => setTimeout(resolve, COLLECTION_SETTLE_MS));
    const page = await readPageMetadata(target, url);
    const image = await screenshotFromTarget(target, full);
    return { ...image, page };
  } finally {
    await chrome.debugger.detach(target).catch(() => {});
    await chrome.tabs.remove(tabId).catch(() => {});
    openTabs.delete(tabId);
  }
}


function splitTags(value) {
  const tags = [];
  for (const part of value.split(",")) {
    const tag = part.trim();
    if (tag && !tags.includes(tag)) {
      tags.push(tag);
    }
  }
  return tags.slice(0, MAX_TAGS);
}

async function postCapture(image, page, tags, notes, retried) {
  const dimensions = pngDimensions(image.base64);
  const response = await fetch(`${bridgeUrl()}/capture`, {
    method: "POST",
    cache: "no-store",
    headers: {
      "Content-Type": "application/json",
      "X-ScreenAtlas-Token": token,
    },
    body: JSON.stringify({
      image: image.base64,
      url: page.url || "",
      title: page.title || "",
      full_page: image.fullPage,
      viewport_width: dimensions.width,
      viewport_height: dimensions.height,
      tags,
      notes,
      metadata: page.metadata || {},
    }),
  });
  if (response.status === 401 && !retried) {
    // The bridge was restarted and issued a new run token; pair once and retry.
    await connect();
    return postCapture(image, page, tags, notes, true);
  }
  const result = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(result.detail || `The local bridge answered HTTP ${response.status}.`);
  }
  return result;
}

async function capture(kind) {
  setBusy(true);
  try {
    setStatus("Capturing the current tab…");
    const image = kind === "full" ? await fullPageImage() : await viewportImage();
    const result = await postCapture(
      image,
      { url: tab.url || "", title: tab.title || "",
        metadata: tab.title ? { title: tab.title } : {} },
      splitTags(elements.tags.value),
      elements.notes.value.trim() || null,
      false,
    );
    if (result.status === "imported") {
      setStatus(`Saved as screenshot #${result.id}.`, "ok");
    } else {
      setStatus(`Already in your library as screenshot #${result.id}; nothing was added.`, "muted");
    }
  } catch (error) {
    setStatus(describe(error), "error");
  } finally {
    setBusy(false);
  }
}

function parseUrls(text) {
  const urls = [];
  for (const raw of text.split(/\r?\n/)) {
    const value = raw.trim();
    if (!value) {
      continue;
    }
    let parsed;
    try {
      parsed = new URL(value);
    } catch (error) {
      throw new Error(`Not a valid URL: ${value}`);
    }
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
      throw new Error(`Only http:// and https:// URLs can be collected: ${value}`);
    }
    if (!urls.includes(parsed.href)) {
      urls.push(parsed.href);
    }
  }
  if (!urls.length) {
    throw new Error("Enter at least one http:// or https:// URL.");
  }
  return urls;
}

function appendProgress(message, kind) {
  const line = document.createElement("div");
  line.textContent = message;
  if (kind) {
    line.className = kind;
  }
  elements.progress.append(line);
  elements.progress.scrollTop = elements.progress.scrollHeight;
}

async function runUrls(urls, full, tags, notes, onProcessed) {
  collecting = true;
  setBusy(true);
  elements.stop.disabled = false;
  elements.progress.textContent = "";
  setProgress(0, urls.length);
  appendProgress(
    `Collecting ${urls.length} URL(s) as ${full ? "full pages" : "viewports"}: ` +
    `${CHUNK_SIZE} tab(s) load, the next ${CHUNK_SIZE} preload, then the first group is ` +
    `captured while a new group loads…`, "muted");
  let processed = 0;
  let saved = 0;
  let duplicates = 0;
  let failed = 0;

  async function finishOne(entry) {
    try {
      if (entry.error) {
        throw entry.error;
      }
      const image = await captureOpenPage(entry.handle, full);
      entry.handle = null;
      const result = await postCapture(image, image.page, tags, notes, false);
      if (result.status === "imported") {
        saved += 1;
        appendProgress(`${entry.index + 1}/${urls.length} saved as #${result.id}`, "ok");
      } else {
        duplicates += 1;
        appendProgress(
          `${entry.index + 1}/${urls.length} already in the library as #${result.id}`, "muted");
      }
    } catch (error) {
      failed += 1;
      appendProgress(
        `${entry.index + 1}/${urls.length} ${entry.url} — ${describe(error)}`, "error");
    } finally {
      processed += 1;
      setProgress(processed, urls.length);
      if (onProcessed) {
        await onProcessed(entry.url);
      }
    }
  }

  const groups = [];
  for (let start = 0; start < urls.length; start += CHUNK_SIZE) {
    const group = [];
    for (let index = start; index < Math.min(start + CHUNK_SIZE, urls.length); index += 1) {
      group.push({ url: urls[index], index, handle: null, error: null });
    }
    groups.push(group);
  }

  async function loadGroup(group) {
    await Promise.all(group.map(async (entry) => {
      try {
        entry.handle = await openCollectPage(entry.url);
      } catch (error) {
        entry.error = error;
      }
    }));
  }

  async function captureGroup(group) {
    await Promise.all(group.map(finishOne));
  }

  // Load one group, preload the next, then capture the first while the group
  // after it loads. At most two groups of tabs are ever open, and every page is
  // loaded once, so later groups never wait on a fresh navigation.
  let nextToLoad = 0;
  async function loadNextGroup() {
    if (nextToLoad >= groups.length || !collecting) {
      return null;
    }
    const group = groups[nextToLoad];
    nextToLoad += 1;
    await loadGroup(group);
    return group;
  }

  let pending = await loadNextGroup();
  while (pending) {
    const preloaded = await loadNextGroup();
    await captureGroup(pending);
    pending = preloaded;
  }

  const stopped = !collecting && processed < urls.length;
  collecting = false;
  elements.stop.disabled = true;
  setBusy(false);
  const summary = stopped
    ? `Stopped after ${processed} of ${urls.length} URL(s): ${saved} saved, ${duplicates} duplicate, ${failed} failed.`
    : `Collected ${processed} URL(s): ${saved} saved, ${duplicates} duplicate, ${failed} failed.`;
  setStatus(summary, failed ? "error" : stopped ? "muted" : "ok");
  return processed;
}

async function postQueue(urls, full, tags, notes, retried) {
  const response = await fetch(`${bridgeUrl()}/capture/queue`, {
    method: "POST",
    cache: "no-store",
    headers: {
      "Content-Type": "application/json",
      "X-ScreenAtlas-Token": token,
    },
    body: JSON.stringify({ urls, full_page: full, tags, notes }),
  });
  if (response.status === 401 && !retried) {
    await connect();
    return postQueue(urls, full, tags, notes, true);
  }
  const result = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(result.detail || `The local bridge answered HTTP ${response.status}.`);
  }
  return result;
}

async function collectUrls() {
  let urls;
  try {
    urls = parseUrls(elements.urls.value);
  } catch (error) {
    setStatus(describe(error), "error");
    return;
  }
  const full = elements.mode.value === "full";
  setBusy(true);
  try {
    // Store the list on the bridge so a closed popup can resume it later.
    await postQueue(urls, full, splitTags(elements.tags.value),
      elements.notes.value.trim() || null);
  } catch (error) {
    setStatus(describe(error), "error");
    setBusy(false);
    return;
  }
  setBusy(false);
  await refreshQueue();
  await runQueuedBatch();
}

async function fetchQueue(retried) {
  const response = await fetch(`${bridgeUrl()}/capture/queue`, {
    cache: "no-store",
    headers: { "X-ScreenAtlas-Token": token },
  });
  if (response.status === 401 && !retried) {
    await connect();
    return fetchQueue(true);
  }
  if (!response.ok) {
    throw new Error(`The local bridge answered HTTP ${response.status}.`);
  }
  const payload = await response.json();
  return payload.queue || null;
}

function pendingUrls(queue) {
  if (!queue || !Array.isArray(queue.urls)) {
    return [];
  }
  const done = new Set(Array.isArray(queue.done) ? queue.done : []);
  return queue.urls.filter((url) => !done.has(url));
}

async function ackQueued(url, retried) {
  // Tell the bridge this URL is finished so a reopened popup resumes after it.
  try {
    const response = await fetch(`${bridgeUrl()}/capture/queue/ack`, {
      method: "POST",
      cache: "no-store",
      headers: {
        "Content-Type": "application/json",
        "X-ScreenAtlas-Token": token,
      },
      body: JSON.stringify({ url }),
    });
    if (response.status === 401 && !retried) {
      await connect();
      return ackQueued(url, true);
    }
  } catch (error) {
    // A missed ack only repeats one URL; the bridge keeps the rest of the progress.
  }
}

function renderQueue(queue) {
  pendingQueue = queue;
  const left = pendingUrls(queue);
  if (!left.length) {
    elements["batch-info"].textContent = queue && queue.urls.length
      ? `All ${queue.urls.length} queued URL(s) are already processed.`
      : "No URLs queued by the desktop app.";
    elements["batch-run"].textContent = "Capture queue";
    elements["batch-run"].disabled = true;
    return;
  }
  const done = queue.urls.length - left.length;
  const kind = queue.full_page ? "full pages" : "viewports";
  elements["batch-info"].textContent = done
    ? `${left.length} of ${queue.urls.length} URL(s) left as ${kind}; ${done} already done.`
    : `${left.length} URL(s) queued by the ScreenAtlas app as ${kind}.`;
  elements["batch-run"].textContent = done
    ? `Resume (${left.length} left)`
    : `Capture queue (${left.length})`;
  elements["batch-run"].disabled = !token;
}

async function refreshQueue() {
  try {
    const queue = await fetchQueue(false);
    renderQueue(queue);
    return { ok: true, queue };
  } catch (error) {
    renderQueue(null);
    return { ok: false, queue: null };
  }
}

async function clearQueue(retried) {
  try {
    const response = await fetch(`${bridgeUrl()}/capture/queue`, {
      method: "DELETE",
      cache: "no-store",
      headers: { "X-ScreenAtlas-Token": token },
    });
    if (response.status === 401 && !retried) {
      await connect();
      return clearQueue(true);
    }
  } catch (error) {
    // A stopped bridge drops its queue with the process.
  }
}

async function runQueuedBatch() {
  const queue = pendingQueue;
  const todo = pendingUrls(queue);
  if (!todo.length) {
    return;
  }
  pendingQueue = null;
  elements["batch-run"].disabled = true;
  setStatus(`Capturing ${todo.length} queued URL(s)…`);
  const tags = Array.isArray(queue.tags) ? queue.tags : [];
  const notes = typeof queue.notes === "string" ? queue.notes : null;
  try {
    const processed = await runUrls(todo, Boolean(queue.full_page), tags, notes, ackQueued);
    if (processed >= todo.length) {
      await clearQueue();
    }
  } finally {
    await refreshQueue();
  }
}

async function init() {
  for (const id of ["bridge", "tags", "notes", "viewport", "full", "connect", "status", "page",
                    "urls", "mode", "collect", "stop", "progress", "bar-wrap", "bar",
                    "bar-label", "batch", "batch-info", "batch-run", "batch-refresh"]) {
    elements[id] = document.getElementById(id);
  }
  elements.connect.addEventListener("click", async () => {
    setBusy(true);
    try {
      await connect();
      setStatus("Connected to the local bridge.", "ok");
    } catch (error) {
      token = null;
      setStatus(describe(error), "error");
    } finally {
      setBusy(false);
    }
  });
  elements.viewport.addEventListener("click", () => capture("viewport"));
  elements.full.addEventListener("click", () => capture("full"));
  elements.collect.addEventListener("click", collectUrls);
  elements["batch-run"].addEventListener("click", runQueuedBatch);
  elements["batch-refresh"].addEventListener("click", async () => {
    const { ok } = await refreshQueue();
    setStatus(ok ? "Queue refreshed." : "Could not read the queue; check the bridge.",
      ok ? "muted" : "error");
  });
  elements.stop.addEventListener("click", () => {
    collecting = false;
    elements.stop.disabled = true;
    setStatus("Finishing the pages already open…", "muted");
  });
  setBusy(true);
  try {
    await loadTab();
    await connect();
    await refreshQueue();
    setStatus("Ready. Each capture needs one click.", "ok");
  } catch (error) {
    setStatus(`${describe(error)} Start \`python -m screenatlas capture\` if it is not running.`, "error");
  } finally {
    setBusy(false);
  }
}

window.addEventListener("pagehide", () => {
  collecting = false;
  for (const tabId of openTabs) {
    chrome.tabs.remove(tabId).catch(() => {});
  }
});

document.addEventListener("DOMContentLoaded", init);
