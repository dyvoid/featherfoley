/**
 * The De-esser's card: its knobs, a spectrum of the sound reaching it with the band above the
 * split marked and the sound after the de-esser drawn over it, and a reduction meter. Everything
 * drawn follows the knobs at once (ADR 0017): the split is a pure function of the parameters, and
 * the reduction comes from running the de-esser's own arithmetic over the sound reaching it
 * (chain/deesser.ts).
 */

import React, { useMemo } from "react";
import { binsToCurveDb, frameSpectrumDb, SPECTRUM_FFT_SIZE } from "../../audio/spectrum";
import { deessFrequencyOption, deesserSettings, splitResponseDb, useDeesserTrace } from "../deesser";
import { markedReadout, ReductionMeter, useMarkedHop, type DynamicsLive } from "./DynamicsParts";
import { LevelInfo, ParamKnob, paramsWithDefaults, schemaOf, type CardProps } from "./params";

/** The graph's size (px, drawn 1:1), its frequency range and how many dB it shows (the top
 * follows the loudest part of the spectrum shown). */
const GW = 256;
const GH = 144;
const MIN_HZ = 100;
const MAX_HZ = 20000;
const SPAN_DB = 60;
/** Room under the plot for the frequency labels. */
const AXIS_H = 18;
const POINTS = 160;
const GRID: readonly [number, string][] = [
  [200, "200"],
  [1000, "1k"],
  [5000, "5k"],
  [10000, "10k"],
];

const PLOT_H = GH - AXIS_H;

const SplitGraph: React.FC<{
  splitHz: number;
  nyquist: number;
  /** The input's spectrum at the marked moment (dBFS per POINTS frequency), or null. */
  inputDb: Float32Array | null;
  /** The ratio the band above the split is divided by at that moment. */
  ratio: number;
  /** The most it can take off (dB). */
  maxReductionDb: number;
}> = ({ splitHz, nyquist, inputDb, ratio, maxReductionDb }) => {
  const top = Math.min(MAX_HZ, nyquist);
  const lo = Math.log10(MIN_HZ);
  const span = Math.log10(top) - lo;
  const toX = (hz: number) => ((Math.log10(hz) - lo) / span) * GW;
  let peak = -Infinity;
  for (const v of inputDb ?? []) {
    peak = Math.max(peak, v);
  }
  const ceil = Number.isFinite(peak) ? Math.ceil((peak + 3) / 6) * 6 : 0;
  const floor = ceil - SPAN_DB;
  const toY = (db: number) => ((ceil - Math.max(floor, Math.min(ceil, db))) / SPAN_DB) * PLOT_H;
  const freqs = useMemo(
    () => Float64Array.from({ length: POINTS }, (_, i) => 10 ** (lo + (i / (POINTS - 1)) * span)),
    [lo, span]
  );
  const xSplit = toX(Math.min(top, Math.max(MIN_HZ, splitHz)));
  const pt = (i: number, db: number) => `${toX(freqs[i]).toFixed(1)},${toY(db).toFixed(1)}`;
  /** A curve as path segments, left out where the input is under the graph's floor and where
   * `change` (dB) is too small to see, so it marks only where the sound is turned down. */
  const path = (db: (i: number) => number, change: readonly number[]) => {
    let d = "";
    let open = false;
    for (let i = 0; i < POINTS; i++) {
      if (!inputDb || inputDb[i] <= floor || change[i] > -0.1) {
        open = false;
        continue;
      }
      d += `${open ? "L" : "M"}${pt(i, db(i))}`;
      open = true;
    }
    return d;
  };
  const maxRatio = 10 ** (maxReductionDb / 20);
  const outDb = Array.from(freqs, (f) => splitResponseDb(f, splitHz, ratio));
  const maxDb = Array.from(freqs, (f) => splitResponseDb(f, splitHz, maxRatio));
  const label = `De-esser: turns down the sound above ${splitHz >= 1000 ? `${(splitHz / 1000).toFixed(2)}k` : splitHz.toFixed(0)} Hz, by up to ${maxReductionDb.toFixed(1)} dB`;
  return (
    <svg className="sfx-deess-graph" viewBox={`0 0 ${GW} ${GH}`} role="img" aria-label={label}>
      <rect className="sfx-graph-frame" x="0.5" y="0.5" width={GW - 1} height={PLOT_H - 1} />
      <rect className="sfx-deess-band" x={xSplit} y="1" width={Math.max(0, GW - 1 - xSplit)} height={PLOT_H - 2} />
      {GRID.filter(([hz]) => hz < top).map(([hz, text]) => (
        <g key={hz}>
          <line className="sfx-deess-grid" x1={toX(hz)} y1="1" x2={toX(hz)} y2={PLOT_H - 1} />
          <text className="sfx-deess-axis" x={toX(hz)} y={GH - 4} textAnchor="middle">
            {text}
          </text>
        </g>
      ))}
      {inputDb && (
        <>
          <polygon
            className="sfx-deess-input"
            points={`0,${PLOT_H} ${Array.from(freqs, (_, i) => pt(i, inputDb[i])).join(" ")} ${GW},${PLOT_H}`}
          />
          {/* What it takes off at the moment shown, between the sound going in and coming out. */}
          <polygon
            className="sfx-deess-removed"
            points={[
              ...Array.from(freqs, (_, i) => pt(i, inputDb[i])),
              ...Array.from(freqs, (_, i) => pt(i, inputDb[i] + outDb[i])).reverse(),
            ].join(" ")}
          />
          {/* The most it could take off, then what comes out at the moment shown. */}
          <path className="sfx-deess-max" d={path((i) => inputDb[i] + maxDb[i], maxDb)} />
          <path className="sfx-graph-curve sfx-deess-out" d={path((i) => inputDb[i] + outDb[i], outDb)} />
        </>
      )}
      <line className="sfx-graph-threshold" x1={xSplit} y1="1" x2={xSplit} y2={PLOT_H - 1} />
    </svg>
  );
};

