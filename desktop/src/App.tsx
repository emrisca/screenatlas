import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { invoke } from "@tauri-apps/api/core";
import { open, ask } from "@tauri-apps/plugin-dialog";
import { withPendingRemovals } from "./screenUpdates";
import {
  extractHost,
  folderBasename,
  formatDimensions,
  isTallCapture,
  normalizeUrl,
  stepSelection,
} from "./catalogUtils";
import type {
  AppState,
  BridgeStatus,
  CollectProgress,
  DuplicateReport,
  EditFormState,
  Facets,
  GridDensity,
  ImportResponse,
  ScreenRecord,
  ScreensResponse,
} from "./types";
import { ScreenThumb } from "./components/ScreenThumb";
import { Sidebar } from "./components/Sidebar";
import { CaptureDrawer } from "./components/CaptureDrawer";
import { InspectorPanel } from "./components/InspectorPanel";
import { LightboxModal } from "./components/LightboxModal";
import { DedupeModal } from "./components/DedupeModal";

const IDLE_BRIDGE: BridgeStatus = { running: false, queued: 0, captures: 0 };

// Each card decodes a full PNG, so the grid mounts a page at a time instead of
// every screenshot in the library.
const PAGE_SIZE = 24;

function isTypingTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  const tag = target.tagName;
  return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || target.isContentEditable;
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
  const searchInputRef = useRef<HTMLInputElement | null>(null);

  const [sidebarOpen, setSidebarOpen] = useState(true);
  const [captureOpen, setCaptureOpen] = useState(false);
  const [density, setDensity] = useState<GridDensity>("standard");
  const [compareFit, setCompareFit] = useState(false);
  const [lightboxOpen, setLightboxOpen] = useState(false);

  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [compareIds, setCompareIds] = useState<number[]>([]);
  const [comparing, setComparing] = useState(false);

  const [editForm, setEditForm] = useState<EditFormState>({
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
  const [batchRefresh, setBatchRefresh] = useState(false);
  const [collectProgress, setCollectProgress] = useState<CollectProgress | null>(null);
  const [bridge, setBridge] = useState<BridgeStatus>(IDLE_BRIDGE);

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

  useEffect(() => {
    if (!collectProgress?.running) return;
    let active = true;
    const timer = window.setInterval(async () => {
      try {
        const next = await invoke<CollectProgress>("headless_collect_status");
        if (!active) return;
        setCollectProgress(next);
        if (next.saved > 0) {
          refreshScreens();
        }
        if (!next.running) {
          if (next.error) {
            setErrorMsg(next.error);
          } else {
            setStatusMsg(
              `${next.stopped ? "Stopped" : "Headless batch finished"}: ${next.saved} saved, ${next.skipped_existing} skipped` +
                (next.duplicates ? `, ${next.duplicates} duplicate` : "") +
                (next.failed ? `, ${next.failed} failed` : "") +
                "."
            );
          }
          refreshScreens();
        }
      } catch (err) {
        if (active) setErrorMsg(String(err));
      }
    }, 900);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, [collectProgress?.running, refreshScreens]);

  const selectedScreen = useMemo(
    () => screens.find((s) => s.id === selectedId) ?? null,
    [screens, selectedId]
  );

  const orderedIds = useMemo(() => screens.map((s) => s.id), [screens]);
  const selectedIndex = selectedScreen ? orderedIds.indexOf(selectedScreen.id) : -1;
  const hasPrev = selectedIndex > 0;
  const hasNext = selectedIndex >= 0 && selectedIndex < orderedIds.length - 1;

  useEffect(() => {
    if (!selectedScreen) {
      setLightboxOpen(false);
      return;
    }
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
  }, [selectedScreen, imageCache, loadImage]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        searchInputRef.current?.focus();
        searchInputRef.current?.select();
        return;
      }

      if (event.key === "Escape") {
        if (lightboxOpen) {
          setLightboxOpen(false);
          return;
        }
        if (dedupeReport) {
          setDedupeReport(null);
          setStatusMsg("Duplicate removal cancelled.");
          return;
        }
        if (captureOpen) {
          setCaptureOpen(false);
          return;
        }
        if (selectedId !== null) {
          setSelectedId(null);
          return;
        }
      }

      if (isTypingTarget(event.target)) return;

      if (event.key === "/") {
        event.preventDefault();
        searchInputRef.current?.focus();
        return;
      }

      if (event.key === "ArrowLeft" && (selectedId !== null || lightboxOpen)) {
        event.preventDefault();
        const prev = stepSelection(orderedIds, selectedId, -1);
        if (prev !== null) setSelectedId(prev);
        return;
      }

      if (event.key === "ArrowRight" && (selectedId !== null || lightboxOpen)) {
        event.preventDefault();
        const next = stepSelection(orderedIds, selectedId, 1);
        if (next !== null) setSelectedId(next);
        return;
      }

      if (
        event.key === " " &&
        selectedScreen &&
        !(event.target instanceof HTMLButtonElement)
      ) {
        event.preventDefault();
        setLightboxOpen((openState) => !openState);
      }
    };

    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [lightboxOpen, dedupeReport, captureOpen, selectedId, selectedScreen, orderedIds]);

  const hasActiveFilters = Boolean(
    q.trim() || fts || appFilter || platformFilter || flowFilter || tagFilter
  );

  function resetFilters() {
    setQ("");
    setFts(false);
    setAppFilter("");
    setPlatformFilter("");
    setFlowFilter("");
    setTagFilter("");
    setComparing(false);
  }

  async function handleChooseLibrary(createIfMissing: boolean) {
    const chosen = await open({
      directory: true,
      multiple: false,
      title: "Select ScreenAtlas Library Folder",
    });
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
      setComparing(false);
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
      setStatusMsg(
        "Opened capture window. Navigate to any page, then click Capture Viewport or Capture Full Page."
      );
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

  function parseBatchInputs(): { urls: string[]; tags: string[]; notes: string | null } | null {
    const lines = batchUrls
      .split(/\r?\n/)
      .map((line) => line.trim())
      .filter(Boolean);
    const urls: string[] = [];
    for (const line of lines) {
      const normalized = normalizeUrl(line);
      if (!normalized) {
        setErrorMsg(`Not an http:// or https:// URL: ${line}`);
        return null;
      }
      if (!urls.includes(normalized)) urls.push(normalized);
    }
    if (urls.length === 0) {
      setErrorMsg("Enter at least one URL.");
      return null;
    }
    const tags = batchTags
      .split(",")
      .map((tag) => tag.trim())
      .filter(Boolean);
    return { urls, tags, notes: batchNotes.trim() || null };
  }

  async function handleCollectHeadless() {
    const parsed = parseBatchInputs();
    if (!parsed) return;
    setBusy(true);
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      const progress = await invoke<CollectProgress>("start_headless_collect", {
        urls: parsed.urls,
        fullPage: batchFull,
        tags: parsed.tags,
        notes: parsed.notes,
        refresh: batchRefresh,
      });
      setCollectProgress(progress);
      setStatusMsg(`Collecting ${parsed.urls.length} URL(s) headlessly...`);
    } catch (err) {
      setErrorMsg(String(err));
    } finally {
      setBusy(false);
    }
  }

  async function handleStopHeadless() {
    try {
      const progress = await invoke<CollectProgress>("stop_headless_collect");
      setCollectProgress(progress);
      setStatusMsg("Stopped headless batch collection.");
      await refreshScreens();
    } catch (err) {
      setErrorMsg(String(err));
    }
  }

  async function handleSendBatch(e: React.FormEvent) {
    e.preventDefault();
    const parsed = parseBatchInputs();
    if (!parsed) return;
    setBusy(true);
    setErrorMsg(null);
    try {
      const res = await invoke<{ queued: number }>("queue_capture_urls", {
        urls: parsed.urls,
        fullPage: batchFull,
        tags: parsed.tags,
        notes: parsed.notes,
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
    const chosen = await open({
      directory: true,
      multiple: false,
      title: "Select Folder of PNGs to Import",
    });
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
    setCompareIds((prev) => {
      const next = prev.includes(id) ? prev.filter((item) => item !== id) : [...prev, id];
      if (next.length < 2) setComparing(false);
      return next;
    });
  }

  const comparedScreens = useMemo(
    () => screens.filter((s) => compareIds.includes(s.id)),
    [screens, compareIds]
  );

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand-group">
          <div className="brand-mark">
            <svg className="brand-icon" viewBox="0 0 20 20" fill="none" aria-hidden="true">
              <rect x="2.5" y="2.5" width="6" height="6" rx="1" stroke="currentColor" strokeWidth="1.6" />
              <rect x="11.5" y="2.5" width="6" height="6" rx="1" stroke="currentColor" strokeWidth="1.6" />
              <rect x="2.5" y="11.5" width="6" height="6" rx="1" stroke="currentColor" strokeWidth="1.6" />
              <rect x="11.5" y="11.5" width="6" height="6" rx="1" fill="currentColor" opacity="0.85" />
            </svg>
            <span>ScreenAtlas</span>
          </div>

          <span className="divider-v" aria-hidden="true" />

          <button
            type="button"
            className="lib-switcher"
            onClick={() => handleChooseLibrary(false)}
            disabled={busy}
            title={appState?.library_root || "Open existing ScreenAtlas library"}
          >
            <span className={`local-dot ${appState?.gallery_port ? "live" : ""}`} />
            <span className="lib-name">{folderBasename(appState?.library_root)}</span>
          </button>

          <button
            type="button"
            className="ghost sm"
            onClick={() => handleChooseLibrary(true)}
            disabled={busy}
            title="Initialize a new library folder"
          >
            + New
          </button>
        </div>

        <div className="search-box">
          <svg className="search-icon" viewBox="0 0 16 16" fill="none" aria-hidden="true">
            <circle cx="7" cy="7" r="4.8" stroke="currentColor" strokeWidth="1.4" />
            <path d="M10.7 10.7L14 14" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
          </svg>
          <input
            ref={searchInputRef}
            type="search"
            placeholder="Search apps, notes, URLs, tags…"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            disabled={!appState?.gallery_port}
          />
          {q && (
            <button
              type="button"
              className="icon-clear"
              onClick={() => setQ("")}
              title="Clear search"
            >
              ✕
            </button>
          )}
          {!q && <span className="kbd-hint">/</span>}
          <button
            type="button"
            className={`fts-toggle ${fts ? "active" : ""}`}
            onClick={() => setFts((prev) => !prev)}
            title="Toggle SQLite FTS5 expression matching"
            disabled={!appState?.gallery_port}
          >
            FTS5
          </button>
        </div>

        <div className="topbar-actions">
          <button
            type="button"
            className={captureOpen ? "active-pill" : ""}
            onClick={() => setCaptureOpen((prev) => !prev)}
            disabled={!appState?.gallery_port}
          >
            + Capture
          </button>
          <button
            type="button"
            onClick={handleImportFolder}
            disabled={busy || !appState?.gallery_port}
          >
            Import PNG
          </button>
          <button
            type="button"
            onClick={handleRemoveDuplicates}
            disabled={busy || !appState?.gallery_port}
          >
            Dedupe
          </button>
          <button
            type="button"
            className={`bridge-btn ${appState?.capture_running ? "on" : ""}`}
            onClick={handleToggleCapture}
            disabled={busy || !appState?.library_root}
            title="Toggle loopback browser extension capture bridge"
          >
            <span className={`local-dot ${appState?.capture_running ? "live" : ""}`} />
            <span className="mono">
              {appState?.capture_running
                ? `Bridge :${appState.capture_port}${bridge.queued ? ` (${bridge.queued})` : ""}`
                : "Bridge OFF"}
            </span>
          </button>
        </div>
      </header>

      {(errorMsg || cleanupMsg || statusMsg) && (
        <div className="banner-stack">
          {errorMsg && (
            <div className="banner error" role="alert">
              <div className="banner-body">{errorMsg}</div>
              <button type="button" className="icon-clear" onClick={() => setErrorMsg(null)}>
                ✕
              </button>
            </div>
          )}
          {cleanupMsg && (
            <div className="banner working" role="status" aria-live="polite">
              <div className="banner-body">
                <span className="spinner" aria-hidden="true" />
                <span>{cleanupMsg}</span>
              </div>
            </div>
          )}
          {statusMsg && (
            <div className="banner notice" role="status">
              <div className="banner-body">{statusMsg}</div>
              <button type="button" className="icon-clear" onClick={() => setStatusMsg(null)}>
                ✕
              </button>
            </div>
          )}
        </div>
      )}

      {!appState?.gallery_port ? (
        <main className="empty-state-wrap">
          <div className="empty-state">
            <div className="empty-state-icon">
              <svg width="18" height="18" viewBox="0 0 20 20" fill="none" aria-hidden="true">
                <rect x="2.5" y="2.5" width="6" height="6" rx="1" stroke="currentColor" strokeWidth="1.6" />
                <rect x="11.5" y="2.5" width="6" height="6" rx="1" stroke="currentColor" strokeWidth="1.6" />
                <rect x="2.5" y="11.5" width="6" height="6" rx="1" stroke="currentColor" strokeWidth="1.6" />
                <rect x="11.5" y="11.5" width="6" height="6" rx="1" fill="currentColor" />
              </svg>
            </div>
            <h2>Open or create a local ScreenAtlas library</h2>
            <p>
              All screenshots, metadata, and search stay on your machine over loopback. Nothing is
              uploaded or sent to external services.
            </p>
            <div className="empty-actions">
              <button type="button" className="primary" onClick={() => handleChooseLibrary(false)}>
                Open Existing Library
              </button>
              <button type="button" onClick={() => handleChooseLibrary(true)}>
                Initialize New Library
              </button>
            </div>
          </div>
        </main>
      ) : (
        <div className="studio-body">
          {sidebarOpen && (
            <Sidebar
              facets={facets}
              total={total}
              shownCount={screens.length}
              hasActiveFilters={hasActiveFilters}
              appFilter={appFilter}
              platformFilter={platformFilter}
              flowFilter={flowFilter}
              tagFilter={tagFilter}
              compareCount={compareIds.length}
              comparing={comparing}
              onSelectApp={(val) => {
                setAppFilter(val);
                setComparing(false);
              }}
              onSelectPlatform={(val) => {
                setPlatformFilter(val);
                setComparing(false);
              }}
              onSelectFlow={(val) => {
                setFlowFilter(val);
                setComparing(false);
              }}
              onSelectTag={(val) => {
                setTagFilter(val);
                setComparing(false);
              }}
              onResetFilters={resetFilters}
              onToggleCompare={() => setComparing((c) => !c)}
              onClearCompare={() => {
                setCompareIds([]);
                setComparing(false);
              }}
            />
          )}

          <main className="main-pane">
            {captureOpen && (
              <CaptureDrawer
                appState={appState}
                bridge={bridge}
                busy={busy}
                captureUrl={captureUrl}
                captureWindowOpen={captureWindowOpen}
                batchUrls={batchUrls}
                batchFull={batchFull}
                batchTags={batchTags}
                batchNotes={batchNotes}
                batchRefresh={batchRefresh}
                collectProgress={collectProgress}
                onCaptureUrlChange={setCaptureUrl}
                onOpenCaptureUrl={handleOpenCaptureUrl}
                onCaptureWebview={handleCaptureWebview}
                onBatchUrlsChange={setBatchUrls}
                onBatchFullChange={setBatchFull}
                onBatchTagsChange={setBatchTags}
                onBatchNotesChange={setBatchNotes}
                onBatchRefreshChange={setBatchRefresh}
                onCollectHeadless={handleCollectHeadless}
                onStopHeadless={handleStopHeadless}
                onSendBatch={handleSendBatch}
                onToggleBridge={handleToggleCapture}
                onClose={() => setCaptureOpen(false)}
              />
            )}

            <div className="workspace-toolbar">
              <div className="toolbar-left">
                <button
                  type="button"
                  className="sm ghost"
                  onClick={() => setSidebarOpen((openState) => !openState)}
                  title={sidebarOpen ? "Hide sidebar" : "Show sidebar"}
                >
                  {sidebarOpen ? "◧ Hide" : "◧ Facets"}
                </button>
                <span className="divider-v" aria-hidden="true" />
                {!hasActiveFilters ? (
                  <span className="muted" style={{ fontSize: "12px" }}>
                    All screenshots
                  </span>
                ) : (
                  <>
                    {platformFilter && (
                      <button
                        type="button"
                        className="active-chip"
                        onClick={() => setPlatformFilter("")}
                      >
                        Platform: {platformFilter} ✕
                      </button>
                    )}
                    {appFilter && (
                      <button
                        type="button"
                        className="active-chip"
                        onClick={() => setAppFilter("")}
                      >
                        App: {appFilter} ✕
                      </button>
                    )}
                    {flowFilter && (
                      <button
                        type="button"
                        className="active-chip"
                        onClick={() => setFlowFilter("")}
                      >
                        Flow: {flowFilter} ✕
                      </button>
                    )}
                    {tagFilter && (
                      <button
                        type="button"
                        className="active-chip"
                        onClick={() => setTagFilter("")}
                      >
                        Tag: {tagFilter} ✕
                      </button>
                    )}
                    {q.trim() && (
                      <button type="button" className="active-chip" onClick={() => setQ("")}>
                        “{q.trim()}” ✕
                      </button>
                    )}
                    {fts && (
                      <button type="button" className="active-chip" onClick={() => setFts(false)}>
                        FTS5 ✕
                      </button>
                    )}
                    <button type="button" className="sm ghost" onClick={resetFilters}>
                      Clear all
                    </button>
                  </>
                )}
              </div>

              <div className="toolbar-right">
                {compareIds.length >= 2 && (
                  <button
                    type="button"
                    className={`sm ${comparing ? "accent" : "active-pill"}`}
                    onClick={() => setComparing((c) => !c)}
                  >
                    {comparing ? "Exit Compare" : `Compare (${compareIds.length})`}
                  </button>
                )}

                {!comparing && (
                  <div className="segmented" role="group" aria-label="Grid density">
                    <button
                      type="button"
                      className={density === "compact" ? "active" : ""}
                      onClick={() => setDensity("compact")}
                    >
                      S
                    </button>
                    <button
                      type="button"
                      className={density === "standard" ? "active" : ""}
                      onClick={() => setDensity("standard")}
                    >
                      M
                    </button>
                    <button
                      type="button"
                      className={density === "large" ? "active" : ""}
                      onClick={() => setDensity("large")}
                    >
                      L
                    </button>
                  </div>
                )}

                <button
                  type="button"
                  className="sm"
                  onClick={() => refreshScreens()}
                  disabled={busy}
                >
                  Refresh
                </button>
                <span className="count-label">
                  {screens.length}/{total}
                </span>
              </div>
            </div>

            <div className="canvas-scroll">
              {comparing && comparedScreens.length >= 2 ? (
                <section className="compare-workspace" aria-label="Reference comparison">
                  <div className="compare-banner">
                    <div style={{ display: "flex", alignItems: "center", gap: "10px" }}>
                      <strong>Comparing {comparedScreens.length} references</strong>
                      <span className="subtle" style={{ fontSize: "12px" }}>
                        Click any preview to inspect full width
                      </span>
                    </div>
                    <div style={{ display: "flex", alignItems: "center", gap: "8px" }}>
                      <div className="segmented">
                        <button
                          type="button"
                          className={!compareFit ? "active" : ""}
                          onClick={() => setCompareFit(false)}
                        >
                          Scroll Top
                        </button>
                        <button
                          type="button"
                          className={compareFit ? "active" : ""}
                          onClick={() => setCompareFit(true)}
                        >
                          Fit
                        </button>
                      </div>
                      <button type="button" className="sm" onClick={() => setComparing(false)}>
                        Back to Grid
                      </button>
                    </div>
                  </div>

                  <div className="compare-grid">
                    {comparedScreens.map((s) => (
                      <article key={s.id} className="compare-card">
                        <div className="compare-header">
                          <div style={{ display: "flex", alignItems: "center", gap: "6px", minWidth: 0 }}>
                            <span className="tag mono">#{s.id}</span>
                            <strong style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                              {s.app || "Untitled"}
                              {s.screen ? ` · ${s.screen}` : ""}
                            </strong>
                          </div>
                          <div style={{ display: "flex", gap: "4px" }}>
                            <button
                              type="button"
                              className="sm ghost"
                              onClick={() => {
                                setSelectedId(s.id);
                                setLightboxOpen(true);
                              }}
                            >
                              Expand
                            </button>
                            <button
                              type="button"
                              className="sm"
                              onClick={() => toggleCompareId(s.id)}
                            >
                              Remove
                            </button>
                          </div>
                        </div>

                        <div
                          className={`compare-stage ${compareFit ? "fit" : ""}`}
                          onClick={() => {
                            setSelectedId(s.id);
                            setLightboxOpen(true);
                          }}
                        >
                          <ScreenThumb
                            id={s.id}
                            label={s.screen || s.relative_path}
                            cache={imageCache}
                            onLoad={loadImage}
                          />
                        </div>

                        <dl className="compare-meta">
                          <dt>Platform</dt>
                          <dd>{s.platform || "—"}</dd>
                          <dt>Flow</dt>
                          <dd>{s.flow || "—"}</dd>
                          <dt>Size</dt>
                          <dd className="mono">{formatDimensions(s.width, s.height)} px</dd>
                          <dt>Tags</dt>
                          <dd>{s.tags.length ? s.tags.join(", ") : "—"}</dd>
                          <dt>Notes</dt>
                          <dd>{s.notes || "—"}</dd>
                        </dl>
                      </article>
                    ))}
                  </div>
                </section>
              ) : (
                <section className={`grid ${density === "standard" ? "" : density}`}>
                  {screens.slice(0, visibleCount).map((s) => {
                    const checked = compareIds.includes(s.id);
                    const host = extractHost(s.provenance?.[0]?.source_url);
                    const subtitle =
                      [s.screen, s.platform, s.flow].filter(Boolean).join(" · ") ||
                      host ||
                      s.relative_path;
                    const visibleTags = s.tags.slice(0, 3);
                    const extraTags = s.tags.length - visibleTags.length;
                    const tall = isTallCapture(s.width, s.height);

                    return (
                      <article
                        key={s.id}
                        className={`card ${selectedId === s.id ? "selected" : ""}`}
                        onClick={() => setSelectedId(s.id)}
                        onDoubleClick={() => {
                          setSelectedId(s.id);
                          setLightboxOpen(true);
                        }}
                      >
                        <div className="card-stage">
                          <ScreenThumb
                            id={s.id}
                            label={s.screen || s.relative_path}
                            cache={imageCache}
                            onLoad={loadImage}
                          />
                          <span className="card-badge-id">#{s.id}</span>
                          <label
                            className={`card-compare-check ${checked ? "checked" : ""}`}
                            title="Select for comparison"
                            onClick={(e) => e.stopPropagation()}
                          >
                            <input
                              type="checkbox"
                              checked={checked}
                              onChange={() => toggleCompareId(s.id)}
                            />
                            {checked ? "✓" : ""}
                          </label>
                          {s.width && s.height && (
                            <span className="card-dim-badge">
                              {tall ? "FULL · " : ""}
                              {formatDimensions(s.width, s.height)}
                            </span>
                          )}
                        </div>

                        <div className="card-meta">
                          <div className="card-title-row">
                            <span className="card-title">{s.app || `Screenshot #${s.id}`}</span>
                          </div>
                          <div className="card-sub" title={subtitle}>
                            {subtitle}
                          </div>
                          {visibleTags.length > 0 && (
                            <div className="tag-row">
                              {visibleTags.map((t) => (
                                <span key={t} className="tag">
                                  {t}
                                </span>
                              ))}
                              {extraTags > 0 && <span className="tag mono">+{extraTags}</span>}
                            </div>
                          )}
                        </div>
                      </article>
                    );
                  })}

                  {visibleCount < screens.length && (
                    <div className="grid-sentinel" ref={gridSentinel}>
                      <button
                        type="button"
                        onClick={() => setVisibleCount((count) => count + PAGE_SIZE)}
                      >
                        Load more ({screens.length - visibleCount} remaining)
                      </button>
                    </div>
                  )}

                  {screens.length === 0 && (
                    <div className="empty-grid">
                      No screenshots match the current filters. Use <strong>+ Capture</strong> or{" "}
                      <strong>Import PNG</strong> to add references.
                    </div>
                  )}
                </section>
              )}
            </div>
          </main>

          {selectedScreen && !comparing && (
            <InspectorPanel
              screen={selectedScreen}
              editForm={editForm}
              imageCache={imageCache}
              busy={busy}
              isCompared={compareIds.includes(selectedScreen.id)}
              hasPrev={hasPrev}
              hasNext={hasNext}
              onLoadImage={loadImage}
              onChangeForm={setEditForm}
              onSave={handleSaveMetadata}
              onDelete={handleDeleteScreen}
              onToggleCompare={toggleCompareId}
              onPrev={() => {
                const prev = stepSelection(orderedIds, selectedId, -1);
                if (prev !== null) setSelectedId(prev);
              }}
              onNext={() => {
                const next = stepSelection(orderedIds, selectedId, 1);
                if (next !== null) setSelectedId(next);
              }}
              onExpand={() => setLightboxOpen(true)}
              onClose={() => setSelectedId(null)}
            />
          )}
        </div>
      )}

      {lightboxOpen && selectedScreen && (
        <LightboxModal
          screen={selectedScreen}
          imageCache={imageCache}
          isCompared={compareIds.includes(selectedScreen.id)}
          hasPrev={hasPrev}
          hasNext={hasNext}
          onLoadImage={loadImage}
          onToggleCompare={toggleCompareId}
          onPrev={() => {
            const prev = stepSelection(orderedIds, selectedId, -1);
            if (prev !== null) setSelectedId(prev);
          }}
          onNext={() => {
            const next = stepSelection(orderedIds, selectedId, 1);
            if (next !== null) setSelectedId(next);
          }}
          onClose={() => setLightboxOpen(false)}
        />
      )}

      {dedupeReport && (
        <DedupeModal
          report={dedupeReport}
          onCancel={() => {
            setDedupeReport(null);
            setStatusMsg("Duplicate removal cancelled.");
          }}
          onConfirm={confirmDuplicateRemoval}
        />
      )}
    </div>
  );
}
