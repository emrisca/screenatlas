"use strict";

const DEFAULT_BRIDGE = "http://127.0.0.1:8766";
const MAX_FULL_PAGE_SIDE = 16000;
const MAX_TAGS = 20;
const MAX_COLLECTION_URLS = 25;
const COLLECTION_SETTLE_MS = 750;
const LOAD_TIMEOUT_MS = 30000;

const elements = {};
const openTabs = new Set();
let tab = null;
let token = null;
let collecting = false;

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

function setBusy(busy) {
  elements.connect.disabled = busy;
  elements.viewport.disabled = busy || !token;
  elements.full.disabled = busy || !token;
  elements.collect.disabled = busy || !token;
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

async function readPageIdentity(target, fallbackUrl) {
  const page = { url: fallbackUrl, title: "" };
  try {
    const evaluated = await chrome.debugger.sendCommand(target, "Runtime.evaluate", {
      expression: "JSON.stringify({ url: location.href, title: document.title || '' })",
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
    }
  } catch (error) {
    // Restricted pages can refuse evaluation; the supplied URL remains correct.
  }
  return page;
}

async function collectPage(url, full) {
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
    const page = await readPageIdentity(target, url);
    const image = await screenshotFromTarget(target, full);
    return { ...image, page };
  } finally {
    if (attached) {
      await chrome.debugger.detach(target).catch(() => {});
    }
    await chrome.tabs.remove(created.id).catch(() => {});
    openTabs.delete(created.id);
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

async function postCapture(image, page, retried) {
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
      tags: splitTags(elements.tags.value),
      notes: elements.notes.value.trim() || null,
    }),
  });
  if (response.status === 401 && !retried) {
    // The bridge was restarted and issued a new run token; pair once and retry.
    await connect();
    return postCapture(image, page, true);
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
    const result = await postCapture(image, { url: tab.url || "", title: tab.title || "" }, false);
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
  if (urls.length > MAX_COLLECTION_URLS) {
    throw new Error(`Collect at most ${MAX_COLLECTION_URLS} URLs at once.`);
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

async function collectUrls() {
  let urls;
  try {
    urls = parseUrls(elements.urls.value);
  } catch (error) {
    setStatus(describe(error), "error");
    return;
  }
  const full = elements.mode.value === "full";
  collecting = true;
  setBusy(true);
  elements.stop.disabled = false;
  elements.progress.textContent = "";
  appendProgress(`Collecting ${urls.length} URL(s) as ${full ? "full pages" : "viewports"}…`, "muted");
  let processed = 0;
  let saved = 0;
  let duplicates = 0;
  let failed = 0;
  for (const [index, url] of urls.entries()) {
    if (!collecting) {
      break;
    }
    processed += 1;
    appendProgress(`${index + 1}/${urls.length} ${url}`);
    try {
      const image = await collectPage(url, full);
      const result = await postCapture(image, image.page, false);
      if (result.status === "imported") {
        saved += 1;
        appendProgress(`saved as #${result.id}`, "ok");
      } else {
        duplicates += 1;
        appendProgress(`already in the library as #${result.id}`, "muted");
      }
    } catch (error) {
      failed += 1;
      appendProgress(describe(error), "error");
    }
  }
  const stopped = !collecting && processed < urls.length;
  collecting = false;
  setBusy(false);
  const summary = stopped
    ? `Stopped after ${processed} of ${urls.length} URL(s): ${saved} saved, ${duplicates} duplicate, ${failed} failed.`
    : `Collected ${processed} URL(s): ${saved} saved, ${duplicates} duplicate, ${failed} failed.`;
  setStatus(summary, failed ? "error" : stopped ? "muted" : "ok");
}

async function init() {
  for (const id of ["bridge", "tags", "notes", "viewport", "full", "connect", "status", "page",
                    "urls", "mode", "collect", "stop", "progress"]) {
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
  elements.stop.addEventListener("click", () => {
    collecting = false;
    elements.stop.disabled = true;
    setStatus("Stopping after the current page…", "muted");
  });
  setBusy(true);
  try {
    await loadTab();
    await connect();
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
