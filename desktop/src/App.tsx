import { useCallback, useEffect, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { open, ask } from "@tauri-apps/plugin-dialog";
import { withPendingRemovals } from "./screenUpdates";

interface Provenance {
  source_url?: string | null;
  captured_at?: string | null;
  notes?: string | null;
}

interface ScreenRecord {
  id: number;
  relative_path: string;
  sha256: string;
  app?: string | null;
  flow?: string | null;
  platform?: string | null;
  screen?: string | null;
  notes?: string | null;
  width?: number | null;
  height?: number | null;
  file_type?: string | null;
  tags: string[];
  provenance?: Provenance[];
}

interface Facets {
  apps: string[];
  flows: string[];
  platforms: string[];
  tags: string[];
}

interface ScreensResponse {
  root: string;
  total: number;
  screens: ScreenRecord[];
  facets: Facets;
}

interface AppState {
  library_root: string | null;
  gallery_port: number | null;
  capture_running: boolean;
  capture_port: number;
  repo_root: string;
}

interface ImportResponse {
  folder: string;
  counts: Record<string, number>;
  results: Array<{ status: string; name: string; detail: string }>;
}

interface BridgeStatus {
  running: boolean;
  port?: number;
  queued: number;
  captures: number;
  last_capture_at?: string | null;
  last_url?: string | null;
}

interface DuplicateGroup {
  source_url: string;
  keep: number;
  remove: number[];
}

interface DuplicateReport {
  groups: DuplicateGroup[];
  duplicates: number;
}

const IDLE_BRIDGE: BridgeStatus = { running: false, queued: 0, captures: 0 };

function normalizeUrl(raw: string): string | null {
  const value = raw.trim();
  if (!value) return null;
  const withScheme = /^[a-z][a-z0-9+.-]*:\/\//i.test(value) ? value : `https://${value}`;
  try {
    const parsed = new URL(withScheme);
    if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return null;
    return parsed.href;
  } catch {
    return null;
  }
}

// Each card decodes a full PNG, so the grid mounts a page at a time instead of
// every screenshot in the library.
const PAGE_SIZE = 24;

function ScreenThumb({ id, label, cache, onLoad }: {
  id: number;
  label: string;
  cache: Record<number, string>;
  onLoad: (id: number) => void;
}) {
  useEffect(() => {
    if (!cache[id]) {
      onLoad(id);
    }
  }, [id, cache, onLoad]);

  if (!cache[id]) {
    return <div className="thumb-placeholder">Loading #{id}...</div>;
  }
  return <img src={cache[id]} alt={label} className="thumb-img" />;
}

export default function App() {
  const [appState, setAppState] = useState<AppState | null>(null);
  const [screens, setScreens] = useState<ScreenRecord[]>([]);
  const [total, setTotal] = useState(0);
  const [facets, setFacets] = useState<Facets>({ apps: [], flows: [], platforms: [], tags: [] });
  const [imageCache, setImageCache] = useState<Record<number, string>>({});
  // Dedupe drops rows immediately; keep polled refreshes from flashing them back.
  const pendingRemovals = useRef<Set<number>>(new Set());

  const [q, setQ] = useState("");
  const [fts, setFts] = useState(false);
  const [appFilter, setAppFilter] = useState("");
  const [platformFilter, setPlatformFilter] = useState("");
  const [flowFilter, setFlowFilter] = useState("");
  const [tagFilter, setTagFilter] = useState("");
  const [visibleCount, setVisibleCount] = useState(PAGE_SIZE);
  const gridSentinel = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    setVisibleCount(PAGE_SIZE);
  }, [q, fts, appFilter, platformFilter, flowFilter, tagFilter]);

  useEffect(() => {
    const node = gridSentinel.current;
    if (!node) return;
    const observer = new IntersectionObserver(
      (entries) => {
        if (!entries.some((entry) => entry.isIntersecting)) return;
        setVisibleCount((count) => (count < screens.length ? count + PAGE_SIZE : count));
      },
      { rootMargin: "600px 0px" }
    );
    observer.observe(node);
    return () => observer.disconnect();
  }, [screens.length, visibleCount]);

  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [compareIds, setCompareIds] = useState<number[]>([]);
  const [comparing, setComparing] = useState(false);

  const [editForm, setEditForm] = useState({
    app: "",
    flow: "",
    platform: "",
    screen: "",
    tags: "",
    notes: "",
    source_url: "",
  });

  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [cleanupMsg, setCleanupMsg] = useState<string | null>(null);
  const [dedupeReport, setDedupeReport] = useState<DuplicateReport | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [captureUrl, setCaptureUrl] = useState("");
  const [captureWindowOpen, setCaptureWindowOpen] = useState(false);
  const [batchUrls, setBatchUrls] = useState("");
  const [batchFull, setBatchFull] = useState(false);
  const [batchTags, setBatchTags] = useState("");
  const [batchNotes, setBatchNotes] = useState("");
  const [bridge, setBridge] = useState<BridgeStatus>(IDLE_BRIDGE);

  const loadImage = useCallback(async (id: number) => {
    try {
      const dataUrl = await invoke<string>("get_screen_image", { id });
      setImageCache((prev) => ({ ...prev, [id]: dataUrl }));
    } catch {
      // Ignore missing image previews in grid
    }
  }, []);

  const refreshScreens = useCallback(async () => {
    const params = new URLSearchParams();
    if (q.trim()) params.set("q", q.trim());
    if (fts) params.set("fts", "1");
    if (appFilter) params.set("app", appFilter);
    if (platformFilter) params.set("platform", platformFilter);
    if (flowFilter) params.set("flow", flowFilter);
    if (tagFilter) params.set("tag", tagFilter);

    try {
      const data = await invoke<ScreensResponse>("fetch_screens", {
        query: params.toString(),
      });
      const visible = withPendingRemovals(
        { screens: data.screens, total: data.total },
        pendingRemovals.current
      );
      setScreens(visible.screens);
      setTotal(visible.total);
      setFacets(data.facets);
      setErrorMsg(null);
    } catch (err) {
      setErrorMsg(String(err));
    }
  }, [q, fts, appFilter, platformFilter, flowFilter, tagFilter]);

  useEffect(() => {
    (async () => {
      try {
        const state = await invoke<AppState>("init_app_state");
        setAppState(state);
        if (state.gallery_port) {
          await refreshScreens();
        }
      } catch (err) {
        setErrorMsg(String(err));
      }
    })();
  }, []);

  useEffect(() => {
    if (appState?.gallery_port) {
      refreshScreens();
    }
  }, [appState?.gallery_port, refreshScreens]);

  const refreshBridge = useCallback(async () => {
    if (!appState?.capture_running) {
      setBridge(IDLE_BRIDGE);
      return;
    }
    try {
      setBridge(await invoke<BridgeStatus>("capture_bridge_status"));
    } catch {
      setBridge(IDLE_BRIDGE);
    }
  }, [appState?.capture_running]);

  useEffect(() => {
    if (!appState?.gallery_port || !appState?.capture_running) return;
    refreshBridge();
    const timer = window.setInterval(() => {
      refreshScreens();
      refreshBridge();
    }, 2500);
    return () => window.clearInterval(timer);
  }, [appState?.gallery_port, appState?.capture_running, refreshScreens, refreshBridge]);

  const selectedScreen = screens.find((s) => s.id === selectedId) ?? null;

  useEffect(() => {
    if (!dedupeReport) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setDedupeReport(null);
        setStatusMsg("Duplicate removal cancelled.");
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [dedupeReport]);

  useEffect(() => {
    if (selectedScreen) {
      setEditForm({
        app: selectedScreen.app ?? "",
        flow: selectedScreen.flow ?? "",
        platform: selectedScreen.platform ?? "",
        screen: selectedScreen.screen ?? "",
        tags: selectedScreen.tags.join(", "),
        notes: selectedScreen.notes ?? "",
        source_url: selectedScreen.provenance?.[0]?.source_url ?? "",
      });
      if (!imageCache[selectedScreen.id]) {
        loadImage(selectedScreen.id);
      }
    }
  }, [selectedScreen, imageCache, loadImage]);

  async function handleChooseLibrary(createIfMissing: boolean) {
    const chosen = await open({ directory: true, multiple: false, title: "Select ScreenAtlas Library Folder" });
    if (!chosen || typeof chosen !== "string") return;
    setBusy(true);
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      const state = await invoke<AppState>("open_library", {
        root: chosen,
        createIfMissing,
      });
      setAppState(state);
      setImageCache({});
      setSelectedId(null);
      setCompareIds([]);
      setStatusMsg(`Opened library: ${chosen}`);
    } catch (err) {
      setErrorMsg(String(err));
    } finally {
      setBusy(false);
    }
  }

  async function handleOpenCaptureUrl(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setErrorMsg(null);
    try {
      await invoke("open_capture_window", { url: captureUrl });
      setCaptureWindowOpen(true);
      setStatusMsg("Opened capture window. Navigate to any page, then click Capture Viewport or Capture Full Page.");
    } catch (err) {
      setErrorMsg(String(err));
    } finally {
      setBusy(false);
    }
  }

  async function handleCaptureWebview(fullPage: boolean) {
    setBusy(true);
    setErrorMsg(null);
    try {
      const res = await invoke<{ status?: string; screenshot_id?: number }>("capture_webview", {
        fullPage,
      });
      setStatusMsg(
        res.status === "duplicate"
          ? `Already in library as Screenshot #${res.screenshot_id}`
          : `Captured ${fullPage ? "full page" : "viewport"} as Screenshot #${res.screenshot_id}`
      );
      await refreshScreens();
    } catch (err) {
      setErrorMsg(String(err));
    } finally {
      setBusy(false);
    }
  }

  async function handleSendBatch(e: React.FormEvent) {
    e.preventDefault();
    const lines = batchUrls.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
    const urls: string[] = [];
    for (const line of lines) {
      const normalized = normalizeUrl(line);
      if (!normalized) {
        setErrorMsg(`Not an http:// or https:// URL: ${line}`);
        return;
      }
      if (!urls.includes(normalized)) urls.push(normalized);
    }
    if (urls.length === 0) {
      setErrorMsg("Enter at least one URL to send to the extension.");
      return;
    }
    setBusy(true);
    setErrorMsg(null);
    try {
      const tags = batchTags.split(",").map((tag) => tag.trim()).filter(Boolean);
      const res = await invoke<{ queued: number }>("queue_capture_urls", {
        urls,
        fullPage: batchFull,
        tags,
        notes: batchNotes.trim() || null,
      });
      setStatusMsg(
        `Sent ${res.queued} URL(s). Open the ScreenAtlas extension popup and click Capture queue.`
      );
      await refreshBridge();
    } catch (err) {
      setErrorMsg(String(err));
    } finally {
      setBusy(false);
    }
  }

  async function handleImportFolder() {
    const chosen = await open({ directory: true, multiple: false, title: "Select Folder of PNGs to Import" });
    if (!chosen || typeof chosen !== "string") return;
    setBusy(true);
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      const res = await invoke<ImportResponse>("import_folder", { folder: chosen });
      setStatusMsg(
        `Imported ${res.counts.imported ?? 0}, duplicates ${res.counts.duplicate ?? 0}, skipped ${res.counts.skipped ?? 0}, failed ${res.counts.failed ?? 0}`
      );
      await refreshScreens();
    } catch (err) {
      setErrorMsg(String(err));
    } finally {
      setBusy(false);
    }
  }

  async function handleToggleCapture() {
    if (!appState) return;
    setBusy(true);
    setErrorMsg(null);
    try {
      const next = await invoke<AppState>("toggle_capture", {
        enable: !appState.capture_running,
      });
      setAppState(next);
      setStatusMsg(
        next.capture_running
          ? `Browser capture bridge listening on 127.0.0.1:${next.capture_port}`
          : "Browser capture bridge stopped"
      );
    } catch (err) {
      setErrorMsg(String(err));
    } finally {
      setBusy(false);
    }
  }

  async function handleSaveMetadata(e: React.FormEvent) {
    e.preventDefault();
    if (!selectedScreen) return;
    setBusy(true);
    setErrorMsg(null);
    try {
      await invoke("update_screen", {
        id: selectedScreen.id,
        payload: {
          app: editForm.app,
          flow: editForm.flow,
          platform: editForm.platform,
          screen: editForm.screen,
          tags: editForm.tags,
          notes: editForm.notes,
          source_url: editForm.source_url,
        },
      });
      setStatusMsg(`Saved metadata for #${selectedScreen.id}`);
      await refreshScreens();
    } catch (err) {
      setErrorMsg(String(err));
    } finally {
      setBusy(false);
    }
  }

  async function handleDeleteScreen() {
    if (!selectedScreen) return;
    const approved = await ask(
      `Delete screenshot #${selectedScreen.id} and its managed image file? This cannot be undone.`,
      { title: "Delete screenshot", kind: "warning", okLabel: "Delete", cancelLabel: "Cancel" }
    );
    if (!approved) return;
    setErrorMsg(null);
    const deletedId = selectedScreen.id;
    const wasVisible = screens.some((screen) => screen.id === deletedId);

    // Drop the row now; the catalog and file cleanup finish in the background.
    pendingRemovals.current.add(deletedId);
    setScreens((prev) => prev.filter((screen) => screen.id !== deletedId));
    setTotal((prev) => Math.max(0, prev - (wasVisible ? 1 : 0)));
    setSelectedId(null);
    setCompareIds((prev) => prev.filter((item) => item !== deletedId));
    setImageCache((prev) => {
      const next = { ...prev };
      delete next[deletedId];
      return next;
    });
    setCleanupMsg(`Deleting screenshot #${deletedId} and its image file…`);

    try {
      const res = await invoke<{ file_removed: boolean }>("delete_screen", { id: deletedId });
      setStatusMsg(
        res.file_removed
          ? `Deleted screenshot #${deletedId} and its image file.`
          : `Deleted screenshot #${deletedId}; its image file was already gone.`
      );
    } catch (err) {
      setErrorMsg(String(err));
    } finally {
      pendingRemovals.current.delete(deletedId);
      setCleanupMsg(null);
      await refreshScreens();
    }
  }

  async function handleRemoveDuplicates() {
    if (!appState?.gallery_port || busy) return;
    setBusy(true);
    setErrorMsg(null);
    try {
      const report = await invoke<DuplicateReport>("find_duplicates");
      if (report.groups.length === 0) {
        setStatusMsg("No duplicate source URLs found.");
        return;
      }
      // Review each affected source URL in-app before anything is deleted.
      setDedupeReport(report);
    } catch (err) {
      setErrorMsg(String(err));
    } finally {
      setBusy(false);
    }
  }

  async function confirmDuplicateRemoval() {
    const report = dedupeReport;
    if (!report) return;
    setDedupeReport(null);
    setErrorMsg(null);

    // Apply the visible result right away. Only the removed thumbnails leave the
    // cache, so the rest of the grid does not reload.
    const removeIds = new Set(report.groups.flatMap((group) => group.remove));
    for (const id of removeIds) pendingRemovals.current.add(id);
    const visibleRemovals = screens.filter((screen) => removeIds.has(screen.id)).length;
    setScreens((prev) => prev.filter((screen) => !removeIds.has(screen.id)));
    setTotal((prev) => Math.max(0, prev - visibleRemovals));
    setImageCache((prev) => {
      const next = { ...prev };
      for (const id of removeIds) delete next[id];
      return next;
    });
    if (selectedId !== null && removeIds.has(selectedId)) setSelectedId(null);
    setCompareIds((prev) => prev.filter((id) => !removeIds.has(id)));
    setCleanupMsg(`Removing ${report.duplicates} duplicate(s) in the background…`);
    setStatusMsg(
      `Removed ${report.duplicates} duplicate(s). Cleaning up catalog rows and image files in the background…`
    );

    try {
      const res = await invoke<{ removed: number[] }>("remove_duplicates");
      setStatusMsg(
        `Removed ${res.removed?.length ?? report.duplicates} duplicate screenshot(s).`
      );
    } catch (err) {
      setErrorMsg(String(err));
    } finally {
      pendingRemovals.current.clear();
      setCleanupMsg(null);
      await refreshScreens();
    }
  }

  function toggleCompareId(id: number) {
    setCompareIds((prev) =>
      prev.includes(id) ? prev.filter((item) => item !== id) : [...prev, id]
    );
  }

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand-group">
          <strong>ScreenAtlas</strong>
          <span className="pill">Local-first · Loopback only</span>
          {appState?.library_root ? (
            <span className="lib-path" title={appState.library_root}>
              {appState.library_root}
            </span>
          ) : (
            <span className="muted">No library open</span>
          )}
        </div>
        <div className="topbar-actions">
          <button onClick={() => handleChooseLibrary(false)} disabled={busy}>
            Open Library
          </button>
          <button className="secondary" onClick={() => handleChooseLibrary(true)} disabled={busy}>
            New Library
          </button>
          <button
            className="secondary"
            onClick={handleRemoveDuplicates}
            disabled={busy || !appState?.gallery_port}
          >
            Remove Duplicates
          </button>
          <button
            className="secondary"
            onClick={handleImportFolder}
            disabled={busy || !appState?.gallery_port}
          >
            Import PNG Folder
          </button>
          <button
            className={appState?.capture_running ? "active-toggle" : "secondary"}
            onClick={handleToggleCapture}
            disabled={busy || !appState?.library_root}
          >
            {appState?.capture_running ? "Capture Bridge: ON" : "Capture Bridge: OFF"}
          </button>
        </div>
      </header>

      {errorMsg && <div className="banner error">{errorMsg}</div>}
      {cleanupMsg && (
        <div className="banner working" role="status" aria-live="polite">
          <span className="spinner" aria-hidden="true" />
          {cleanupMsg}
        </div>
      )}
      {statusMsg && <div className="banner notice">{statusMsg}</div>}

      {!appState?.gallery_port ? (
        <main className="empty-state">
          <h2>Open or create a local ScreenAtlas library</h2>
          <p>
            All screenshots, metadata, and search stay on your machine. Nothing is uploaded or sent
            to external services.
          </p>
          <div className="empty-actions">
            <button onClick={() => handleChooseLibrary(false)}>Open Existing Library</button>
            <button className="secondary" onClick={() => handleChooseLibrary(true)}>
              Initialize New Library
            </button>
          </div>
        </main>
      ) : (
        <main className="workspace">
          <form className="filters-bar" onSubmit={handleOpenCaptureUrl}>
            <input
              type="text"
              inputMode="url"
              autoComplete="off"
              spellCheck={false}
              placeholder="example.com — opens in the built-in capture window"
              value={captureUrl}
              onChange={(e) => setCaptureUrl(e.target.value)}
              style={{ minWidth: "260px", flex: 1 }}
            />
            <button type="submit" disabled={busy}>
              Open URL
            </button>
            <button
              type="button"
              className="secondary"
              onClick={() => handleCaptureWebview(false)}
              disabled={busy || !captureWindowOpen}
            >
              Capture Viewport
            </button>
            <button
              type="button"
              className="secondary"
              onClick={() => handleCaptureWebview(true)}
              disabled={busy || !captureWindowOpen}
            >
              Capture Full Page
            </button>
          </form>

          <section className="capture-panel">
            <div className="capture-panel-head">
              <strong>Batch capture</strong>
              <span className={bridge.running ? "bridge-state on" : "bridge-state"}>
                {bridge.running
                  ? `Bridge ON · port ${bridge.port ?? appState?.capture_port} · ` +
                    `${bridge.queued} queued · ${bridge.captures} received`
                  : "Bridge OFF — turn it on, then send URLs"}
              </span>
            </div>
            <form onSubmit={handleSendBatch} className="capture-form">
              <textarea
                rows={3}
                spellCheck={false}
                placeholder={"One URL per line\nexample.com/pricing\nexample.com/login"}
                value={batchUrls}
                onChange={(e) => setBatchUrls(e.target.value)}
              />
              <div className="filters-bar">
                <select
                  value={batchFull ? "full" : "viewport"}
                  onChange={(e) => setBatchFull(e.target.value === "full")}
                >
                  <option value="viewport">Viewport</option>
                  <option value="full">Full page</option>
                </select>
                <input
                  placeholder="Tags (comma-separated)"
                  value={batchTags}
                  onChange={(e) => setBatchTags(e.target.value)}
                />
                <input
                  placeholder="Notes for every capture"
                  value={batchNotes}
                  onChange={(e) => setBatchNotes(e.target.value)}
                />
                <button type="submit" disabled={busy || !bridge.running}>
                  Send to extension
                </button>
              </div>
            </form>
            <p className="fine">
              Open the ScreenAtlas extension popup and click <strong>Capture queue</strong> to
              capture these URLs. Any number of URLs works because the extension opens three
              tabs at a time, shows progress, and resumes after a closed popup. If the bridge
              port above is not 8766, enter that port in the popup's Bridge field.
              Page metadata fills any blank app, screen, platform, notes, and tag fields.
            </p>
          </section>

          <section className="filters-bar">
            <input
              type="search"
              placeholder="Search metadata and notes..."
              value={q}
              onChange={(e) => setQ(e.target.value)}
            />
            <label className="inline-check">
              <input type="checkbox" checked={fts} onChange={(e) => setFts(e.target.checked)} />
              FTS5
            </label>
            <select value={appFilter} onChange={(e) => setAppFilter(e.target.value)}>
              <option value="">All apps</option>
              {facets.apps.map((v) => (
                <option key={v} value={v}>
                  {v}
                </option>
              ))}
            </select>
            <select value={platformFilter} onChange={(e) => setPlatformFilter(e.target.value)}>
              <option value="">All platforms</option>
              {facets.platforms.map((v) => (
                <option key={v} value={v}>
                  {v}
                </option>
              ))}
            </select>
            <select value={flowFilter} onChange={(e) => setFlowFilter(e.target.value)}>
              <option value="">All flows</option>
              {facets.flows.map((v) => (
                <option key={v} value={v}>
                  {v}
                </option>
              ))}
            </select>
            <select value={tagFilter} onChange={(e) => setTagFilter(e.target.value)}>
              <option value="">All tags</option>
              {facets.tags.map((v) => (
                <option key={v} value={v}>
                  {v}
                </option>
              ))}
            </select>
            <button
              className="secondary"
              onClick={() => refreshScreens()}
              disabled={busy}
            >
              Refresh
            </button>
            <button
              className="secondary"
              onClick={() => {
                setQ("");
                setFts(false);
                setAppFilter("");
                setPlatformFilter("");
                setFlowFilter("");
                setTagFilter("");
              }}
            >
              Reset
            </button>
            {compareIds.length >= 2 && (
              <button onClick={() => setComparing((c) => !c)}>
                {comparing ? "Exit Compare" : `Compare (${compareIds.length})`}
              </button>
            )}
            <span className="muted count-label">
              {screens.length} of {total}
            </span>
          </section>

          {comparing && compareIds.length >= 2 ? (
            <section className="compare-grid">
              {screens
                .filter((s) => compareIds.includes(s.id))
                .map((s) => (
                  <div key={s.id} className="compare-card">
                    <div className="compare-header">
                      <strong>
                        #{s.id} {s.app || "Untitled"} {s.screen ? `· ${s.screen}` : ""}
                      </strong>
                      <button className="secondary" onClick={() => toggleCompareId(s.id)}>
                        Remove
                      </button>
                    </div>
                    <ScreenThumb
                      id={s.id}
                      label={s.screen || s.relative_path}
                      cache={imageCache}
                      onLoad={loadImage}
                    />
                    <div className="compare-meta">
                      <div>Platform: {s.platform || "—"} · Flow: {s.flow || "—"}</div>
                      <div>Tags: {s.tags.length ? s.tags.join(", ") : "—"}</div>
                      <div>Notes: {s.notes || "—"}</div>
                    </div>
                  </div>
                ))}
            </section>
          ) : (
            <div className="content-split">
              <section className="grid">
                {screens.slice(0, visibleCount).map((s) => (
                  <div
                    key={s.id}
                    className={`card ${selectedId === s.id ? "selected" : ""}`}
                    onClick={() => setSelectedId(s.id)}
                  >
                    <ScreenThumb
                      id={s.id}
                      label={s.screen || s.relative_path}
                      cache={imageCache}
                      onLoad={loadImage}
                    />
                    <div className="card-meta">
                      <div className="card-title-row">
                        <strong>{s.app || `Screenshot #${s.id}`}</strong>
                        <input
                          type="checkbox"
                          title="Select for comparison"
                          checked={compareIds.includes(s.id)}
                          onClick={(e) => e.stopPropagation()}
                          onChange={() => toggleCompareId(s.id)}
                        />
                      </div>
                      <div className="muted">
                        {[s.screen, s.platform, s.flow].filter(Boolean).join(" · ") || s.relative_path}
                      </div>
                      {s.tags.length > 0 && (
                        <div className="tag-row">
                          {s.tags.map((t) => (
                            <span key={t} className="tag">
                              {t}
                            </span>
                          ))}
                        </div>
                      )}
                    </div>
                  </div>
                ))}
                {visibleCount < screens.length && (
                  <div className="grid-sentinel" ref={gridSentinel}>
                    <button
                      className="secondary"
                      onClick={() => setVisibleCount((count) => count + PAGE_SIZE)}
                    >
                      Load more ({screens.length - visibleCount} left)
                    </button>
                  </div>
                )}
                {screens.length === 0 && (
                  <div className="muted empty-grid">
                    No screenshots match. Use <strong>Import PNG Folder</strong> or the browser
                    capture bridge to add screenshots.
                  </div>
                )}
              </section>

              {selectedScreen && (
                <aside className="detail-panel">
                  <div className="detail-header">
                    <h3>Screenshot #{selectedScreen.id}</h3>
                    <div className="detail-actions">
                      <button className="danger" onClick={handleDeleteScreen} disabled={busy}>
                        Delete
                      </button>
                      <button className="secondary" onClick={() => setSelectedId(null)}>
                        Close
                      </button>
                    </div>
                  </div>
                  <ScreenThumb
                    id={selectedScreen.id}
                    label={selectedScreen.screen || selectedScreen.relative_path}
                    cache={imageCache}
                    onLoad={loadImage}
                  />
                  <div className="muted small-meta">
                    {selectedScreen.width}×{selectedScreen.height} px · {selectedScreen.relative_path}
                  </div>
                  <form onSubmit={handleSaveMetadata} className="edit-form">
                    <label>
                      App
                      <input
                        value={editForm.app}
                        onChange={(e) => setEditForm({ ...editForm, app: e.target.value })}
                      />
                    </label>
                    <label>
                      Screen
                      <input
                        value={editForm.screen}
                        onChange={(e) => setEditForm({ ...editForm, screen: e.target.value })}
                      />
                    </label>
                    <label>
                      Platform
                      <input
                        value={editForm.platform}
                        onChange={(e) => setEditForm({ ...editForm, platform: e.target.value })}
                      />
                    </label>
                    <label>
                      Flow
                      <input
                        value={editForm.flow}
                        onChange={(e) => setEditForm({ ...editForm, flow: e.target.value })}
                      />
                    </label>
                    <label>
                      Tags (comma-separated)
                      <input
                        value={editForm.tags}
                        onChange={(e) => setEditForm({ ...editForm, tags: e.target.value })}
                      />
                    </label>
                    <label>
                      Source URL
                      <input
                        value={editForm.source_url}
                        onChange={(e) => setEditForm({ ...editForm, source_url: e.target.value })}
                      />
                    </label>
                    <label>
                      Notes
                      <textarea
                        value={editForm.notes}
                        onChange={(e) => setEditForm({ ...editForm, notes: e.target.value })}
                      />
                    </label>
                    <button type="submit" disabled={busy}>
                      Save Metadata
                    </button>
                  </form>
                </aside>
              )}
            </div>
          )}
        </main>
      )}

      {dedupeReport && (
        <div
          className="modal-backdrop"
          role="presentation"
          onClick={(event) => {
            if (event.target === event.currentTarget) {
              setDedupeReport(null);
              setStatusMsg("Duplicate removal cancelled.");
            }
          }}
        >
          <div className="modal" role="dialog" aria-modal="true" aria-labelledby="dedupe-title">
            <div className="modal-head">
              <h2 id="dedupe-title">Remove duplicates</h2>
              <p className="muted">
                {dedupeReport.duplicates} screenshot(s) across {dedupeReport.groups.length} source
                URL(s) will be deleted. The oldest capture of each URL is kept.
              </p>
            </div>
            <ul className="dup-list">
              {dedupeReport.groups.map((group) => (
                <li key={group.source_url} className="dup-group">
                  <span className="dup-url" title={group.source_url}>
                    {group.source_url}
                  </span>
                  <span className="dup-ids">
                    <span className="pill keep">keep #{group.keep}</span>
                    <span className="pill remove">remove #{group.remove.join(", #")}</span>
                  </span>
                </li>
              ))}
            </ul>
            <div className="modal-actions">
              <button
                className="secondary"
                onClick={() => {
                  setDedupeReport(null);
                  setStatusMsg("Duplicate removal cancelled.");
                }}
                autoFocus
              >
                Cancel
              </button>
              <button className="danger" onClick={confirmDuplicateRemoval}>
                Delete {dedupeReport.duplicates} duplicate(s)
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
