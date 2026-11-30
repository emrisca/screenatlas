import { useState } from "react";
import type { AppState, BridgeStatus } from "../types";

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
  onCaptureUrlChange: (val: string) => void;
  onOpenCaptureUrl: (e: React.FormEvent) => void;
  onCaptureWebview: (fullPage: boolean) => void;
  onBatchUrlsChange: (val: string) => void;
  onBatchFullChange: (full: boolean) => void;
  onBatchTagsChange: (val: string) => void;
  onBatchNotesChange: (val: string) => void;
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
  onCaptureUrlChange,
  onOpenCaptureUrl,
  onCaptureWebview,
  onBatchUrlsChange,
  onBatchFullChange,
  onBatchTagsChange,
  onBatchNotesChange,
  onSendBatch,
  onToggleBridge,
  onClose,
}: CaptureDrawerProps) {
  const [tab, setTab] = useState<"window" | "batch">("window");
  const [showHelp, setShowHelp] = useState(false);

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
              Extension Batch Queue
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
                <option value="viewport">Viewport</option>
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
                <span className="subtle" style={{ fontSize: "11.5px" }}>
                  {bridge.running
                    ? "Ready to queue URLs for the browser extension."
                    : "Turn on the bridge to send URLs."}
                </span>
                <button
                  type="submit"
                  className="primary"
                  disabled={busy || !bridge.running}
                >
                  Send to extension
                </button>
              </div>
            </div>
          </form>
          {showHelp && (
            <p className="capture-help">
              Open the ScreenAtlas extension popup and click <strong>Capture queue</strong> to
              capture these URLs (3 tabs at a time, resumes if closed). If the bridge port above is
              not 8766, enter that port in the popup&apos;s Bridge field. Page metadata fills blank
              app, screen, platform, notes, and tag fields.
            </p>
          )}
        </>
      )}
    </section>
  );
}
