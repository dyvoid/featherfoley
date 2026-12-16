import React, { useEffect, useRef, useState } from "react";
import { Check, X } from "lucide-react";
import { Disclosure } from "../components/Disclosure";
import { DsSelect } from "../components/DsSelect";
import { FolderTree } from "../components/FolderTree";
import { FolderEntry } from "../types";
import {
  bitDepthLabel,
  extensionOf,
  FormatCatalog,
  formatInfo,
  OutputSpec,
  StoredAs,
  stripExtension,
} from "./audio/outputFormat";

interface OutputDialogProps {
  /** Save into the library, or download to the browser's downloads folder. */
  mode: "save" | "download";
  /** One file with an editable name, or several files (takes, pieces) with fixed names. */
  takeStems: string[] | null;
  /** What the several files are, for the title ("takes", "pieces"). */
  multiNoun: string;
  /** The several files can be written as one WAV with a marker at each instead; null where
   * there is no such choice. */
  oneFile: boolean | null;
  setOneFile: (on: boolean) => void;
  /** Several files download as one zip, named `zipName`. */
  zip: boolean;
  setZip: (on: boolean) => void;
  zipName: string;
  setZipName: (name: string) => void;
  fileName: string;
  setFileName: (name: string) => void;
  /** What the output contains, one line each ("Trim 0.80–5.10 s", ...). */
  included: string[];
  /** The formats the backend can write. */
  formats: FormatCatalog;
  outputSpec: OutputSpec;
  setOutputSpec: (spec: OutputSpec) => void;
  /** What the source file was stored as, for the "Source" choices; null for audio made here. */
  storedAs: StoredAs | null;
  /** The output's own sample rate (Hz): what "same as source" keeps without `storedAs`. */
  soundRate: number;
  folder: string;
  setFolder: (folder: string) => void;
  folders: FolderEntry[];
  roots: string[];
  overwrite: boolean;
  setOverwrite: (on: boolean) => void;
  busy: boolean;
  /** The audio to write is still being made: the action waits, the controls stay usable. */
  waiting?: boolean;
  showSpinner: boolean;
  errMsg: string | null;
  onConfirm: () => void;
  onClose: () => void;
  dialogRef: React.RefObject<HTMLDivElement>;
  confirmRef: React.RefObject<HTMLButtonElement>;
}

