import type { DuplicateReport } from "../types";

interface DedupeModalProps {
  report: DuplicateReport;
  onCancel: () => void;
  onConfirm: () => void;
}

export function DedupeModal({ report, onCancel, onConfirm }: DedupeModalProps) {
  return (
    <div
      className="modal-backdrop"
      role="presentation"
      onClick={(event) => {
        if (event.target === event.currentTarget) onCancel();
      }}
    >
      <div className="modal" role="dialog" aria-modal="true" aria-labelledby="dedupe-title">
        <div className="modal-head">
          <h2 id="dedupe-title">Remove duplicate source URLs</h2>
          <p>
            {report.duplicates} screenshot(s) across {report.groups.length} source URL(s) will be
            deleted. The oldest capture of each URL is kept.
          </p>
        </div>
        <ul className="dup-list">
          {report.groups.map((group) => (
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
          <button type="button" onClick={onCancel} autoFocus>
            Cancel
          </button>
          <button type="button" className="danger" onClick={onConfirm}>
            Delete {report.duplicates} duplicate(s)
          </button>
        </div>
      </div>
    </div>
  );
}
