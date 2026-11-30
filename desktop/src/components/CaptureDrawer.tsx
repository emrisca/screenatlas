import { useState } from "react";
import type { AppState, BridgeStatus, CollectProgress } from "../types";

interface CaptureDrawerProps {
  appState: AppState;
  bridge: BridgeStatus;
  busy: boolean;
  captureUrl: string;
  captureWindowOpen: boolean;
  batchUrls: string;
  batchFull: boolean;
  batchTags: string;
  batchNotes: string;
  batchRefresh: boolean;
  collectProgress: CollectProgress | null;
  onCaptureUrlChange: (val: string) => void;
  onOpenCaptureUrl: (e: React.FormEvent) => void;
  onCaptureWebview: (fullPage: boolean) => void;
  onBatchUrlsChange: (val: string) => void;
  onBatchFullChange: (full: boolean) => void;
  onBatchTagsChange: (val: string) => void;
  onBatchNotesChange: (val: string) => void;
  onBatchRefreshChange: (refresh: boolean) => void;
  onCollectHeadless: () => void;
  onStopHeadless: () => void;
  onSendBatch: (e: React.FormEvent) => void;
  onToggleBridge: () => void;
  onClose: () => void;
}

export function CaptureDrawer({
  appState,
  bridge,
  busy,
  captureUrl,
  captureWindowOpen,
  batchUrls,
  batchFull,
  batchTags,
  batchNotes,
  batchRefresh,
  collectProgress,
  onCaptureUrlChange,
  onOpenCaptureUrl,
  onCaptureWebview,
  onBatchUrlsChange,
  onBatchFullChange,
  onBatchTagsChange,
  onBatchNotesChange,
  onBatchRefreshChange,
  onCollectHeadless,
  onStopHeadless,
  onSendBatch,
  onToggleBridge,
  onClose,
}: CaptureDrawerProps) {
  const [tab, setTab] = useState<"window" | "batch">("window");
  const [showHelp, setShowHelp] = useState(false);
  const [showDetails, setShowDetails] = useState(false);

  const collectingHeadless = Boolean(collectProgress?.running);
  const progressPct =
    collectProgress && collectProgress.total > 0
      ? Math.round((collectProgress.processed / collectProgress.total) * 100)
      : 0;
  const items = collectProgress?.items ?? [];
  const failedItems = items.filter((item) => item.status === "failed");
  const skippedItems = items.filter(
    (item) => item.status === "skipped_existing" || item.status === "duplicate"
  );
  const hasDetails = failedItems.length > 0 || skippedItems.length > 0;
  const detailsExpanded = showDetails || (!collectingHeadless && failedItems.length > 0);

  return (
    <section className="capture-drawer" aria-label="Capture tools">
      <div className="capture-drawer-head">
        <div style={{ display: "flex", alignItems: "center", gap: "10px", flexWrap: "wrap" }}>
          <div className="capture-tabs" role="tablist">
            <button
              type="button"
              role="tab"
              aria-selected={tab === "window"}
              className={`capture-tab ${tab === "window" ? "active" : ""}`}
              onClick={() => setTab("window")}
            >
              Built-in Window
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={tab === "batch"}
              className={`capture-tab ${tab === "batch" ? "active" : ""}`}
              onClick={() => setTab("batch")}
            >
              Batch URLs
            </button>
          </div>
          <span className={`bridge-pill mono ${bridge.running ? "on" : ""}`}>
            <span className={`local-dot ${bridge.running ? "live" : ""}`} />
            {bridge.running
              ? `Bridge :${bridge.port ?? appState.capture_port} · ${bridge.queued} queued · ${bridge.captures} received`
              : "Bridge OFF"}
          </span>
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: "6px" }}>
          {tab === "batch" && (
            <button
              type="button"
              className="ghost sm"
              onClick={() => setShowHelp((prev) => !prev)}
            >
              {showHelp ? "Hide guide" : "Guide"}
            </button>
          )}
          <button
            type="button"
            className={`sm bridge-btn ${appState.capture_running ? "on" : ""}`}
            onClick={onToggleBridge}
            disabled={busy}
          >
            {appState.capture_running ? "Stop Bridge" : "Start Bridge"}
          </button>
          <button type="button" className="ghost sm" onClick={onClose} title="Close capture drawer (Esc)">
            Close
          </button>
        </div>
      </div>

      {tab === "window" ? (
        <form className="capture-inline-form" onSubmit={onOpenCaptureUrl}>
          <input
            type="text"
            inputMode="url"
            autoComplete="off"
            spellCheck={false}
            placeholder="https://example.com — opens in the built-in capture window"
            value={captureUrl}
            onChange={(e) => onCaptureUrlChange(e.target.value)}
          />
          <button type="submit" className="primary" disabled={busy}>
            Open URL
          </button>
          <button
            type="button"
            onClick={() => onCaptureWebview(false)}
            disabled={busy || !captureWindowOpen}
          >
            Capture Viewport
          </button>
          <button
            type="button"
            onClick={() => onCaptureWebview(true)}
            disabled={busy || !captureWindowOpen}
          >
            Capture Full Page
          </button>
        </form>
      ) : (
        <>
          <form onSubmit={onSendBatch} className="batch-form">
            <textarea
              rows={3}
              spellCheck={false}
              placeholder={"One URL per line\nexample.com/pricing\nexample.com/login"}
              value={batchUrls}
              onChange={(e) => onBatchUrlsChange(e.target.value)}
            />
            <div className="batch-controls">
              <select
                value={batchFull ? "full" : "viewport"}
                onChange={(e) => onBatchFullChange(e.target.value === "full")}
              >
                <option value="viewport">Viewport (2x)</option>
                <option value="full">Full page</option>
              </select>
              <input
                placeholder="Tags (comma-separated)"
                value={batchTags}
                onChange={(e) => onBatchTagsChange(e.target.value)}
              />
              <input
                className="full-span"
                placeholder="Notes for every capture"
                value={batchNotes}
                onChange={(e) => onBatchNotesChange(e.target.value)}
              />
              <div className="batch-submit-row">
                <label className="batch-check">
                  <input
                    type="checkbox"
                    checked={batchRefresh}
                    onChange={(e) => onBatchRefreshChange(e.target.checked)}
                    disabled={collectingHeadless}
                  />
                  Re-capture existing
                </label>
                <div className="batch-actions">
                  {collectingHeadless ? (
                    <button type="button" className="danger sm" onClick={onStopHeadless}>
                      Stop headless
                    </button>
                  ) : (
                    <button
                      type="button"
                      className="primary"
                      onClick={onCollectHeadless}
                      disabled={busy || !appState.library_root}
                    >
                      Collect headless
                    </button>
                  )}
                  <button
                    type="submit"
                    disabled={busy || collectingHeadless || !bridge.running}
                    title={
                      bridge.running
                        ? "Queue for the Chrome extension (for logged-in pages)"
                        : "Turn on the bridge to queue for the Chrome extension"
                    }
                  >
                    Send to extension
                  </button>
                </div>
              </div>
            </div>
          </form>
          {collectProgress && collectProgress.total > 0 && (
            <div className="batch-progress" role="status">
              <div className="batch-progress-head mono">
                <span>
                  {collectProgress.running ? "Collecting headlessly" : collectProgress.stopped ? "Stopped" : "Headless batch done"}
                  {" · "}
                  {collectProgress.processed}/{collectProgress.total}
                </span>
                <span style={{ display: "inline-flex", alignItems: "center", gap: "8px" }}>
                  <span>
                    {collectProgress.saved} saved · {collectProgress.skipped_existing} skipped
                    {collectProgress.duplicates ? ` · ${collectProgress.duplicates} dup` : ""}
                    {collectProgress.failed ? ` · ${collectProgress.failed} failed` : ""}
                  </span>
                  {hasDetails && (
                    <button
                      type="button"
                      className="ghost sm"
                      onClick={() => setShowDetails((prev) => !prev)}
                    >
                      {detailsExpanded ? "Hide log" : "Log"}
                    </button>
                  )}
                  {!collectingHeadless && failedItems.length > 0 && (
                    <button
                      type="button"
                      className="ghost sm"
                      onClick={() => onBatchUrlsChange(failedItems.map((item) => item.url).join("\n"))}
                      title="Load failed URLs back into the box (e.g. to Send to extension)"
                    >
                      Load failed
                    </button>
                  )}
                </span>
              </div>
              <div className="batch-progress-track">
                <div className="batch-progress-bar" style={{ width: `${progressPct}%` }} />
              </div>
              {collectProgress.running && collectProgress.last_url && (
                <div className="batch-progress-current mono" title={collectProgress.last_url}>
                  {collectProgress.last_url}
                </div>
              )}
              {detailsExpanded && hasDetails && (
                <ul className="batch-log mono">
                  {failedItems.map((item) => (
                    <li key={`fail-${item.url}`} className="batch-log-item failed">
                      <span className="batch-log-badge">FAIL</span>
                      <span className="batch-log-url" title={item.url}>{item.url}</span>
                      <span className="batch-log-detail">{item.error || "Failed"}</span>
                    </li>
                  ))}
                  {skippedItems.map((item) => (
                    <li key={`skip-${item.status}-${item.url}`} className="batch-log-item skipped">
                      <span className="batch-log-badge">
                        {item.status === "duplicate" ? "DUP" : "SKIP"}
                      </span>
                      <span className="batch-log-url" title={item.url}>{item.url}</span>
                      <span className="batch-log-detail">
                        {item.status === "duplicate"
                          ? `Identical image (#${item.id ?? "?"})`
                          : `Already in library (#${item.id ?? "?"})`}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
          {showHelp && (
            <p className="capture-help">
              <strong>Collect headless</strong> captures public URLs concurrently in a background
              Chromium worker without touching your browser or starting the bridge, skipping URLs
              already in the library unless <em>Re-capture existing</em> is checked. Use{" "}
              <strong>Send to extension</strong> when pages require your logged-in browser session.
            </p>
          )}
        </>
      )}
    </section>
  );
}
