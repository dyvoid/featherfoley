/**
 * The Compressor's card: its knobs, its transfer curve with the sound's level on it, and a
 * gain-reduction meter. Everything drawn follows the knobs at once (ADR 0017): the curve is a
 * pure function of the parameters, and the level and reduction come from running the
 * compressor's own detector over the sound reaching it (chain/compressor.ts).
 */

import React, { useEffect, useId, useMemo, useRef, useState } from "react";
import {
  compressorSettings,
  transferDb,
  useCompressorTrace,
  type CompressorSettings,
  type CompressorTrace,
} from "../compressor";
import { isShown, LevelInfo, ParamChoice, ParamKnob, ParamSwitch, schemaOf, type CardProps } from "./params";

/** What the card needs beyond its parameters: the sound reaching the module and the playhead. */
export interface CompressorLive {
  /** The sound reaching the module, or null when it is not known here (then `hint` says why). */
  input: Float32Array[] | null;
  hint?: string;
  sampleRate: number;
  /** The playhead in `input`'s frames, or null when stopped. */
  position: () => number | null;
  playing: boolean;
}

/** The graph's level range (dB): input and output, bottom-left to top-right. */
const GRAPH_MIN_DB = -60;
/** The meter's range (dB of reduction). */
export const METER_RANGE_DB = 24;
/** While playing, the meter shows the most reduction over this long before the playhead (ms), so
 * it reads steadily instead of flickering at frame rate. */
export const METER_HOLD_MS = 60;
const W = 128;

const toX = (db: number) => ((Math.max(GRAPH_MIN_DB, Math.min(0, db)) - GRAPH_MIN_DB) / -GRAPH_MIN_DB) * W;
const toY = (db: number) => W - ((Math.max(GRAPH_MIN_DB, Math.min(0, db)) - GRAPH_MIN_DB) / -GRAPH_MIN_DB) * W;
const fmtDb = (db: number) => (db > -0.05 ? "0.0" : db.toFixed(1));

