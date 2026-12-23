import React from "react";
import { Link2, Pencil, Play, RotateCcw, Scissors, Square } from "lucide-react";
import { DsRange } from "../../components/DsRange";
import type { SplitRow, SplitSegment, SplitSpec } from "../audio/fxClient";
import type { Registry } from "../chain/registry";
import { LabelWithTip } from "./LabelWithTip";

interface SplitPanelsProps {
  spec: SplitSpec;
  setSpec: (next: (s: SplitSpec) => SplitSpec) => void;
  /** Each setting's range, from the backend. */
  limits: Registry["split"];
  onReset: () => void;
  /** The pieces listed; joined ones share a file. */
  rows: SplitRow[];
  /** The files they make. `included`, `stems` and the callbacks that say file use its index. */
  files: SplitSegment[];
  /** Per file: false when it is left out of Download and Save. */
  included: boolean[];
  onToggleIncluded: (file: number) => void;
  stems: string[];
  /** Name a file; an empty name goes back to the default one. */
  onRename: (file: number, name: string) => void;
  /** Something was joined, moved or placed by hand, so Reset cuts has something to undo. */
  cutsChanged: boolean;
  /** Cuts placed or moved by hand. */
  addedCount: number;
  /** Back to the cuts the pauses give: no joins, no hand-placed cuts. */
  onResetCuts: () => void;
  /** Add a cut at the playhead. */
  onAddCut: () => void;
  sampleRate: number;
  activePiece: number;
  /** The file selected with all its joined pieces; null while a single piece is. */
  activeFile: number | null;
  playingPiece: number | null;
  playingFile: number | null;
  onSelect: (piece: number) => void;
  onSelectFile: (file: number) => void;
  onPlay: (piece: number) => void;
  /** Play a file's joined pieces as one sound. */
  onPlayJoined: (file: number) => void;
  onStop: () => void;
  /** Join a piece with the next one, or unjoin the two. */
  onToggleJoin: (piece: number) => void;
}

interface RowProps {
  label: string;
  tip: string;
  value: number;
  min: number;
  max: number;
  step: number;
  readout: string;
  onChange: (v: number) => void;
}

const Row: React.FC<RowProps> = ({
  label,
  tip,
  value,
  min,
  max,
  step,
  readout,
  onChange,
}) => (
  <div className="sfx-rack-row">
    <LabelWithTip label={label} tip={tip} />
    <div className="sfx-rack-control-inline">
      <DsRange
        aria-label={label}
        min={min}
        max={max}
        step={step}
        value={value}
        onChange={(e) => onChange(Number(e.target.value))}
      />
      <span className="sfx-val-readout ds-tnum">{readout}</span>
    </div>
  </div>
);

const fmtTime = (samples: number, sr: number): string => {
  const t = samples / sr;
  const m = Math.floor(t / 60);
  const s = t - m * 60;
  return `${m}:${s.toFixed(2).padStart(5, "0")}`;
};

const fmtLength = (span: SplitSegment, sr: number): string =>
  `${((span.end - span.start) / sr).toFixed(2)} s`;

interface PieceNameProps {
  /** What the name belongs to, for screen readers: "piece 2" or "joined pieces 2 to 4". */
  what: string;
  name: string;
  onRename: (name: string) => void;
}

/** A piece's name with a pencil that turns it into a text field: Enter or leaving the field
 * keeps the name, Escape drops the change, an empty name goes back to the default. */