export const DeEsserCard: React.FC<CardProps & { live: DynamicsLive | null }> = (p) => {
  const s = deesserSettings({ ...p.module, params: paramsWithDefaults(p) });
  const sampleRate = p.live?.sampleRate ?? 48000;
  const trace = useDeesserTrace(p.live?.input ?? null, sampleRate, s);
  const marked = useMarkedHop(trace, p.live);
  const { gainDb, now } = markedReadout(trace, marked);
  const splitHz = deessFrequencyOption(s.frequencyHz, sampleRate).hz;
  const input = p.live?.input ?? null;
  // The spectrum around the moment shown (the most reduction while stopped, the playhead's while
  // playing) and the reduction there.
  const hop = !trace || !marked ? -1 : marked.now ? Math.min(marked.hop, trace.gainDb.length - 1) : trace.minAt;
  const center = trace && hop >= 0 ? (hop + 0.5) * trace.hop : null;
  const inputDb = useMemo(() => {
    if (!input || center === null) {
      return null;
    }
    const bins = frameSpectrumDb(input, center, SPECTRUM_FFT_SIZE);
    const lo = Math.log10(100);
    const span = Math.log10(Math.min(20000, sampleRate / 2)) - lo;
    const freqs = Float64Array.from({ length: POINTS }, (_, i) => 10 ** (lo + (i / (POINTS - 1)) * span));
    return binsToCurveDb(bins, sampleRate, freqs, SPECTRUM_FFT_SIZE);
  }, [input, center, sampleRate]);
  const ratioAt = trace && hop >= 0 ? 10 ** (-trace.gainDb[hop] / 20) : 1;
  const meterRangeDb = Number(schemaOf(p.def, "max_reduction_db").maximum ?? 48);
  return (
    <div className="sfx-card-layout sfx-card-row">
      <div className="sfx-card-col">
        <ParamKnob p={p} k="frequency_hz" />
        <ParamKnob p={p} k="intensity_pct" />
        <ParamKnob p={p} k="max_reduction_db" />
      </div>
      <div className="sfx-card-col">
        <SplitGraph
          splitHz={splitHz}
          nyquist={sampleRate / 2}
          inputDb={inputDb}
          ratio={ratioAt}
          maxReductionDb={s.maxReductionDb}
        />
        <div className="sfx-deess-meter">
          <ReductionMeter db={gainDb} now={now} rangeDb={meterRangeDb} />
        </div>
        {!p.live?.input && p.live?.hint && <p className="sfx-card-hint sfx-dyn-hint">{p.live.hint}</p>}
        <LevelInfo info={p.info} />
      </div>
    </div>
  );
};
