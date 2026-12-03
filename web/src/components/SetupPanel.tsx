import React from "react";
import { AlertTriangle, FolderCog, FolderOpen, FolderPlus } from "lucide-react";
import { AddFolderControl } from "./AddFolderControl";
import { EmptyState } from "./EmptyState";
import { IndexingProgress } from "../types";
import { useHostAccess } from "../hostAccess";

interface SetupPanelProps {
  roots: string[];
  indexing: IndexingProgress | null;
  onBrowse: () => Promise<void>;
  onAddPath: (path: string) => Promise<void>;
  /** Re-run the folder scan after a failure. */
  onRetry: () => void;
  /** Open the Folders dialog (remove or rescan folders). */
  onManageFolders: () => void;
}

function formatEta(seconds: number): string {
  if (seconds < 90) {
    return `about ${Math.max(1, Math.round(seconds))} s left`;
  }
  return `about ${Math.round(seconds / 60)} min left`;
}

/**
 * Whole-screen first-run state (no indexed files yet), in the empty-tab look the Studio shares
 * (EmptyState). Renders exactly one of: no folders, scanning, scan failed, or folders without
 * audio.
 */
export const SetupPanel: React.FC<SetupPanelProps> = ({
  roots,
  indexing,
  onBrowse,
  onAddPath,
  onRetry,
  onManageFolders,
}) => {
  const { isLocal } = useHostAccess();
  const scanning = roots.length > 0 && indexing?.state === "running";
  const failed = roots.length > 0 && indexing?.state === "error";

  const folderList = roots.length > 0 && (
    <div className="sfx-setup-folders">
      <div className="ds-microlabel">{roots.length === 1 ? "Folder" : "Folders"}</div>
      <div className="sfx-setup-folder-list">
        {roots.map((r) => (
          <span key={r} className="sfx-setup-folder">
            {r}
          </span>
        ))}
      </div>
    </div>
  );
  const manage = isLocal && roots.length > 0 && (
    <button type="button" className="ds-btn ds-btn-ghost" onClick={onManageFolders}>
      <FolderCog size={14} />
      Manage folders
    </button>
  );

  if (roots.length === 0) {
    return (
      <EmptyState icon={<FolderPlus size={28} />} title="Add your sound-effects folders">
        <p className="ds-empty-desc">
          {isLocal
            ? "Choose the folders that hold your sound library. Search is ready as soon as the first sounds have been scanned."
            : "No sound library is set up yet. Add folders in FeatherFoley on the machine that hosts it."}
        </p>
        <div className="sfx-empty-actions">
          <AddFolderControl onBrowse={onBrowse} onAddPath={onAddPath} primary />
        </div>
      </EmptyState>
    );
  }

  if (scanning && indexing) {
    const done = indexing.indexed_ok + indexing.indexed_errors;
    const total = indexing.to_index_count;
    const pct = total > 0 ? Math.min(100, Math.round((done / total) * 100)) : 0;
    return (
      <EmptyState icon={<span className="ds-spinner" />} title="Scanning your folders">
        <p className="ds-empty-desc">
          Search is ready as soon as the first sounds have been scanned.
        </p>
        <div className="ds-progress-row sfx-setup-progress" role="status">
          <div className="ds-progress-label">
            <span className="ds-tnum" style={{ color: "var(--text-primary)" }}>
              {total > 0
                ? `${done.toLocaleString()} of ${total.toLocaleString()} files`
                : "Looking for audio files…"}
            </span>
            {total > 0 && (
              <span className="ds-progress-pct ds-tnum">
                {indexing.files_per_min > 0 && indexing.eta_seconds > 0
                  ? `${formatEta(indexing.eta_seconds)} · `
                  : ""}
                {pct}%
              </span>
            )}
          </div>
          <div
            className="ds-progress-track"
            role="progressbar"
            aria-label="Scan progress"
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={pct}
          >
            <div className="ds-progress-fill" style={{ width: `${Math.max(3, pct)}%` }} />
          </div>
        </div>
        {folderList}
        <div className="sfx-empty-actions">
          <AddFolderControl onBrowse={onBrowse} onAddPath={onAddPath} primary={false} />
          {manage}
        </div>
      </EmptyState>
    );
  }

  if (failed && indexing) {
    const message = (indexing.error || "").trim();
    const [first, ...rest] = message.split(/\r?\n/);
    const details = rest.join("\n").trim();
    return (
      <EmptyState
        icon={<AlertTriangle size={28} className="sfx-empty-danger" />}
        title="Scanning stopped"
      >
        <p className="ds-empty-desc sfx-setup-error" role="alert">
          {first || "Something went wrong while scanning your folders."}
        </p>
        {details && (
          <details className="sfx-setup-details">
            <summary>Details</summary>
            <pre>{details}</pre>
          </details>
        )}
        {folderList}
        <div className="sfx-empty-actions">
          {isLocal && (
            <button type="button" className="ds-btn ds-btn-primary" onClick={onRetry}>
              Try again
            </button>
          )}
          {manage}
        </div>
      </EmptyState>
    );
  }

  return (
    <EmptyState icon={<FolderOpen size={28} />} title="No audio files found">
      <p className="ds-empty-desc">
        {roots.length === 1
          ? "This folder has no audio files yet."
          : "These folders have no audio files yet."}
      </p>
      {folderList}
      <div className="sfx-empty-actions">
        <AddFolderControl onBrowse={onBrowse} onAddPath={onAddPath} primary />
        {manage}
      </div>
    </EmptyState>
  );
};