const PieceName: React.FC<PieceNameProps> = ({ what, name, onRename }) => {
  const [editing, setEditing] = React.useState(false);
  const cancelled = React.useRef(false);
  const done = (value: string) => {
    setEditing(false);
    if (!cancelled.current && value.trim() !== name) {
      onRename(value);
    }
    cancelled.current = false;
  };
  if (editing) {
    return (
      <span className="sfx-split-name-cell">
        <input
          autoFocus
          type="text"
          aria-label={`Name of ${what}`}
          maxLength={120}
          defaultValue={name}
          className="sfx-num-input sfx-split-name-input"
          onFocus={(e) => e.currentTarget.select()}
          onClick={(e) => e.stopPropagation()}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              e.currentTarget.blur();
            } else if (e.key === "Escape") {
              cancelled.current = true;
              e.currentTarget.blur();
            }
          }}
          onBlur={(e) => done(e.currentTarget.value)}
        />
      </span>
    );
  }
  return (
    <span className="sfx-split-name-cell">
      <span className="sfx-split-name ds-tnum" title={name}>
        {name}
      </span>
      <button
        type="button"
        className="sfx-icon-btn"
        aria-label={`Rename ${what}`}
        title="Rename: this is the file name"
        onClick={(e) => {
          e.stopPropagation();
          setEditing(true);
        }}
      >
        <Pencil size={13} />
      </button>
    </span>
  );
};

/** One piece. Its file's switch and name stand on the file's first piece, and Play joined on the
 * second, so joining moves no row. The link on its lower edge joins it with the next piece. */
const PieceRow: React.FC<
  SplitPanelsProps & {
    index: number;
    first: number;
    last: number;
    /** The pointer is on the file's side of one of its pieces, where a click selects them all. */
    fileHover: boolean;
    onFileHover: (file: number | null) => void;
  }
> = ({ index: i, first, last, ...p }) => {
  const row = p.rows[i];
  const file = row.piece;
  const next = p.rows.at(i + 1);
  const grouped = last > first;
  const joinedOn = i < last;
  const what = grouped ? `joined pieces ${first + 1} to ${last + 1}` : `piece ${i + 1}`;
  const on = p.included[file] !== false;
  const playing = p.playingPiece === i;
  const playingJoined = p.playingFile === file;
  const classes = [
    "sfx-split-row",
    (p.activeFile === null ? p.activePiece === i : p.activeFile === file) ? "active" : "",
    grouped && p.activeFile === file ? "whole" : "",
    grouped && p.fileHover ? "file-hover" : "",
    on ? "" : "left-out",
    grouped ? "grouped" : "",
    i === first ? "file-start" : "",
    joinedOn ? "" : "file-end",
  ];
  return (
    <li className={classes.filter(Boolean).join(" ")} onClick={() => p.onSelect(i)}>
      <span
        className="sfx-split-file"
        onClick={(e) => {
          if (grouped) {
            e.stopPropagation();
            p.onSelectFile(file);
          }
        }}
        onMouseEnter={() => p.onFileHover(file)}
        onMouseLeave={() => p.onFileHover(null)}
      >
        {i === first ? (
          <>
            <button
              type="button"
              role="switch"
              aria-checked={on}
              aria-label={`Include ${what}`}
              title={
                on
                  ? "Included in Download and Save (click to leave it out)"
                  : "Left out of Download and Save (click to include it)"
              }
              className="ds-switch-item sfx-module-switch sfx-split-include"
              onClick={(e) => {
                e.stopPropagation();
                p.onToggleIncluded(file);
              }}
            >
              <span className={`ds-switch-track ${on ? "on" : ""}`}>
                <span className="ds-switch-thumb" />
              </span>
            </button>
            <PieceName
              what={what}
              name={p.stems[file]}
              onRename={(name) => p.onRename(file, name)}
            />
          </>
        ) : i === first + 1 ? (
          <span className="sfx-split-joined">
            <button
              type="button"
              className={`ds-btn ds-btn-ghost ds-btn-sm ${playingJoined ? "playing" : ""}`}
              title={playingJoined ? "Stop" : "Play the joined pieces as one sound"}
              onClick={(e) => {
                e.stopPropagation();
                if (playingJoined) {
                  p.onStop();
                } else {
                  p.onPlayJoined(file);
                }
              }}
            >
              {playingJoined ? <Square size={12} /> : <Play size={12} />}
              {playingJoined ? "Stop joined" : "Play joined"}
            </button>
            <span
              className="sfx-rack-hint ds-tnum"
              title="Length of the joined file, including the pauses between its pieces"
            >
              {fmtLength(p.files[file], p.sampleRate)}
            </span>
          </span>
        ) : null}
      </span>
      <button
        type="button"
        className={`sfx-icon-btn sfx-split-play ${playing ? "playing" : ""}`}
        aria-label={playing ? `Stop piece ${i + 1}` : `Play piece ${i + 1}`}
        title={playing ? "Stop" : "Play this piece (P)"}
        onClick={(e) => {
          e.stopPropagation();
          if (playing) {
            p.onStop();
          } else {
            p.onPlay(i);
          }
        }}
      >
        {playing ? <Square size={13} /> : <Play size={13} />}
      </button>
      <span className="sfx-split-time ds-tnum">{fmtTime(row.start, p.sampleRate)}</span>
      <span className="sfx-split-time ds-tnum">{fmtLength(row, p.sampleRate)}</span>
      {next && (
        <button
          type="button"
          className={`sfx-icon-btn sfx-split-link ${joinedOn ? "joined" : ""}`}
          aria-label={`${joinedOn ? "Unjoin" : "Join"} pieces ${i + 1} and ${i + 2}`}
          title={joinedOn ? "Unjoin these pieces (J)" : "Join these pieces (J)"}
          onClick={(e) => {
            e.stopPropagation();
            p.onToggleJoin(i);
          }}
        >
          <Link2 size={15} />
        </button>
      )}
    </li>
  );
};

