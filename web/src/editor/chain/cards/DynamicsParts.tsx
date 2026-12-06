/**
 * What the dynamics modules' cards share (ADR 0016 item 7): the transfer curve with the sound's
 * level on it, the gain-reduction meter, and which moment they show (the playhead's while
 * playing, else the loudest). Each card draws them from its module's trace (chain/dynamics.ts).
 */

import React, { useEffect, useId, useMemo, useRef, useState } from "react";
import type { DynamicsTrace } from "../dynamics";

/** What a dynamics card needs beyond its parameters: the backend's trace of the module, the
 * sound reaching it and the playhead. */
export interface DynamicsLive {
  /** The module's gain-reduction trace, measured by the backend from its last render (null until
   * one arrives, or when the module is not the one viewed: then `hint` says why). */
  trace: DynamicsTrace | null;
  /** The sound reaching the module, or null when it is not known here. */
  input: Float32Array[] | null;
  hint?: string;
  sampleRate: number;
  /** The playhead in `input`'s frames, or null when stopped. */
  position: () => number | null;
  playing: boolean;
}

/** While playing, the meter shows the most reduction over this long before the playhead (ms), so
 * it reads steadily instead of flickering at frame rate. */
export const METER_HOLD_MS = 60;
const W = 128;

const fmtDb = (db: number) => (db > -0.05 ? "0.0" : db.toFixed(1));

