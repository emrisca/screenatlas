import { useState } from "react";
import { extractHost, formatDimensions } from "../catalogUtils";
import type { ScreenRecord } from "../types";
import { ScreenThumb } from "./ScreenThumb";

interface LightboxModalProps {
  screen: ScreenRecord;
  imageCache: Record<number, string>;
  isCompared: boolean;
  hasPrev: boolean;
  hasNext: boolean;
  onLoadImage: (id: number) => void;
  onToggleCompare: (id: number) => void;
  onPrev: () => void;
  onNext: () => void;
  onClose: () => void;
}

export function LightboxModal({
  screen,
  imageCache,
  isCompared,
  hasPrev,
  hasNext,
  onLoadImage,
  onToggleCompare,
  onPrev,
  onNext,
  onClose,
}: LightboxModalProps) {
  const [mode, setMode] = useState<"fit" | "width">("width");
  const sourceUrl = screen.provenance?.[0]?.source_url ?? null;
  const host = extractHost(sourceUrl);

  return (
    <div
      className="lightbox-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label={`Full preview of screenshot ${screen.id}`}
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="lightbox-bar">
        <div className="lightbox-meta">
          <span className="tag mono">#{screen.id}</span>
          <strong>{screen.app || "Untitled"}</strong>
          {screen.screen && <span className="muted">· {screen.screen}</span>}
          <span className="mono subtle" style={{ fontSize: "11.5px" }}>
            {formatDimensions(screen.width, screen.height)} px
          </span>
          {host && (
            <span className="mono subtle" style={{ fontSize: "11.5px" }}>
              · {host}
            </span>
          )}
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: "8px" }}>
          <div className="segmented">
            <button
              type="button"
              className={mode === "width" ? "active" : ""}
              onClick={() => setMode("width")}
            >
              Readable Width
            </button>
            <button
              type="button"
              className={mode === "fit" ? "active" : ""}
              onClick={() => setMode("fit")}
            >
              Fit Screen
            </button>
          </div>
          <button
            type="button"
            className={`sm ${isCompared ? "active-pill" : ""}`}
            onClick={() => onToggleCompare(screen.id)}
          >
            {isCompared ? "In Compare" : "+ Compare"}
          </button>
          <button type="button" className="sm icon-only" onClick={onPrev} disabled={!hasPrev} title="Previous (←)">
            ←
          </button>
          <button type="button" className="sm icon-only" onClick={onNext} disabled={!hasNext} title="Next (→)">
            →
          </button>
          <button type="button" className="sm" onClick={onClose}>
            Close (Esc)
          </button>
        </div>
      </div>

      <div
        className={`lightbox-stage ${mode}`}
        onClick={(e) => {
          if (e.target === e.currentTarget) onClose();
        }}
      >
        <ScreenThumb
          id={screen.id}
          label={screen.screen || screen.relative_path}
          cache={imageCache}
          onLoad={onLoadImage}
        />
      </div>
    </div>
  );
}