/** The Save to Library / Download dialog, the same on every Studio page. */
export const OutputDialog: React.FC<OutputDialogProps> = (p) => {
  const toLibrary = p.mode === "save";
  const oneFile = p.takeStems !== null && p.oneFile === true;
  const multi = p.takeStems !== null && !oneFile;
  // Initial focus only: a field that appears when the output choice changes must not take it.
  const opening = useRef(true);
  useEffect(() => {
    opening.current = false;
  }, []);
  // Several files have no filename field to start in: start on the body's first control.
  useEffect(() => {
    if (p.takeStems === null || p.oneFile === true) {
      return;
    }
    p.dialogRef.current
      ?.querySelector<HTMLElement>(
        ".ds-dialog-body :is(button, input, [tabindex]):not(:disabled):not([tabindex='-1'])"
      )
      ?.focus();
    // Opening only, like the filename field's autoFocus.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const count = p.takeStems?.length ?? 1;
  const [pickerOpen, setPickerOpen] = useState<boolean>(toLibrary && !p.folder);
  const [folderFilter, setFolderFilter] = useState<string>("");
  // Format, Files and Included start folded each time; their summaries show the current values.
  const [openRows, setOpenRows] = useState({ format: false, files: false, included: false });
  const toggleRow = (row: keyof typeof openRows) =>
    setOpenRows((o) => ({ ...o, [row]: !o[row] }));
  const info = formatInfo(p.formats, p.outputSpec.format);
  const qualityChoices: { kind: "depth" | "bitrate"; values: number[] } = info.lossless
    ? { kind: "depth", values: info.bit_depths }
    : { kind: "bitrate", values: info.bitrates_kbps };
  const asZip = multi && !toLibrary && p.zip;
  const title = p.takeStems !== null
    ? toLibrary
      ? `Save ${p.multiNoun} to library`
      : `Download ${p.multiNoun}`
    : toLibrary
    ? "Save to library"
    : "Download";
  const nameMissing = multi
    ? asZip && !p.zipName.trim().replace(/\.zip$/i, "").trim()
    : !stripExtension(p.formats, p.fileName.trim());
  const folderMissing = toLibrary && !p.folder;
  const verb = toLibrary ? "Save" : "Download";
  // "Source" is not a choice of its own: the value the source becomes in this format (the same
  // value when the format takes it) is preselected and says so. Picking it keeps following the
  // source (null in the spec); any other value is fixed.
  const out = p.storedAs?.outputs[p.outputSpec.format] ?? null;
  const depthSrc = out?.bit_depth ?? p.formats.default_bit_depth;
  const depthIn = p.storedAs
    ? p.storedAs.bit_depth !== null
      ? bitDepthLabel(p.storedAs.bit_depth, p.storedAs.float)
      : p.storedAs.kind
    : "";
  const depthNote = !depthIn
    ? ""
    : depthIn === bitDepthLabel(depthSrc)
    ? "same as source"
    : `source: ${depthIn}`;
  const depthPicked = p.outputSpec.bitDepth ?? depthSrc;
  const rateSrc = out?.sample_rate ?? p.soundRate;
  const rateNote = !p.storedAs
    ? "same as source"
    : p.storedAs.sample_rate === rateSrc
    ? "same as source"
    : `source: ${khz(p.storedAs.sample_rate)} kHz`;
  const ratePicked = p.outputSpec.sampleRate ?? rateSrc;
  const rateOptions = [...new Set([...info.sample_rates, rateSrc])]
    .sort((x, y) => x - y)
    .map((hz) =>
      hz === rateSrc
        ? { value: "source", label: `${khz(hz)} kHz (${rateNote})` }
        : { value: String(hz), label: `${khz(hz)} kHz` }
    );
  const formatSummary = [
    info.label,
    info.lossless ? bitDepthLabel(depthPicked) : `${p.outputSpec.bitrate} kbps`,
    `${khz(ratePicked)} kHz`,
  ].join(" · ");
  const confirmLabel = asZip
    ? `Download zip (${count} file${count === 1 ? "" : "s"})`
    : multi
    ? `${verb} ${count} file${count === 1 ? "" : "s"}`
    : verb;
  const closeUnlessBusy = () => {
    if (!p.busy) {
      p.onClose();
    }
  };

  return (
    <div
      className="ds-scrim"
      onClick={(e) => {
        if (e.target === e.currentTarget) {
          closeUnlessBusy();
        }
      }}
    >
      <div
        ref={p.dialogRef}
        aria-busy={p.busy}
        className="ds-dialog sfx-output-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="save-dialog-title"
      >
        <div
          className="ds-dialog-head"
          style={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}
        >
          <span id="save-dialog-title">{title}</span>
          <button
            type="button"
            disabled={p.busy}
            onClick={p.onClose}
            className="sfx-icon-btn"
            aria-label="Close dialog"
          >
            <X size={16} />
          </button>
        </div>
        <fieldset
          disabled={p.busy}
          className="ds-dialog-body sfx-dialog-fieldset"
          style={{ display: "flex", flexDirection: "column", gap: "var(--space-3)" }}
        >
          {p.oneFile !== null && p.takeStems !== null && (
            <>
              <span className="ds-input-label">Output</span>
              <div className="ds-segmented" role="group" aria-label="Output">
                {[
                  { on: false, label: "Separate files" },
                  { on: true, label: "One file with markers" },
                ].map(({ on, label }) => (
                  <button
                    key={label}
                    type="button"
                    aria-pressed={oneFile === on}
                    onClick={() => p.setOneFile(on)}
                    className={`ds-segmented-item ${oneFile === on ? "active" : ""}`}
                  >
                    {label}
                  </button>
                ))}
              </div>
            </>
          )}

          {multi ? (
            <>
              {!toLibrary && (
                <label
                  role="checkbox"
                  aria-checked={p.zip}
                  aria-disabled={p.busy}
                  tabIndex={p.busy ? -1 : 0}
                  className="ds-check"
                  onKeyDown={(e) => {
                    if (e.key === " " || e.key === "Enter") {
                      e.preventDefault();
                      if (!e.repeat) {
                        e.currentTarget.click();
                      }
                    }
                  }}
                  onClick={() => {
                    if (!p.busy) {
                      p.setZip(!p.zip);
                    }
                  }}
                >
                  <div className={`ds-checkbox ${p.zip ? "on" : ""}`}>
                    {p.zip && <div className="ds-checkbox-inner" />}
                  </div>
                  <span className="ds-check-label" style={{ fontSize: "var(--font-size-xs)" }}>
                    Download as one zip file
                  </span>
                </label>
              )}
              {asZip && (
                <>
                  <label className="ds-input-label" htmlFor="save-zipname">
                    Zip filename
                  </label>
                  <div className="ds-input-box">
                    <input
                      id="save-zipname"
                      type="text"
                      className="ds-input"
                      style={{ fontFamily: "var(--font-mono)" }}
                      value={p.zipName}
                      onChange={(e) => p.setZipName(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === "Enter") {
                          e.preventDefault();
                          if (!e.repeat) {
                            p.onConfirm();
                          }
                        } else if (e.key === "Escape") {
                          e.preventDefault();
                          closeUnlessBusy();
                        }
                      }}
                      spellCheck={false}
                    />
                  </div>
                </>
              )}
            </>
          ) : (
            <>
              <label className="ds-input-label" htmlFor="save-filename">
                Filename
              </label>
              <div className="ds-input-box">
                <input
                  id="save-filename"
                  type="text"
                  autoFocus={opening.current}
                  className="ds-input"
                  style={{ fontFamily: "var(--font-mono)" }}
                  value={p.fileName}
                  onChange={(e) => p.setFileName(e.target.value)}
                  onFocus={(e) => e.currentTarget.select()}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") {
                      e.preventDefault();
                      if (!e.repeat) {
                        // a held Enter that opened the dialog must not also save
                        p.onConfirm();
                      }
                    } else if (e.key === "Escape") {
                      e.preventDefault();
                      closeUnlessBusy();
                    }
                  }}
                  spellCheck={false}
                />
              </div>
            </>
          )}

          {toLibrary && (
            <>
              <span className="ds-input-label">Library folder</span>
              <div className="sfx-folder-choice">
                <span
                  className={`sfx-folder-choice-path ${p.folder ? "" : "empty"}`}
                  title={p.folder || undefined}
                >
                  {/* rtl on the box clips long paths at the start; bdi keeps the path itself ltr */}
                  <bdi dir="ltr">{p.folder || "Choose a folder"}</bdi>
                </span>
                <button
                  type="button"
                  className="ds-btn ds-btn-ghost ds-btn-sm"
                  aria-expanded={pickerOpen}
                  onClick={() => setPickerOpen((v) => !v)}
                >
                  {pickerOpen ? "Done" : "Change"}
                </button>
              </div>
              {pickerOpen && (
                <div className="sfx-folder-picker">
                  <div className="ds-input-box">
                    <input
                      type="text"
                      className="ds-input"
                      value={folderFilter}
                      onChange={(e) => setFolderFilter(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === "Escape") {
                          e.preventDefault();
                          closeUnlessBusy();
                        }
                      }}
                      aria-label="Filter library folders"
                      placeholder="Filter folders..."
                      spellCheck={false}
                    />
                  </div>
                  <div className="sfx-folder-picker-tree ds-scroll">
                    <FolderTree
                      folders={p.folders}
                      roots={p.roots}
                      selected={p.folder ? [p.folder] : []}
                      filterText={folderFilter}
                      onToggle={p.setFolder}
                      mode="pick"
                    />
                  </div>
                </div>
              )}
            </>
          )}

          {toLibrary && !multi && (
            <label
              role="checkbox"
              aria-checked={p.overwrite}
              aria-disabled={p.busy}
              tabIndex={p.busy ? -1 : 0}
              className="ds-check"
              onKeyDown={(e) => {
                if (e.key === " " || e.key === "Enter") {
                  e.preventDefault();
                  if (!e.repeat) {
                    e.currentTarget.click();
                  }
                }
              }}
              onClick={() => {
                if (!p.busy) {
                  p.setOverwrite(!p.overwrite);
                }
              }}
            >
              <div className={`ds-checkbox ${p.overwrite ? "on" : ""}`}>
                {p.overwrite && <div className="ds-checkbox-inner" />}
              </div>
              <span className="ds-check-label" style={{ fontSize: "var(--font-size-xs)" }}>
                Replace file if it already exists
              </span>
            </label>
          )}
          <div className="sfx-disclosure-group">
            <Disclosure
              label="Format"
              summary={formatSummary}
              open={openRows.format}
              onToggle={() => toggleRow("format")}
            >
              <div className="ds-segmented" role="group" aria-label="Format">
                {p.formats.formats.map(({ format: value, label }) => (
                  <button
                    key={value}
                    type="button"
                    aria-pressed={p.outputSpec.format === value}
                    // Markers are written into WAV only.
                    disabled={oneFile && value !== "wav"}
                    onClick={() => p.setOutputSpec({ ...p.outputSpec, format: value })}
                    className={`ds-segmented-item ${p.outputSpec.format === value ? "active" : ""}`}
                  >
                    {label}
                  </button>
                ))}
              </div>

              {qualityChoices.kind === "depth" ? (
                <>
                  <span className="ds-input-label">Bit depth</span>
                  <div className="ds-segmented" role="group" aria-label="Bit depth">
                    {qualityChoices.values.map((d) => {
                      const isSrc = d === depthSrc;
                      const on = depthPicked === d;
                      return (
                        <button
                          key={d}
                          type="button"
                          aria-pressed={on}
                          onClick={() =>
                            p.setOutputSpec({ ...p.outputSpec, bitDepth: isSrc ? null : d })
                          }
                          className={`ds-segmented-item ds-tnum ${on ? "active" : ""}`}
                        >
                          {d === 32 ? "32 float" : `${d}-bit`}
                          {isSrc && depthNote && (
                            <span className="sfx-source-note"> ({depthNote})</span>
                          )}
                        </button>
                      );
                    })}
                  </div>
                </>
              ) : (
                <>
                  <span className="ds-input-label">Bitrate (kbps)</span>
                  <div className="ds-segmented" role="group" aria-label="Bitrate">
                    {qualityChoices.values.map((r) => (
                      <button
                        key={r}
                        type="button"
                        aria-pressed={p.outputSpec.bitrate === r}
                        onClick={() => p.setOutputSpec({ ...p.outputSpec, bitrate: r })}
                        className={`ds-segmented-item ds-tnum ${
                          p.outputSpec.bitrate === r ? "active" : ""
                        }`}
                      >
                        {r}
                      </button>
                    ))}
                  </div>
                </>
              )}

              <span className="ds-input-label" id="save-rate-label">
                Sample rate
              </span>
              <DsSelect
                value={ratePicked === rateSrc ? "source" : String(ratePicked)}
                onChange={(v) =>
                  p.setOutputSpec({ ...p.outputSpec, sampleRate: v === "source" ? null : Number(v) })
                }
                ariaLabel="Sample rate"
                width={230}
                disabled={p.busy}
                options={rateOptions}
              />
            </Disclosure>
            {multi && (
              <Disclosure
                label="Files"
                summary={`${count} file${count === 1 ? "" : "s"}`}
                open={openRows.files}
                onToggle={() => toggleRow("files")}
              >
                  <ul className="sfx-output-files ds-tnum ds-scroll" aria-label="Files">
                    {(p.takeStems ?? []).map((stem) => (
                      <li key={stem}>{`${stem}${extensionOf(p.formats, p.outputSpec)}`}</li>
                    ))}
                  </ul>
              </Disclosure>
            )}
            {p.included.length > 0 && (
              <Disclosure
                className="sfx-included"
                label="Included"
                summary={p.included.join(" · ")}
                open={openRows.included}
                onToggle={() => toggleRow("included")}
              >
                <ul className="sfx-included-list">
                  {p.included.map((line) => (
                    <li key={line}>
                      <Check size={12} aria-hidden="true" />
                      {line}
                    </li>
                  ))}
                </ul>
              </Disclosure>
            )}
          </div>
          <span className="sfx-rack-hint">
            {toLibrary
              ? "Indexed as soon as it is saved."
              : multi && !asZip
              ? "Each file downloads separately; your browser may ask to allow multiple downloads."
              : "Saved to your browser's downloads folder."}
          </span>
          {p.errMsg && (
            <span className="sfx-status-err" role="alert">
              {p.errMsg}
            </span>
          )}
        </fieldset>
        <div className="ds-dialog-foot">
          <button
            type="button"
            className="ds-btn ds-btn-ghost ds-btn-sm"
            disabled={p.busy}
            onClick={p.onClose}
          >
            Cancel
          </button>
          {/* aria-disabled, not disabled, while busy: it keeps focus in the dialog */}
          <button
            ref={p.confirmRef}
            type="button"
            className="ds-btn ds-btn-primary ds-btn-sm"
            disabled={nameMissing || folderMissing}
            aria-disabled={p.busy || p.waiting}
            onClick={p.onConfirm}
          >
            {p.showSpinner && <span className="ds-spinner sfx-btn-spinner" aria-hidden="true" />}
            {p.showSpinner ? (toLibrary ? "Saving…" : "Encoding…") : confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
};

/** 44100 -> "44.1", 48000 -> "48", 22050 -> "22.05". */
function khz(hz: number): string {
  return String(Number((hz / 1000).toFixed(2)));
}