/** The hop to mark: the playhead's while playing, else the loudest moment. */
export function useMarkedHop(
  trace: DynamicsTrace | null,
  live: DynamicsLive | null
): { hop: number; now: boolean } | null {
  const [now, setNow] = useState<number | null>(null);
  const playing = Boolean(live?.playing);
  // The latest position getter, so a new `live` object from the parent does not restart the loop.
  const position = useRef(live?.position);
  position.current = live?.position;
  useEffect(() => {
    if (!playing || !trace) {
      setNow(null);
      return;
    }
    let raf = 0;
    const tick = () => {
      const p = position.current?.() ?? null;
      const h = p === null ? null : Math.max(0, Math.min(trace.gainDb.length - 1, Math.floor(p / trace.hop)));
      setNow((prev) => (prev === h ? prev : h));
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [playing, trace]);
  const loudest = useMemo(() => {
    if (!trace || trace.levelDb.length === 0) {
      return null;
    }
    let at = 0;
    for (let i = 1; i < trace.levelDb.length; i++) {
      if (trace.levelDb[i] > trace.levelDb[at]) {
        at = i;
      }
    }
    return at;
  }, [trace]);
  if (now !== null) {
    return { hop: now, now: true };
  }
  return loudest === null ? null : { hop: loudest, now: false };
}

/** The level (dB) and reduction (dB, <= 0) a card shows for its marked moment: the reduction
 * held over METER_HOLD_MS while playing, the most anywhere while stopped. */
export function markedReadout(
  trace: DynamicsTrace | null,
  marked: { hop: number; now: boolean } | null
): { levelDb: number | null; gainDb: number | null; now: boolean } {
  if (!trace || !marked || trace.gainDb.length === 0) {
    return { levelDb: null, gainDb: null, now: Boolean(marked?.now) };
  }
  // Clamped: the playhead's hop can outrun a trace that just got shorter (a trim while playing).
  const hop = Math.min(marked.hop, trace.gainDb.length - 1);
  let gainDb = trace.minGainDb;
  if (marked.now) {
    // A hop is about 1 ms (backend/fx/traces.py).
    gainDb = 0;
    for (let i = Math.max(0, hop - METER_HOLD_MS + 1); i <= hop; i++) {
      gainDb = Math.min(gainDb, trace.gainDb[i]);
    }
  }
  return { levelDb: trace.levelDb[hop], gainDb, now: marked.now };
}

/**
 * A transfer curve: input level (dB) across, output level up, from `minDb` to 0 dBFS, with the
 * 1:1 line, the threshold, the knee zone and the sound's level on the curve.
 */
export const TransferGraph: React.FC<{
  transfer: (levelDb: number) => number;
  thresholdDb: number;
  kneeDb: number;
  minDb: number;
  levelDb: number | null;
  now: boolean;
  label: string;
}> = ({ transfer, thresholdDb, kneeDb, minDb, levelDb, now, label }) => {
  const toX = (db: number) => ((Math.max(minDb, Math.min(0, db)) - minDb) / -minDb) * W;
  const toY = (db: number) => W - ((Math.max(minDb, Math.min(0, db)) - minDb) / -minDb) * W;
  const pts: string[] = [];
  for (let i = 0; i <= 96; i++) {
    const x = minDb + (i / 96) * -minDb;
    pts.push(`${toX(x).toFixed(1)},${toY(transfer(x)).toFixed(1)}`);
  }
  const kneeLo = thresholdDb - kneeDb / 2;
  const kneeHi = thresholdDb + kneeDb / 2;
  const showDot = levelDb !== null && levelDb > minDb;
  const clipId = `sfx-dyn-clip-${useId().replace(/:/g, "")}`;
  return (
    <svg className="sfx-dyn-curve" viewBox={`0 0 ${W} ${W}`} role="img" aria-label={label}>
      <defs>
        <clipPath id={clipId}>
          <rect x="0" y="0" width={W} height={W} />
        </clipPath>
      </defs>
      <rect className="sfx-graph-frame" x="0.5" y="0.5" width={W - 1} height={W - 1} />
      <line className="sfx-graph-identity" x1="0" y1={W} x2={W} y2="0" />
      {kneeDb > 0 && (
        <rect
          className="sfx-graph-knee-zone"
          x={toX(kneeLo)}
          y="0"
          width={Math.max(0, toX(kneeHi) - toX(kneeLo))}
          height={W}
        />
      )}
      <line className="sfx-graph-threshold" x1={toX(thresholdDb)} y1="0" x2={toX(thresholdDb)} y2={W} />
      <polyline className="sfx-graph-curve" points={pts.join(" ")} clipPath={`url(#${clipId})`} />
      {showDot && (
        <circle
          className={`sfx-graph-level-dot ${now ? "now" : ""}`}
          cx={toX(levelDb)}
          cy={toY(transfer(levelDb))}
          r="4"
        />
      )}
    </svg>
  );
};

/** The reduction meter, or, when the module has no trace here, the hint that says how to get it: a meter with nothing to measure would only show a dash. Both share one slot
 * of fixed height, so the card keeps its size whichever is shown. */
export const ReductionReadout: React.FC<{
  db: number | null;
  now: boolean;
  rangeDb: number;
  live: DynamicsLive | null;
  className?: string;
}> = ({ db, now, rangeDb, live, className }) => (
  <div className={`sfx-dyn-readout ${className ?? ""}`}>
    {!live?.trace && live?.hint ? (
      <p className="sfx-card-hint sfx-dyn-hint">{live.hint}</p>
    ) : (
      <ReductionMeter db={db} now={now} rangeDb={rangeDb} />
    )}
  </div>
);

/** Gain reduction as an amount (dB taken off): now while playing, the most while stopped. A full
 * bar is `rangeDb`. */
export const ReductionMeter: React.FC<{ db: number | null; now: boolean; rangeDb: number }> = ({
  db,
  now,
  rangeDb,
}) => {
  const amount = db === null ? 0 : Math.min(rangeDb, -db);
  const text = db === null ? "–" : `${fmtDb(db)} dB`;
  return (
    <div className="ds-progress-row sfx-dyn-meter">
      <div className="ds-progress-label">
        <span>{now ? "Reduction" : "Most reduction"}</span>
        <span className="ds-progress-pct ds-tnum sfx-dyn-meter-value">{text}</span>
      </div>
      <div
        className="ds-progress-track"
        role="meter"
        aria-label="Gain reduction"
        aria-valuemin={0}
        aria-valuemax={rangeDb}
        aria-valuenow={amount}
        aria-valuetext={db === null ? "not measured" : `${fmtDb(db)} dB ${now ? "now" : "at most"}`}
      >
        <div
          className="ds-progress-fill sfx-dyn-meter-fill"
          style={{ width: `${((amount / rangeDb) * 100).toFixed(1)}%` }}
        />
      </div>
    </div>
  );
};
