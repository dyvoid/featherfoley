/**
 * The Clipper's card: its knobs, its curve with the sound's level on it, and a reduction meter,
 * like the dynamics cards (DynamicsParts). The curve follows the knobs at once (liveParams.ts);
 * the level and the reduction of the peaks are measured by the backend from the module's render
 * and arrive with it (ADR 0029).
 *
 * The curve is drawn relative to the peak reaching the Clipper (its threshold is set from that
 * peak, ADR 0010), so the level on it is the hop's peak over the loudest one.
 */

import React, { useMemo } from "react";
import { clipCurve, clipKneeStart } from "../../liveParams";
import { markedReadout, ReductionReadout, useMarkedHop, type DynamicsLive } from "./DynamicsParts";
import { ParamKnob, ParamSwitch, paramsWithDefaults, schemaOf, type CardProps } from "./params";

/** The meter's range (dB of reduction): the most the Peak reduction knob asks for. */
const METER_RANGE_DB = 12;
const W = 128;

/**
 * Input (relative to the peak reaching the Clipper) against output, as the knobs set it:
 * straight up to the knee, bending into the threshold, never past it. `level` is where the
 * marked moment sits on it (relative too), or null.
 */
const ClipCurve: React.FC<{
  reductionDb: number;
  knee: number;
  maxReductionDb: number;
  level: number | null;
  now: boolean;
}> = ({ reductionDb, knee, maxReductionDb, level, now }) => {
  const clips = reductionDb > 0.01;
  const t = 10 ** (-Math.min(maxReductionDb, Math.max(0, reductionDb)) / 20);
  const k = clipKneeStart(t, knee);
  const out = (x: number) => (clips ? clipCurve(x, t, k) : x);
  const pts: string[] = [];
  for (let i = 0; i <= 64; i++) {
    const x = i / 64;
    pts.push(`${(x * W).toFixed(1)},${(W - out(x) * W).toFixed(1)}`);
  }
  return (
    <svg
      className="sfx-dyn-curve"
      viewBox={`0 0 ${W} ${W}`}
      role="img"
      aria-label={`Clip curve: threshold ${(-Math.min(maxReductionDb, Math.max(0, reductionDb))).toFixed(1)} dB under the peak`}
    >
      <rect className="sfx-graph-frame" x="0.5" y="0.5" width={W - 1} height={W - 1} />
      <line className="sfx-graph-identity" x1="0" y1={W} x2={W} y2="0" />
      {clips && <line className="sfx-graph-knee" x1={k * W} y1={W} x2={k * W} y2={W - k * W} />}
      <polyline className="sfx-graph-curve" points={pts.join(" ")} />
      {level !== null && level > 0 && (
        <circle
          className={`sfx-graph-level-dot ${now ? "now" : ""}`}
          cx={level * W}
          cy={W - out(level) * W}
          r="4"
        />
      )}
    </svg>
  );
};

export const ClipperCard: React.FC<CardProps & { live: DynamicsLive | null }> = (p) => {
  const params = paramsWithDefaults(p);
  const trace = p.live?.trace ?? null;
  const { levelDb, gainDb, now } = markedReadout(trace, useMarkedHop(trace, p.live));
  // The trace's loudest hop is the peak the threshold is set from.
  // A plain loop: spreading a trace (one value per ~1 ms) overflows the call stack on long sounds.
  const peakDb = useMemo(() => {
    if (!trace || trace.levelDb.length === 0) {
      return null;
    }
    let peak = -Infinity;
    for (let i = 0; i < trace.levelDb.length; i++) {
      if (trace.levelDb[i] > peak) {
        peak = trace.levelDb[i];
      }
    }
    return peak;
  }, [trace]);
  const level = levelDb !== null && peakDb !== null ? 10 ** (Math.min(0, levelDb - peakDb) / 20) : null;
  const threshold = p.info?.threshold;
  return (
    <div className="sfx-card-layout sfx-card-row">
      <div className="sfx-card-col">
        <ParamKnob p={p} k="reduction_db" />
        <ParamKnob p={p} k="knee" />
      </div>
      <div className="sfx-card-col">
        <ClipCurve
          reductionDb={Number(params.reduction_db ?? 0)}
          knee={Number(params.knee ?? 0.5)}
          maxReductionDb={Number(schemaOf(p.def, "reduction_db")?.maximum ?? METER_RANGE_DB)}
          level={level}
          now={now}
        />
        <ReductionReadout db={gainDb} now={now} rangeDb={METER_RANGE_DB} live={p.live} />
        <div className="sfx-card-note ds-tnum">
          {threshold !== undefined
            ? `Threshold ${(20 * Math.log10(threshold)).toFixed(1)} dBFS`
            : "Nothing reaches the knee"}
        </div>
        <ParamSwitch p={p} k="oversample" />
      </div>
    </div>
  );
};
