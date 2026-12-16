import React, { useEffect, useRef, useState } from "react";
import { useHostAccess } from "../hostAccess";
import {
  Check,
  Copy,
  Download,
  FolderOpen,
  Heart,
  PanelRightClose,
  Pause,
  Play,
  Sliders,
  Sparkles,
} from "lucide-react";
import {
  fetchFileDetail,
  revealInExplorer,
  addUserTag,
  removeUserTag,
  setNote,
} from "../api";
import { FileDetail, SearchHit } from "../types";
import { matchRegion } from "../matchRegion";
import { MiniWaveform } from "./MiniWaveform";

interface DetailPanelProps {
  hit: SearchHit;
  isPlaying: boolean;
  currentTimeS: number | null;
  onTogglePlay: () => void;
  onSeek: (timeS: number) => void;
  onClose: () => void;
  onOpenEditor: () => void;
  onDownload: () => void;
  onFindSimilarFile: (fileId: string, filename?: string) => void;
  onToggleFavorite: () => void;
  onUserUpdated: (
    fileId: string,
    favorite: boolean,
    userTags: string[],
    note: string
  ) => void;
  onReportError?: (title: string, err?: unknown) => void;
}

export const DetailPanel: React.FC<DetailPanelProps> = ({
  hit,
  isPlaying,
  currentTimeS,
  onTogglePlay,
  onSeek,
  onClose,
  onOpenEditor,
  onDownload,
  onFindSimilarFile,
  onToggleFavorite,
  onUserUpdated,
  onReportError,
}) => {
  const [detail, setDetail] = useState<FileDetail | null>(null);
  const [tagInput, setTagInput] = useState<string>("");
  const [noteInput, setNoteInput] = useState<string>(hit.note || "");
  const [copied, setCopied] = useState<boolean>(false);
  const [actionError, setActionError] = useState<string>("");
  const savedNoteRef = useRef<string>(hit.note || "");
  const noteDirtyRef = useRef<boolean>(false);
  const copiedTimerRef = useRef<number | null>(null);
  const currentFileIdRef = useRef<string>(hit.file_id);
  currentFileIdRef.current = hit.file_id;
  const tagBusyRef = useRef<boolean>(false);

  // A new file resets the inspector's inputs. A background refresh of the same file (new result
  // objects) must not, or a note being typed is lost.
  useEffect(() => {
    setDetail(null);
    setActionError("");
    setCopied(false);
    setTagInput("");
    noteDirtyRef.current = false;
    savedNoteRef.current = hit.note || "";
    setNoteInput(hit.note || "");
    return () => {
      if (copiedTimerRef.current !== null) {
        window.clearTimeout(copiedTimerRef.current);
        copiedTimerRef.current = null;
      }
    };
  }, [hit.file_id]);

  // The detail is fetched again when the file's own tags change (e.g. it was overwritten by a
  // save), compared by content because every refresh hands over new objects.
  const tagsKey = JSON.stringify(hit.tags ?? {});
  useEffect(() => {
    const controller = new AbortController();
    fetchFileDetail(hit.file_id, controller.signal)
      .then((d) => {
        if (!controller.signal.aborted) {
          setDetail(d);
          savedNoteRef.current = d.note || "";
          if (!noteDirtyRef.current) {
            setNoteInput(d.note || "");
          }
        }
      })
      .catch(() => {
        if (!controller.signal.aborted) {
          setDetail(null);
        }
      });
    return () => controller.abort();
  }, [hit.file_id, tagsKey]);

  useEffect(() => {
    if (!noteDirtyRef.current) {
      savedNoteRef.current = hit.note || "";
      setNoteInput(hit.note || "");
    }
  }, [hit.note]);

  const reportError = (err: unknown) => {
    setActionError(
      err instanceof Error
        ? err.message
        : typeof err === "string"
        ? err
        : "Action failed"
    );
  };

  const handleToggleFavorite = () => {
    onToggleFavorite();
  };

  const handleAddTag = async (e: React.FormEvent) => {
    e.preventDefault();
    const clean = tagInput.trim();
    if (!clean || tagBusyRef.current) {
      return;
    }
    const fileId = hit.file_id;
    tagBusyRef.current = true;
    try {
      const updated = await addUserTag(fileId, clean);
      if (currentFileIdRef.current === fileId) {
        setTagInput("");
        setActionError("");
      }
      onUserUpdated(
        fileId,
        updated.favorite,
        updated.user_tags,
        updated.note
      );
    } catch (err) {
      if (currentFileIdRef.current === fileId) {
        reportError(err);
      }
    } finally {
      tagBusyRef.current = false;
    }
  };

  const handleRemoveTag = async (tagToRemove: string) => {
    if (tagBusyRef.current) {
      return;
    }
    const fileId = hit.file_id;
    tagBusyRef.current = true;
    try {
      const updated = await removeUserTag(fileId, tagToRemove);
      if (currentFileIdRef.current === fileId) {
        setActionError("");
      }
      onUserUpdated(
        fileId,
        updated.favorite,
        updated.user_tags,
        updated.note
      );
    } catch (err) {
      if (currentFileIdRef.current === fileId) {
        reportError(err);
      }
    } finally {
      tagBusyRef.current = false;
    }
  };

  const handleSaveNote = async () => {
    // The server trims the note, so surrounding spaces alone are no change.
    if (noteInput.trim() === savedNoteRef.current) {
      return;
    }
    const fileId = hit.file_id;
    const text = noteInput;
    try {
      const updated = await setNote(fileId, text);
      if (currentFileIdRef.current === fileId) {
        savedNoteRef.current = updated.note || "";
        setActionError("");
      }
      onUserUpdated(
        fileId,
        updated.favorite,
        updated.user_tags,
        updated.note
      );
    } catch (err) {
      if (currentFileIdRef.current === fileId) {
        reportError(err);
      }
    }
  };

  const { isLocal } = useHostAccess();

  const handleCopyPath = async () => {
    try {
      await navigator.clipboard.writeText(hit.path);
      setCopied(true);
      if (copiedTimerRef.current !== null) {
        window.clearTimeout(copiedTimerRef.current);
      }
      copiedTimerRef.current = window.setTimeout(() => setCopied(false), 1500);
    } catch (err) {
      if (onReportError) {
        onReportError("Copy to clipboard failed", err);
      } else {
        reportError("Copy to clipboard failed");
      }
    }
  };

  const rawTags = detail?.tags || hit.tags || {};
  const hasSection = matchRegion(hit) !== null;

  return (
    <aside className="sfx-inspector">
      <div className="ds-panel-head sfx-inspector-head">
        <div className="sfx-inspector-head-row">
          <div className="sfx-inspector-head-lead">
            <button
              type="button"
              onClick={onClose}
              className="sfx-panel-btn"
              aria-label="Collapse inspector"
              title="Collapse inspector"
            >
              <PanelRightClose size={16} />
            </button>
            <div className="sfx-inspector-file">
              <div className="sfx-inspector-filename" title={hit.filename}>
                {hit.filename}
              </div>
              <div className="sfx-inspector-filepath" title={hit.path}>
                {/* rtl on the box clips a deep folder at its start, keeping the nearest folders in
                    view; bdi keeps the path itself ltr */}
                <bdi dir="ltr">{hit.folder}</bdi>
              </div>
            </div>
          </div>
          <div className="sfx-inspector-head-actions">
            {isLocal && (
              <>
                <button
                  type="button"
                  onClick={() =>
                    revealInExplorer(hit.file_id).catch((err) =>
                      onReportError
                        ? onReportError("Reveal failed", err)
                        : reportError(err)
                    )
                  }
                  className="sfx-icon-btn"
                  aria-label="Reveal file in Explorer"
                  title="Reveal file in Explorer"
                >
                  <FolderOpen size={14} />
                </button>
                <button
                  type="button"
                  onClick={handleCopyPath}
                  className="sfx-icon-btn"
                  aria-label="Copy file path"
                  title={copied ? "Copied!" : "Copy full path"}
                >
                  {copied ? <Check size={14} /> : <Copy size={14} />}
                </button>
              </>
            )}
          </div>
        </div>
      </div>

      <div className="ds-scroll-subtle" style={{ flex: 1 }}>
        {/* Unified Studio Waveform & Shared Transport */}
        <div className="sfx-inspector-section">
          <div className="sfx-audition-bay">
            <MiniWaveform
              key={hit.file_id}
              fileId={hit.file_id}
              durationS={hit.duration_s}
              bestOffsetS={hit.best_offset_s}
              hasMatch={hit.has_match}
              bestEndS={hit.best_end_s}
              currentTimeS={currentTimeS}
              isPlaying={isPlaying}
              height={80}
              onSeek={onSeek}
            />
            <div className="sfx-audition-transport">
              <button
                type="button"
                onClick={onTogglePlay}
                className="ds-btn ds-btn-secondary ds-btn-sm"
              >
                {isPlaying ? <Pause size={14} /> : <Play size={14} />}
                {isPlaying ? "Pause" : "Play"}
              </button>
              <span className="sfx-audition-time">
                {currentTimeS !== null
                  ? `${currentTimeS.toFixed(2)}s / ${hit.duration_s.toFixed(2)}s`
                  : hasSection
                  ? `${hit.best_offset_s.toFixed(1)}s – ${hit.best_end_s.toFixed(1)}s`
                  : `${hit.duration_s.toFixed(2)}s`}
              </span>
            </div>
          </div>

          <div className="sfx-similar-actions">
            <button
              type="button"
              onClick={onOpenEditor}
              className="ds-btn ds-btn-primary"
              title="Edit in Studio (E)"
            >
              <Sliders size={14} />
              <span className="sfx-btn-label">Edit in Studio</span>
            </button>
            <button
              type="button"
              onClick={() => onFindSimilarFile(hit.file_id, hit.filename)}
              className="ds-btn ds-btn-secondary"
            >
              <Sparkles size={14} />
              <span className="sfx-btn-label">Find similar sounds</span>
            </button>
            <button
              type="button"
              onClick={onDownload}
              className="ds-btn ds-btn-secondary"
              title="Download this sound, choosing name and format"
            >
              <Download size={14} />
              <span className="sfx-btn-label">Download</span>
            </button>
          </div>
        </div>

        {/* 6-Cell Studio Parameter Readout Grid */}
        <div className="sfx-inspector-section">
          <div
            className="ds-panel-title"
            style={{ marginBottom: "var(--space-3)" }}
          >
            Specs
          </div>
          <div className="sfx-param-grid">
            <div className="sfx-param-cell">
              <span className="sfx-param-label">Duration</span>
              <span className="sfx-param-val">
                {hit.duration_s.toFixed(2)}s
              </span>
            </div>
            <div className="sfx-param-cell">
              <span className="sfx-param-label">Loudness</span>
              <span className="sfx-param-val">
                {hit.lufs_integrated !== null
                  ? `${hit.lufs_integrated.toFixed(1)} LUFS`
                  : "—"}
              </span>
            </div>
            <div className="sfx-param-cell">
              <span className="sfx-param-label">Peak</span>
              <span className="sfx-param-val">
                {hit.peak_dbfs.toFixed(1)} dBFS
              </span>
            </div>
            <div className="sfx-param-cell">
              <span className="sfx-param-label">Sample rate</span>
              <span className="sfx-param-val">
                {(hit.sample_rate / 1000).toFixed(1)} kHz
              </span>
            </div>
            <div className="sfx-param-cell">
              <span className="sfx-param-label">Channels</span>
              <span className="sfx-param-val">
                {hit.channels === 1
                  ? "Mono"
                  : hit.channels === 2
                  ? "Stereo"
                  : `${hit.channels} ch`}
              </span>
            </div>
            <div className="sfx-param-cell">
              <span className="sfx-param-label">Format</span>
              <span className="sfx-param-val">
                {hit.format.split("/")[0].toUpperCase()}
              </span>
            </div>
          </div>
        </div>

        {/* Curation */}
        {isLocal && (
          <div className="sfx-inspector-section">
            <div
              style={{
                display: "flex",
                alignItems: "center",
                justifyContent: "space-between",
                marginBottom: "var(--space-3)",
              }}
            >
              <span className="ds-panel-title">Curation</span>
              <button
                type="button"
                onClick={handleToggleFavorite}
                className={`ds-btn ds-btn-sm ${
                  hit.favorite ? "ds-btn-danger" : "ds-btn-secondary"
                }`}
              >
                <Heart size={14} />
                {hit.favorite ? "Favorited" : "Favorite"}
              </button>
            </div>
            {actionError && (
              <div className="ds-input-error" style={{ marginBottom: "var(--space-2)" }}>
                {actionError}
              </div>
            )}

            <div
              style={{
                display: "flex",
                flexWrap: "wrap",
                gap: "var(--space-1)",
                marginBottom: "var(--space-3)",
              }}
            >
              {hit.user_tags.map((t) => (
                <span key={t} className="ds-badge ds-badge-accent">
                  {t}
                  <button
                    type="button"
                    aria-label={`Remove tag ${t}`}
                    onClick={() => handleRemoveTag(t)}
                    style={{
                      background: "none",
                      border: "none",
                      color: "inherit",
                      marginLeft: 6,
                      cursor: "pointer",
                      padding: 0,
                    }}
                  >
                    ×
                  </button>
                </span>
              ))}
            </div>

            <form
              onSubmit={handleAddTag}
              style={{
                display: "flex",
                gap: "var(--space-2)",
                marginBottom: "var(--space-3)",
              }}
            >
              <div className="ds-input-box" style={{ flex: 1 }}>
                <input
                  type="text"
                  aria-label="Add tag"
                  value={tagInput}
                  onChange={(e) => setTagInput(e.target.value)}
                  placeholder="Add tag"
                  className="ds-input"
                />
              </div>
              <button type="submit" className="ds-btn ds-btn-secondary">
                Add
              </button>
            </form>

            <div className="ds-input-field">
              <label className="ds-input-label" htmlFor="sfx-inspector-notes">
                Notes
              </label>
              <div
                className="ds-input-box"
                style={{
                  height: "auto",
                  padding: "var(--space-2) var(--space-3)",
                }}
              >
                <textarea
                  id="sfx-inspector-notes"
                  rows={2}
                  value={noteInput}
                  onChange={(e) => {
                    noteDirtyRef.current = true;
                    setNoteInput(e.target.value);
                  }}
                  onBlur={handleSaveNote}
                  placeholder="Add production note"
                  className="ds-input"
                  style={{ resize: "vertical" }}
                />
              </div>
            </div>
          </div>
        )}

        {/* Embedded Tags */}
        <div className="sfx-inspector-section">
          <div
            className="ds-panel-title"
            style={{ marginBottom: "var(--space-3)" }}
          >
            Embedded metadata
          </div>
          {Object.keys(rawTags).length === 0 ? (
            <div
              style={{
                fontSize: "var(--font-size-xs)",
                color: "var(--text-tertiary)",
              }}
            >
              No embedded container or BWF/iXML tags.
            </div>
          ) : (
            Object.entries(rawTags).map(([k, v]) => (
              <div key={k} className="sfx-kv-row">
                <span className="sfx-kv-key">{k}</span>
                <span className="sfx-kv-val">{String(v)}</span>
              </div>
            ))
          )}
        </div>
      </div>
    </aside>
  );
};