/** The hop to mark: the playhead's while playing, else the loudest moment. */
function useMarkedHop(trace: CompressorTrace | null, live: CompressorLive | null): { hop: number; now: boolean } | null {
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

const TransferGraph: React.FC<{ s: CompressorSettings; levelDb: number | null; now: boolean }> = ({
  s,
  levelDb,
  now,
}) => {
  const pts: string[] = [];
  for (let i = 0; i <= 96; i++) {
    const x = GRAPH_MIN_DB + (i / 96) * -GRAPH_MIN_DB;
    pts.push(`${toX(x).toFixed(1)},${toY(transferDb(x, s)).toFixed(1)}`);
  }
  const kneeLo = s.thresholdDb - s.kneeDb / 2;
  const kneeHi = s.thresholdDb + s.kneeDb / 2;
  const showDot = levelDb !== null && levelDb > GRAPH_MIN_DB;
  const clipId = `sfx-comp-clip-${useId().replace(/:/g, "")}`;
  return (
    <svg
      className="sfx-comp-curve"
      viewBox={`0 0 ${W} ${W}`}
      role="img"
      aria-label={`Compressor curve: threshold ${s.thresholdDb.toFixed(1)} dB, ratio ${s.ratio.toFixed(1)}:1, knee ${s.kneeDb.toFixed(1)} dB`}
    >
      <defs>
        <clipPath id={clipId}>
          <rect x="0" y="0" width={W} height={W} />
        </clipPath>
      </defs>
      <rect className="sfx-graph-frame" x="0.5" y="0.5" width={W - 1} height={W - 1} />
      <line className="sfx-graph-identity" x1="0" y1={W} x2={W} y2="0" />
      {s.kneeDb > 0 && (
        <rect
          className="sfx-graph-knee-zone"
          x={toX(kneeLo)}
          y="0"
          width={Math.max(0, toX(kneeHi) - toX(kneeLo))}
          height={W}
        />
      )}
      <line className="sfx-graph-threshold" x1={toX(s.thresholdDb)} y1="0" x2={toX(s.thresholdDb)} y2={W} />
      <polyline className="sfx-graph-curve" points={pts.join(" ")} clipPath={`url(#${clipId})`} />
      {showDot && (
        <circle
          className={`sfx-graph-level-dot ${now ? "now" : ""}`}
          cx={toX(levelDb)}
          cy={toY(transferDb(levelDb, s))}
          r="4"
        />
      )}
    </svg>
  );
};

/** Gain reduction as an amount (dB taken off): now while playing, the most while stopped. */
const ReductionMeter: React.FC<{ db: number | null; now: boolean }> = ({ db, now }) => {
  const amount = db === null ? 0 : Math.min(METER_RANGE_DB, -db);
  const text = db === null ? "–" : `${fmtDb(db)} dB`;
  return (
    <div className="ds-progress-row sfx-comp-meter">
      <div className="ds-progress-label">
        <span>{now ? "Reduction" : "Most reduction"}</span>
        <span className="ds-progress-pct ds-tnum sfx-comp-meter-value">{text}</span>
      </div>
      <div
        className="ds-progress-track"
        role="meter"
        aria-label="Gain reduction"
        aria-valuemin={0}
        aria-valuemax={METER_RANGE_DB}
        aria-valuenow={amount}
        aria-valuetext={db === null ? "not measured" : `${fmtDb(db)} dB ${now ? "now" : "at most"}`}
      >
        <div
          className="ds-progress-fill sfx-comp-meter-fill"
          style={{ width: `${((amount / METER_RANGE_DB) * 100).toFixed(1)}%` }}
        />
      </div>
    </div>
  );
};

/** The most reduction over METER_HOLD_MS up to `hop`. */
function heldGainDb(trace: CompressorTrace, hop: number): number {
  const span = METER_HOLD_MS; // a hop is about 1 ms (compressorTrace)
  let most = 0;
  for (let i = Math.max(0, hop - span + 1); i <= hop; i++) {
    most = Math.min(most, trace.gainDb[i]);
  }
  return most;
}

export const CompressorCard: React.FC<CardProps & { live: CompressorLive | null }> = (p) => {
  const s = compressorSettings({ ...p.module, params: withDefaults(p) });
  const trace = useCompressorTrace(p.live?.input ?? null, p.live?.sampleRate ?? 48000, s);
  const marked = useMarkedHop(trace, p.live);
  // Clamped: the playhead's hop can outrun a trace that just got shorter (a trim while playing).
  const hop = marked && trace ? Math.min(marked.hop, trace.gainDb.length - 1) : -1;
  const levelDb = marked && trace && hop >= 0 ? trace.levelDb[hop] : null;
  const gainDb = marked && trace && hop >= 0 ? (marked.now ? heldGainDb(trace, hop) : trace.minGainDb) : null;
  const auto = isShown(p, schemaOf(p.def, "makeup_db")) === false;
  return (
    <div className="sfx-card-layout sfx-card-row">
      <div className="sfx-card-col">
        <ParamKnob p={p} k="threshold_db" />
        <ParamKnob p={p} k="ratio" />
        <ParamKnob p={p} k="knee_db" />
      </div>
      <div className="sfx-card-col">
        <ParamKnob p={p} k="attack_ms" />
        <ParamKnob p={p} k="release_ms" />
        <ParamKnob p={p} k="mix_pct" />
      </div>
      <div className="sfx-card-col">
        <TransferGraph s={s} levelDb={levelDb} now={Boolean(marked?.now)} />
        <ReductionMeter db={gainDb} now={Boolean(marked?.now)} />
        {!p.live?.input && p.live?.hint && <p className="sfx-card-hint sfx-comp-hint">{p.live.hint}</p>}
        <LevelInfo info={p.info} />
      </div>
      <div className="sfx-card-col sfx-comp-side">
        <ParamSwitch p={p} k="auto_makeup" />
        {auto ? (
          <div className="sfx-card-note ds-tnum sfx-comp-makeup">Makeup +{s.makeupDb.toFixed(1)} dB</div>
        ) : (
          <ParamKnob p={p} k="makeup_db" />
        )}
        <ParamChoice p={p} k="detection" />
      </div>
    </div>
  );
};

/** The module's parameters with the schema's defaults filled in (an older chain may lack one). */
function withDefaults(p: CardProps): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const k of Object.keys(p.def.params.properties)) {
    out[k] = p.module.params[k] ?? schemaOf(p.def, k).default;
  }
  return out;
}
