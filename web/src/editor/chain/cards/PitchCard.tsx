/** The Pitch module's card: semitones and fine-tune, and the total shift as a ratio. */

import React from "react";
import { LevelInfo, ParamKnob, valueOf, type CardProps } from "./params";

export const PitchCard: React.FC<CardProps> = (p) => {
  const total = valueOf(p, "semitones", 0) + valueOf(p, "cents", 0) / 100;
  const ratio = Math.pow(2, total / 12);
  return (
    <div className="sfx-card-layout">
      <div className="sfx-card-row">
        <ParamKnob p={p} k="semitones" />
        <ParamKnob p={p} k="cents" />
      </div>
      <div
        className="sfx-card-note ds-tnum"
        title="The total shift, and the factor every frequency is multiplied by"
      >
        {Math.abs(total) < 0.005
          ? "No shift"
          : `${total > 0 ? "+" : ""}${total.toFixed(2)} st · ×${ratio.toFixed(3)}`}
      </div>
      <LevelInfo info={p.info} />
    </div>
  );
};
