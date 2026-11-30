"use strict";

const DEFAULT_BRIDGE = "http://127.0.0.1:8766";
const MAX_FULL_PAGE_SIDE = 16000;
const CHUNK_SIZE = 3;
const COLLECTION_SETTLE_MS = 600;
const LOAD_TIMEOUT_MS = 25000;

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

const openTabs = new Set();
let state = createIdleState();

function createIdleState() {
  return {
    running: false,
    stopping: false,
    total: 0,
    processed: 0,
    saved: 0,
    skipped: 0,
    duplicates: 0,
    failed: 0,
    status: "",
    statusKind: "muted",
    logs: [],
  };
}

function broadcastState() {
  chrome.runtime.sendMessage({ type: "batch-state", state }).catch(() => {});
}

function appendLog(message, kind = "muted") {
  state.logs.push({ message, kind });
  if (state.logs.length > 150) {
    state.logs.shift();
  }
  broadcastState();
}

function describe(error) {
  return error && error.message ? error.message : String(error);
}

function base64ToBytes(base64) {
  const bin = atob(base64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i += 1) {
    bytes[i] = bin.charCodeAt(i);
  }
  return bytes;
}

function pngDimensionsFromBytes(bytes) {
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

async function pairBridge(bridgeBase) {
  const response = await fetch(`${bridgeBase}/capture/pair`, { cache: "no-store" });
  if (!response.ok) {
    throw new Error(`The local bridge answered HTTP ${response.status}.`);
  }
  const payload = await response.json();
  if (!payload.token) {
    throw new Error("The local bridge did not issue a token.");
  }
  return payload.token;
}

async function postBinaryCapture(bridgeBase, tokenRef, pngBytes, fullPage, page, tags, notes, retried = false) {
  const dimensions = pngDimensionsFromBytes(pngBytes);
  const meta = {
    url: page.url || "",
    title: page.title || "",
    full_page: Boolean(fullPage),
    viewport_width: dimensions.width,
    viewport_height: dimensions.height,
    tags,
    notes,
    metadata: page.metadata || {},
  };
  const response = await fetch(`${bridgeBase}/capture`, {
    method: "POST",
    cache: "no-store",
    headers: {
      "Content-Type": "image/png",
      "X-ScreenAtlas-Token": tokenRef.token,
      "X-ScreenAtlas-Meta": encodeMetaHeader(meta),
    },
    body: pngBytes,
  });
  if (response.status === 401 && !retried) {
    tokenRef.token = await pairBridge(bridgeBase);
    return postBinaryCapture(bridgeBase, tokenRef, pngBytes, fullPage, page, tags, notes, true);
  }
  const result = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(result.detail || `The local bridge answered HTTP ${response.status}.`);
  }
  return result;
}

async function checkExistingUrls(bridgeBase, tokenRef, urls, retried = false) {
  const response = await fetch(`${bridgeBase}/capture/check-urls`, {
    method: "POST",
    cache: "no-store",
    headers: {
      "Content-Type": "application/json",
      "X-ScreenAtlas-Token": tokenRef.token,
    },
    body: JSON.stringify({ urls }),
  });
  if (response.status === 401 && !retried) {
    tokenRef.token = await pairBridge(bridgeBase);
    return checkExistingUrls(bridgeBase, tokenRef, urls, true);
  }
  if (!response.ok) {
    return { existing: {}, missing: urls };
  }
  return response.json();
}

async function ackQueued(bridgeBase, tokenRef, url, retried = false) {
  try {
    const response = await fetch(`${bridgeBase}/capture/queue/ack`, {
      method: "POST",
      cache: "no-store",
      headers: {
        "Content-Type": "application/json",
        "X-ScreenAtlas-Token": tokenRef.token,
      },
      body: JSON.stringify({ url }),
    });
    if (response.status === 401 && !retried) {
      tokenRef.token = await pairBridge(bridgeBase);
      return ackQueued(bridgeBase, tokenRef, url, true);
    }
  } catch (error) {
    // Bridge keeps remaining progress.
  }
}

async function clearBridgeQueue(bridgeBase, tokenRef, retried = false) {
  try {
    const response = await fetch(`${bridgeBase}/capture/queue`, {
      method: "DELETE",
      cache: "no-store",
      headers: { "X-ScreenAtlas-Token": tokenRef.token },
    });
    if (response.status === 401 && !retried) {
      tokenRef.token = await pairBridge(bridgeBase);
      return clearBridgeQueue(bridgeBase, tokenRef, true);
    }
  } catch (error) {
    // Bridge may have stopped.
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
    // Restricted pages refuse evaluation.
  }
  return page;
}

async function screenshotFromTarget(target, full) {
  if (!full) {
    const shot = await chrome.debugger.sendCommand(target, "Page.captureScreenshot", { format: "png" });
    if (!shot || !shot.data) {
      throw new Error("The browser returned no image data.");
    }
    return { bytes: base64ToBytes(shot.data), fullPage: false };
  }
  const metrics = await chrome.debugger.sendCommand(target, "Page.getLayoutMetrics");
  const size = metrics.cssContentSize || metrics.contentSize;
  if (!size || !size.width || !size.height) {
    throw new Error("The page did not report a capture size.");
  }
  const width = Math.ceil(size.width);
  const height = Math.ceil(size.height);
  if (width > MAX_FULL_PAGE_SIDE || height > MAX_FULL_PAGE_SIDE) {
    throw new Error(
      `This page is ${width}x${height} CSS px; full-page capture is limited to ${MAX_FULL_PAGE_SIDE} px per side.`
    );
  }
  const shot = await chrome.debugger.sendCommand(target, "Page.captureScreenshot", {
    format: "png",
    captureBeyondViewport: true,
    clip: { x: 0, y: 0, width, height, scale: 1 },
  });
  if (!shot || !shot.data) {
    throw new Error("The browser returned no image data.");
  }
  return { bytes: base64ToBytes(shot.data), fullPage: true };
}

