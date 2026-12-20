/** Cards of the level modules: Gain and Normalize. */

import React from "react";
import { ParamChoice, ParamKnob, ParamQuickValues, valueOf, type CardProps } from "./params";

/** Below this the loudness is measured over the whole sound, without the 400 ms gating blocks
 * (backend/analysis.py, `integrated_lufs`), so the card says the result is approximate. */
const GATED_LOUDNESS_MIN_S = 0.4;

export const GainCard: React.FC<CardProps> = (p) => (
  <div className="sfx-card-layout">
    <ParamKnob p={p} k="gain_db" />
  </div>
);

export const NormalizeCard: React.FC<CardProps> = (p) => {
  const scale = p.info?.scale;
  const loudness = valueOf<string>(p, "mode", "peak") === "loudness";
  const k = loudness ? "target_lufs" : "peak_dbfs";
  return (
    <div className="sfx-card-layout">
      <div className="sfx-card-row">
        <ParamChoice p={p} k="mode" />
        <ParamKnob key={k} p={p} k={k} />
      </div>
      <ParamQuickValues p={p} k={k} />
      {scale !== undefined && (
        <div className="sfx-card-note ds-tnum">
          Applied {scale > 1e-6 ? `${(20 * Math.log10(scale)) >= 0 ? "+" : ""}${(20 * Math.log10(scale)).toFixed(1)}` : "-∞"} dB
        </div>
      )}
      {loudness && p.inputSeconds > 0 && p.inputSeconds < GATED_LOUDNESS_MIN_S && (
        <div className="sfx-card-note">Under 0.4 s: measured whole, approximate</div>
      )}
    </div>
  );
};
