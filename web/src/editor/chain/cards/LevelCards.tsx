/** Cards of the level modules: Gain and Normalize. */

import React from "react";
import { ParamKnob, ParamQuickValues, type CardProps } from "./params";

export const GainCard: React.FC<CardProps> = (p) => (
  <div className="sfx-card-layout">
    <ParamKnob p={p} k="gain_db" />
  </div>
);

export const NormalizeCard: React.FC<CardProps> = (p) => {
  const scale = p.info?.scale;
  return (
    <div className="sfx-card-layout">
      <ParamKnob p={p} k="peak_dbfs" />
      <ParamQuickValues p={p} k="peak_dbfs" />
      {scale !== undefined && (
        <div className="sfx-card-note ds-tnum">
          Applied {scale > 1e-6 ? `${(20 * Math.log10(scale)) >= 0 ? "+" : ""}${(20 * Math.log10(scale)).toFixed(1)}` : "-∞"} dB
        </div>
      )}
    </div>
  );
};