async function captureUrlInBackgroundTab(url, fullPage) {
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
    await new Promise((resolve) => setTimeout(resolve, COLLECTION_SETTLE_MS));
    const page = await readPageMetadata(target, url);
    const shot = await screenshotFromTarget(target, fullPage);
    return { ...shot, page };
  } finally {
    if (attached) {
      await chrome.debugger.detach(target).catch(() => {});
    }
    await chrome.tabs.remove(created.id).catch(() => {});
    openTabs.delete(created.id);
  }
}

async function runBatchJob(job) {
  const { bridgeBase, urls, fullPage, tags, notes, skipExisting, clearOnComplete } = job;
  const tokenRef = { token: job.token || await pairBridge(bridgeBase) };
  state = {
    running: true,
    stopping: false,
    total: urls.length,
    processed: 0,
    saved: 0,
    skipped: 0,
    duplicates: 0,
    failed: 0,
    status: `Collecting ${urls.length} URL(s) in the background (${CHUNK_SIZE} workers)...`,
    statusKind: "muted",
    logs: [],
  };
  broadcastState();

  let workItems = urls.map((url, index) => ({ url, index }));
  if (skipExisting) {
    try {
      const check = await checkExistingUrls(bridgeBase, tokenRef, urls);
      const existing = check.existing || {};
      const remaining = [];
      for (const item of workItems) {
        if (Object.prototype.hasOwnProperty.call(existing, item.url)) {
          state.processed += 1;
          state.skipped += 1;
          appendLog(`${item.index + 1}/${urls.length} skipped (already captured #${existing[item.url]})`, "muted");
          if (clearOnComplete) {
            await ackQueued(bridgeBase, tokenRef, item.url);
          }
        } else {
          remaining.push(item);
        }
      }
      workItems = remaining;
    } catch (error) {
      // Fall back to full capture if pre-flight fails.
    }
  }

  let cursor = 0;
  async function worker() {
    while (!state.stopping) {
      const myIdx = cursor;
      cursor += 1;
      if (myIdx >= workItems.length) {
        return;
      }
      const entry = workItems[myIdx];
      try {
        const shot = await captureUrlInBackgroundTab(entry.url, fullPage);
        const result = await postBinaryCapture(
          bridgeBase,
          tokenRef,
          shot.bytes,
          shot.fullPage,
          shot.page,
          tags,
          notes,
        );
        if (result.status === "imported") {
          state.saved += 1;
          appendLog(`${entry.index + 1}/${urls.length} saved as #${result.id}`, "ok");
        } else {
          state.duplicates += 1;
          appendLog(`${entry.index + 1}/${urls.length} duplicate image of #${result.id}`, "muted");
        }
      } catch (error) {
        state.failed += 1;
        appendLog(`${entry.index + 1}/${urls.length} ${entry.url} — ${describe(error)}`, "error");
      } finally {
        state.processed += 1;
        if (clearOnComplete) {
          await ackQueued(bridgeBase, tokenRef, entry.url);
        }
        broadcastState();
      }
    }
  }

  const workerCount = Math.min(CHUNK_SIZE, Math.max(workItems.length, 0));
  await Promise.all(Array.from({ length: workerCount }, () => worker()));

  if (clearOnComplete && !state.stopping && state.processed >= urls.length) {
    await clearBridgeQueue(bridgeBase, tokenRef);
  }

  const stopped = state.stopping && state.processed < urls.length;
  state.running = false;
  state.stopping = false;
  state.status = stopped
    ? `Stopped after ${state.processed} of ${urls.length}: ${state.saved} saved, ${state.skipped} skipped, ${state.duplicates} duplicate, ${state.failed} failed.`
    : `Collected ${state.processed} URL(s): ${state.saved} saved, ${state.skipped} skipped, ${state.duplicates} duplicate, ${state.failed} failed.`;
  state.statusKind = state.failed ? "error" : stopped ? "muted" : "ok";
  broadcastState();
}

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  if (!message || typeof message.type !== "string") {
    return false;
  }
  if (message.type === "get-state") {
    sendResponse({ ok: true, state });
    return false;
  }
  if (message.type === "start-batch") {
    if (state.running) {
      sendResponse({ ok: false, error: "A batch capture is already running." });
      return false;
    }
    runBatchJob(message.job).catch((error) => {
      state.running = false;
      state.stopping = false;
      state.status = describe(error);
      state.statusKind = "error";
      broadcastState();
    });
    sendResponse({ ok: true, state });
    return false;
  }
  if (message.type === "stop-batch") {
    if (state.running) {
      state.stopping = true;
      state.status = "Stopping after active tabs finish...";
      state.statusKind = "muted";
      broadcastState();
    }
    sendResponse({ ok: true, state });
    return false;
  }
  return false;
});
