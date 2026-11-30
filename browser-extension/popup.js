"use strict";

const DEFAULT_BRIDGE = "http://127.0.0.1:8766";
const MAX_FULL_PAGE_SIDE = 16000;
const MAX_TAGS = 20;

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

const elements = {};
let tab = null;
let token = null;
let pendingQueue = null;
let batchRunning = false;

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
  const locked = busy || batchRunning;
  elements.connect.disabled = locked;
  elements.viewport.disabled = locked || !token;
  elements.full.disabled = locked || !token;
  elements.collect.disabled = locked || !token;
  elements["batch-run"].disabled = locked || !token || !pendingQueue || !pendingUrls(pendingQueue).length;
  elements["batch-refresh"].disabled = locked || !token;
  elements.stop.disabled = !batchRunning;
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

function base64ToBytes(base64) {
  const bin = atob(base64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i += 1) {
    bytes[i] = bin.charCodeAt(i);
  }
  return bytes;
}

function pngDimensions(bytes) {
  if (bytes.length < 24 || bytes[0] !== 0x89 || bytes[1] !== 0x50 ||
      bytes[2] !== 0x4e || bytes[3] !== 0x47) {
    throw new Error("The browser returned data that is not a PNG.");
  }
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  return { width: view.getUint32(16), height: view.getUint32(20) };
}

function encodeMetaHeader(meta) {
  return JSON.stringify(meta).replace(/[^\x20-\x7E]/g, (char) =>
    "\\u" + char.charCodeAt(0).toString(16).padStart(4, "0")
  );
}

async function viewportImage() {
  const dataUrl = await chrome.tabs.captureVisibleTab(tab.windowId, { format: "png" });
  const comma = dataUrl.indexOf(",");
  if (comma < 0) {
    throw new Error("The browser returned an unexpected capture format.");
  }
  return {
    bytes: base64ToBytes(dataUrl.slice(comma + 1)),
    fullPage: false,
    page: {
      url: tab.url || "",
      title: tab.title || "",
      metadata: tab.title ? { title: tab.title } : {},
    },
  };
}

async function readPageMetadata(target, fallbackUrl, fallbackTitle) {
  const page = { url: fallbackUrl, title: fallbackTitle, metadata: {} };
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
    // Restricted pages refuse evaluation.
  }
  return page;
}