/** Split page: detection settings and the list of pieces. */
export const SplitPanels: React.FC<SplitPanelsProps> = (p) => {
  const set =
    <K extends keyof SplitSpec>(key: K) =>
    (v: SplitSpec[K]) =>
      p.setSpec((s) => ({ ...s, [key]: v }));
  const L = p.limits;
  const leftOut = p.included.filter((on) => !on).length;
  const [hoverFile, setHoverFile] = React.useState<number | null>(null);
  /** Per file, its first and last piece in the list. */
  const spans = React.useMemo(() => {
    const out: { first: number; last: number }[] = [];
    p.rows.forEach((row, i) => {
      out[row.piece] = { first: out[row.piece]?.first ?? i, last: i };
    });
    return out;
  }, [p.rows]);
  return (
    <div className="sfx-split-grid">
      <section className="sfx-rack-card">
        <div className="sfx-rack-card-head">
          <span className="ds-panel-title">Pause Detection</span>
          <button
            type="button"
            onClick={p.onReset}
            className="ds-btn ds-btn-ghost ds-btn-sm"
          >
            <RotateCcw size={12} />
            Reset
          </button>
        </div>
        <div className="sfx-rack-fields">
          <Row
            label="Threshold"
            tip="Quieter than this counts as silence. Raise it for a noisy room tone, lower it if quiet word endings get cut."
            value={p.spec.threshold_db}
            min={L.threshold_db.min}
            max={L.threshold_db.max}
            step={1}
            readout={`${p.spec.threshold_db} dB`}
            onChange={set("threshold_db")}
          />
          <Row
            label="Min pause"
            tip="A silence must last this long to become a cut. Lines often have short pauses inside (breaths, commas): set this longer than those, shorter than the gaps between lines."
            value={p.spec.min_pause_ms}
            min={L.min_pause_ms.min}
            max={L.min_pause_ms.max}
            step={10}
            readout={`${p.spec.min_pause_ms} ms`}
            onChange={set("min_pause_ms")}
          />
          <Row
            label="Padding"
            tip="Room tone kept before and after each piece, so words don't start or stop abruptly. Never more than half the pause, so pieces never overlap."
            value={p.spec.padding_ms}
            min={L.padding_ms.min}
            max={L.padding_ms.max}
            step={10}
            readout={`${p.spec.padding_ms} ms`}
            onChange={set("padding_ms")}
          />
          <Row
            label="Min piece"
            tip="Pieces shorter than this (a cough, a click, a lone breath) are merged into the neighbour across the shorter pause."
            value={p.spec.min_piece_ms}
            min={L.min_piece_ms.min}
            max={L.min_piece_ms.max}
            step={50}
            readout={`${(p.spec.min_piece_ms / 1000).toFixed(2)} s`}
            onChange={set("min_piece_ms")}
          />
          <div className="sfx-rack-row">
            <LabelWithTip
              label="Fade"
              tip="Fade each piece in and out at its cut edges, so a cut never clicks. In one file, only where a piece was cut out is faded."
            />
            <div className="sfx-rack-control-inline">
              <div className="sfx-fade-switch">
                <button
                  type="button"
                  role="switch"
                  aria-checked={p.spec.fade}
                  aria-label="Fade piece edges"
                  className="ds-switch-item sfx-module-switch"
                  onClick={() => set("fade")(!p.spec.fade)}
                >
                  <span
                    className={`ds-switch-track ${p.spec.fade ? "on" : ""}`}
                  >
                    <span className="ds-switch-thumb" />
                  </span>
                </button>
              </div>
              <div className="sfx-fade-field">
                <input
                  aria-label="Fade length (ms)"
                  type="number"
                  min={L.fade_ms.min}
                  max={L.fade_ms.max}
                  step={1}
                  value={p.spec.fade_ms}
                  disabled={!p.spec.fade}
                  onChange={(e) =>
                    set("fade_ms")(
                      Math.min(
                        L.fade_ms.max,
                        Math.max(
                          L.fade_ms.min,
                          Number(e.target.value) || L.fade_ms.min,
                        ),
                      ),
                    )
                  }
                  className="sfx-num-input ds-tnum"
                />
                <span className="ds-tnum sfx-fade-unit">ms</span>
              </div>
            </div>
          </div>
        </div>
      </section>

      <section className="sfx-rack-card sfx-split-pieces" aria-label="Pieces">
        <div className="sfx-rack-card-head">
          <span className="ds-panel-title">Pieces</span>
          <span className="sfx-rack-hint ds-tnum">
            {p.rows.length} piece{p.rows.length === 1 ? "" : "s"}
            {p.files.length < p.rows.length
              ? ` in ${p.files.length} file${p.files.length === 1 ? "" : "s"}`
              : ""}
            {leftOut > 0 ? ` · ${leftOut} left out` : ""}
            {p.addedCount > 0 ? ` · ${p.addedCount} placed by hand` : ""}
          </span>
          <div className="sfx-rack-card-actions">
            {p.cutsChanged && (
              <button
                type="button"
                onClick={p.onResetCuts}
                className="ds-btn ds-btn-ghost ds-btn-sm"
                title="Back to the cuts the pauses give: undo every join and remove the cuts placed by hand"
              >
                <RotateCcw size={12} />
                Reset cuts
              </button>
            )}
            <button
              type="button"
              onClick={p.onAddCut}
              className="ds-btn ds-btn-ghost ds-btn-sm"
              title="Add a cut at the playhead. Or double-click the waveform; drag a cut to move it, click one to remove it (or join the pieces)."
            >
              <Scissors size={12} />
              Add cut
            </button>
          </div>
        </div>
        {p.rows.length === 0 ? (
          <div className="sfx-rack-hint" style={{ padding: "var(--space-3)" }}>
            Nothing above the threshold. Lower the threshold to find the sound.
          </div>
        ) : (
          <ol className="sfx-split-list ds-scroll">
            {p.rows.map((row, i) => (
              <PieceRow
                key={`${row.start}-${row.end}`}
                {...p}
                index={i}
                {...spans[row.piece]}
                fileHover={hoverFile === row.piece}
                onFileHover={setHoverFile}
              />
            ))}
          </ol>
        )}
      </section>
    </div>
  );
};
