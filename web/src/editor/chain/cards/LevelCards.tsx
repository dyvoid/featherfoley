/** Cards of the level modules: Gain, Normalize and the Clipper with its transfer curve. */

import React from "react";
import { LevelInfo, ParamKnob, ParamQuickValues, ParamSwitch, valueOf, type CardProps } from "./params";

export const GainCard: React.FC<CardProps> = (p) => (
  <div className="sfx-card-layout">
    <ParamKnob p={p} k="gain_db" />
    <LevelInfo info={p.info} />
  </div>
);

export const NormalizeCard: React.FC<CardProps> = (p) => {
  const scale = p.info?.scale;
  return (
    <div className="sfx-card-layout">
      <ParamKnob p={p} k="peak_dbfs" />
      <ParamQuickValues p={p} k="peak_dbfs" />
      <LevelInfo info={p.info} />
      {scale !== undefined && (
        <div className="sfx-card-note ds-tnum">
          Applied {scale > 1e-6 ? `${(20 * Math.log10(scale)) >= 0 ? "+" : ""}${(20 * Math.log10(scale)).toFixed(1)}` : "-∞"} dB
        </div>
      )}
    </div>
  );
};

/** The clip curve of dsp.clip_curve, on levels relative to the input's peak. */
function clipCurve(x: number, t: number, k: number): number {
  if (x <= k) {
    return x;
  }
  const span = t - k;
  return span > 1e-12 ? k + span * Math.tanh((x - k) / span) : t;
}

/**
 * Input (relative to the peak reaching the Clipper) against output, as the knobs set it:
 * straight up to the knee, bending into the threshold, never past it.
 */
const ClipCurve: React.FC<{ reductionDb: number; knee: number }> = ({ reductionDb, knee }) => {
  const W = 112;
  const t = Math.pow(10, -Math.min(12, Math.max(0, reductionDb)) / 20);
  const k = t * (1 - 0.6 * Math.max(0, Math.min(1, knee)));
  const pts: string[] = [];
  for (let i = 0; i <= 56; i++) {
    const x = i / 56;
    const y = reductionDb > 0.01 ? clipCurve(x, t, k) : x;
    pts.push(`${(x * W).toFixed(1)},${(W - y * W).toFixed(1)}`);
  }
  return (
    <svg
      className="sfx-clip-curve"
      viewBox={`0 0 ${W} ${W}`}
      role="img"
      aria-label={`Clip curve: threshold ${(-Math.min(12, reductionDb)).toFixed(1)} dB under the peak`}
    >
      <rect className="sfx-graph-frame" x="0.5" y="0.5" width={W - 1} height={W - 1} />
      <line className="sfx-graph-identity" x1="0" y1={W} x2={W} y2="0" />
      {reductionDb > 0.01 && (
        <>
          <line className="sfx-graph-threshold" x1="0" y1={W - t * W} x2={W} y2={W - t * W} />
          <line className="sfx-graph-knee" x1={k * W} y1={W} x2={k * W} y2={W - k * W} />
        </>
      )}
      <polyline className="sfx-graph-curve" points={pts.join(" ")} />
    </svg>
  );
};

export const ClipperCard: React.FC<CardProps> = (p) => {
  const threshold = p.info?.threshold;
  return (
    <div className="sfx-card-layout sfx-card-row">
      <div className="sfx-card-col">
        <ParamKnob p={p} k="reduction_db" />
        <ParamKnob p={p} k="knee" />
      </div>
      <div className="sfx-card-col">
        <ClipCurve
          reductionDb={Number(valueOf(p, "reduction_db", 0))}
          knee={Number(valueOf(p, "knee", 0.5))}
        />
        <div className="sfx-card-note ds-tnum">
          {threshold !== undefined
            ? `Threshold ${(20 * Math.log10(threshold)).toFixed(1)} dBFS`
            : "Nothing reaches the knee"}
        </div>
        <ParamSwitch p={p} k="oversample" />
        <LevelInfo info={p.info} />
      </div>
    </div>
  );
};
