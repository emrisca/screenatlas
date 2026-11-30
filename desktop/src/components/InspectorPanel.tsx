import { useState } from "react";
import {
  extractHost,
  formatDimensions,
  formatShortDate,
  isTallCapture,
  normalizeUrl,
} from "../catalogUtils";
import type { EditFormState, PreviewMode, ScreenRecord } from "../types";
import { ScreenThumb } from "./ScreenThumb";

interface InspectorPanelProps {
  screen: ScreenRecord;
  editForm: EditFormState;
  imageCache: Record<number, string>;
  busy: boolean;
  isCompared: boolean;
  hasPrev: boolean;
  hasNext: boolean;
  onLoadImage: (id: number) => void;
  onChangeForm: (next: EditFormState) => void;
  onSave: (e: React.FormEvent) => void;
  onDelete: () => void;
  onToggleCompare: (id: number) => void;
  onPrev: () => void;
  onNext: () => void;
  onExpand: () => void;
  onClose: () => void;
}

export function InspectorPanel({
  screen,
  editForm,
  imageCache,
  busy,
  isCompared,
  hasPrev,
  hasNext,
  onLoadImage,
  onChangeForm,
  onSave,
  onDelete,
  onToggleCompare,
  onPrev,
  onNext,
  onExpand,
  onClose,
}: InspectorPanelProps) {
  const [previewMode, setPreviewMode] = useState<PreviewMode>("scroll");
  const sourceUrl = screen.provenance?.[0]?.source_url ?? null;
  const safeSource = sourceUrl ? normalizeUrl(sourceUrl) : null;
  const capturedDate = formatShortDate(screen.provenance?.[0]?.captured_at);
  const tall = isTallCapture(screen.width, screen.height);

  return (
    <aside className="inspector" aria-label={`Inspector for screenshot ${screen.id}`}>
      <div className="inspector-header">
        <div className="inspector-title">
          <span className="tag mono">#{screen.id}</span>
          <h3 title={screen.app || screen.relative_path}>
            {screen.app || "Untitled"}
          </h3>
        </div>
        <div className="inspector-nav">
          <button
            type="button"
            className="sm icon-only ghost"
            onClick={onPrev}
            disabled={!hasPrev}
            title="Previous screen (←)"
          >
            ←
          </button>
          <button
            type="button"
            className="sm icon-only ghost"
            onClick={onNext}
            disabled={!hasNext}
            title="Next screen (→)"
          >
            →
          </button>
          <button
            type="button"
            className="sm ghost"
            onClick={onClose}
            title="Close inspector (Esc)"
          >
            ✕
          </button>
        </div>
      </div>

      <div className="inspector-scroll">
        <div className="inspector-preview-wrap">
          <div className="inspector-preview-bar">
            <div className="segmented">
              <button
                type="button"
                className={previewMode === "scroll" ? "active" : ""}
                onClick={() => setPreviewMode("scroll")}
              >
                {tall ? "Top Scroll" : "Width"}
              </button>
              <button
                type="button"
                className={previewMode === "fit" ? "active" : ""}
                onClick={() => setPreviewMode("fit")}
              >
                Fit
              </button>
            </div>
            <button type="button" className="sm ghost" onClick={onExpand} title="Open lightbox (Space)">
              Expand ↗
            </button>
          </div>
          <div
            className={`inspector-preview-stage ${previewMode === "fit" ? "fit" : ""}`}
            onClick={onExpand}
            title="Click to inspect full size"
          >
            <ScreenThumb
              id={screen.id}
              label={screen.screen || screen.relative_path}
              cache={imageCache}
              onLoad={onLoadImage}
            />
          </div>
        </div>

        <div className="spec-grid">
          <div className="spec-cell">
            <span className="spec-label">Dimensions</span>
            <span className="spec-value mono">
              {formatDimensions(screen.width, screen.height)} px
            </span>
          </div>
          <div className="spec-cell">
            <span className="spec-label">Format / Date</span>
            <span className="spec-value mono">
              {screen.file_type || "PNG"}
              {capturedDate ? ` · ${capturedDate}` : ""}
            </span>
          </div>
          <div className="spec-cell" style={{ gridColumn: "1 / -1" }}>
            <span className="spec-label">Source</span>
            <span className="spec-value mono" title={sourceUrl || screen.relative_path}>
              {safeSource ? extractHost(safeSource) || safeSource : screen.relative_path}
            </span>
          </div>
        </div>

        <form id="inspector-edit-form" onSubmit={onSave} className="edit-form">
          <label>
            App
            <input
              value={editForm.app}
              onChange={(e) => onChangeForm({ ...editForm, app: e.target.value })}
            />
          </label>
          <label>
            Screen
            <input
              value={editForm.screen}
              onChange={(e) => onChangeForm({ ...editForm, screen: e.target.value })}
            />
          </label>
          <label>
            Platform
            <input
              value={editForm.platform}
              onChange={(e) => onChangeForm({ ...editForm, platform: e.target.value })}
            />
          </label>
          <label>
            Flow
            <input
              value={editForm.flow}
              onChange={(e) => onChangeForm({ ...editForm, flow: e.target.value })}
            />
          </label>
          <label className="full">
            Tags (comma-separated)
            <input
              value={editForm.tags}
              onChange={(e) => onChangeForm({ ...editForm, tags: e.target.value })}
            />
          </label>
          <label className="full">
            Source URL
            <input
              value={editForm.source_url}
              onChange={(e) => onChangeForm({ ...editForm, source_url: e.target.value })}
            />
          </label>
          <label className="full">
            Notes
            <textarea
              value={editForm.notes}
              onChange={(e) => onChangeForm({ ...editForm, notes: e.target.value })}
            />
          </label>
        </form>
      </div>

      <div className="inspector-footer">
        <div className="inspector-footer-left">
          <button
            type="button"
            className={`sm ${isCompared ? "active-pill" : ""}`}
            onClick={() => onToggleCompare(screen.id)}
          >
            {isCompared ? "In Compare" : "+ Compare"}
          </button>
          <button type="button" className="sm danger" onClick={onDelete} disabled={busy}>
            Delete
          </button>
        </div>
        <button type="submit" form="inspector-edit-form" className="primary sm" disabled={busy}>
          Save Metadata
        </button>
      </div>
    </aside>
  );
}
