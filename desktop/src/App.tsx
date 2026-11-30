import { useCallback, useEffect, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { open } from "@tauri-apps/plugin-dialog";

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

  const [q, setQ] = useState("");
  const [fts, setFts] = useState(false);
  const [appFilter, setAppFilter] = useState("");
  const [platformFilter, setPlatformFilter] = useState("");
  const [flowFilter, setFlowFilter] = useState("");
  const [tagFilter, setTagFilter] = useState("");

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
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [captureUrl, setCaptureUrl] = useState("https://");
  const [captureWindowOpen, setCaptureWindowOpen] = useState(false);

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
      setScreens(data.screens);
      setTotal(data.total);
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

  useEffect(() => {
    if (!appState?.gallery_port || !appState?.capture_running) return;
    const timer = window.setInterval(() => {
      refreshScreens();
    }, 2500);
    return () => window.clearInterval(timer);
  }, [appState?.gallery_port, appState?.capture_running, refreshScreens]);

  const selectedScreen = screens.find((s) => s.id === selectedId) ?? null;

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
              type="url"
              placeholder="https://example.com (open in built-in capture window)"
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
                {screens.map((s) => (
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
                    <button className="secondary" onClick={() => setSelectedId(null)}>
                      Close
                    </button>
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
    </div>
  );
}