async function fullPageImage() {
  const target = { tabId: tab.id };
  let attached = false;
  try {
    await chrome.debugger.attach(target, "1.3");
    attached = true;
    const metrics = await chrome.debugger.sendCommand(target, "Page.getLayoutMetrics");
    const size = metrics.cssContentSize || metrics.contentSize;
    if (!size || !size.width || !size.height) {
      throw new Error("The page did not report a capture size.");
    }
    const width = Math.ceil(size.width);
    const height = Math.ceil(size.height);
    if (width > MAX_FULL_PAGE_SIDE || height > MAX_FULL_PAGE_SIDE) {
      throw new Error(
        `This page is ${width}x${height} CSS pixels; full-page capture is limited to ` +
        `${MAX_FULL_PAGE_SIDE} pixels per side. Capture the viewport instead.`
      );
    }
    const page = await readPageMetadata(target, tab.url || "", tab.title || "");
    const shot = await chrome.debugger.sendCommand(target, "Page.captureScreenshot", {
      format: "png",
      captureBeyondViewport: true,
      clip: { x: 0, y: 0, width, height, scale: 1 },
    });
    if (!shot || !shot.data) {
      throw new Error("The browser returned no image data.");
    }
    return { bytes: base64ToBytes(shot.data), fullPage: true, page };
  } finally {
    if (attached) {
      await chrome.debugger.detach(target).catch(() => {});
    }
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

async function postCaptureBytes(image, tags, notes, retried = false) {
  const dimensions = pngDimensions(image.bytes);
  const meta = {
    url: image.page.url || "",
    title: image.page.title || "",
    full_page: image.fullPage,
    viewport_width: dimensions.width,
    viewport_height: dimensions.height,
    tags,
    notes,
    metadata: image.page.metadata || {},
  };
  const response = await fetch(`${bridgeUrl()}/capture`, {
    method: "POST",
    cache: "no-store",
    headers: {
      "Content-Type": "image/png",
      "X-ScreenAtlas-Token": token,
      "X-ScreenAtlas-Meta": encodeMetaHeader(meta),
    },
    body: image.bytes,
  });
  if (response.status === 401 && !retried) {
    await connect();
    return postCaptureBytes(image, tags, notes, true);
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
    const result = await postCaptureBytes(
      image,
      splitTags(elements.tags.value),
      elements.notes.value.trim() || null,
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

function applyBatchState(batchState) {
  if (!batchState) {
    return;
  }
  const wasRunning = batchRunning;
  batchRunning = Boolean(batchState.running);
  if (batchState.total > 0) {
    setProgress(batchState.processed, batchState.total);
  }
  elements.progress.textContent = "";
  for (const item of batchState.logs || []) {
    const line = document.createElement("div");
    line.textContent = item.message;
    if (item.kind) {
      line.className = item.kind;
    }
    elements.progress.append(line);
  }
  elements.progress.scrollTop = elements.progress.scrollHeight;
  if (batchState.status) {
    setStatus(batchState.status, batchState.statusKind || "muted");
  }
  setBusy(false);
  if (wasRunning && !batchRunning) {
    refreshQueue();
  }
}

async function postQueue(urls, full, tags, notes, retried = false) {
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

async function startBackgroundBatch(job) {
  const response = await chrome.runtime.sendMessage({ type: "start-batch", job });
  if (!response || !response.ok) {
    throw new Error((response && response.error) || "Could not start background batch worker.");
  }
  applyBatchState(response.state);
}

async function collectUrls() {
  let urls;
  try {
    urls = parseUrls(elements.urls.value);
  } catch (error) {
    setStatus(describe(error), "error");
    return;
  }
  const fullPage = elements.mode.value === "full";
  const tags = splitTags(elements.tags.value);
  const notes = elements.notes.value.trim() || null;
  setBusy(true);
  try {
    await postQueue(urls, fullPage, tags, notes);
    await refreshQueue();
    await startBackgroundBatch({
      bridgeBase: bridgeUrl(),
      token,
      urls,
      fullPage,
      tags,
      notes,
      skipExisting: elements["skip-existing"].checked,
      clearOnComplete: true,
    });
  } catch (error) {
    setStatus(describe(error), "error");
    setBusy(false);
  }
}

async function fetchQueue(retried = false) {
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
  elements["batch-run"].disabled = batchRunning || !token;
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

async function runQueuedBatch() {
  const queue = pendingQueue;
  const todo = pendingUrls(queue);
  if (!todo.length) {
    return;
  }
  try {
    await startBackgroundBatch({
      bridgeBase: bridgeUrl(),
      token,
      urls: todo,
      fullPage: Boolean(queue.full_page),
      tags: Array.isArray(queue.tags) ? queue.tags : [],
      notes: typeof queue.notes === "string" ? queue.notes : null,
      skipExisting: elements["skip-existing"].checked,
      clearOnComplete: true,
    });
  } catch (error) {
    setStatus(describe(error), "error");
  }
}

chrome.runtime.onMessage.addListener((message) => {
  if (message && message.type === "batch-state") {
    applyBatchState(message.state);
  }
});

async function init() {
  for (const id of ["bridge", "tags", "notes", "viewport", "full", "connect", "status", "page",
                    "urls", "mode", "skip-existing", "collect", "stop", "progress", "bar-wrap",
                    "bar", "bar-label", "batch", "batch-info", "batch-run", "batch-refresh"]) {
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
  elements.stop.addEventListener("click", async () => {
    elements.stop.disabled = true;
    await chrome.runtime.sendMessage({ type: "stop-batch" }).catch(() => {});
  });

  setBusy(true);
  try {
    await loadTab();
    await connect();
    await refreshQueue();
    const bg = await chrome.runtime.sendMessage({ type: "get-state" }).catch(() => null);
    if (bg && bg.ok && bg.state && (bg.state.running || bg.state.total > 0)) {
      applyBatchState(bg.state);
    } else {
      setStatus("Ready. Each capture needs one click.", "ok");
    }
  } catch (error) {
    setStatus(`${describe(error)} Start \`python -m screenatlas capture\` if it is not running.`, "error");
  } finally {
    setBusy(false);
  }
}

document.addEventListener("DOMContentLoaded", init);
