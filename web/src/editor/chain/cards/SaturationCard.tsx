/** The Saturation's card: how hard and where it saturates and the level after it, then the
 * character beside Tape's own colour (kept in view but disabled for the other characters). */

import React from "react";
import { ParamChoice, ParamKnob, valueOf, type CardProps } from "./params";

export const SaturationCard: React.FC<CardProps> = (p) => {
  const tape = valueOf<string>(p, "character", "soft") === "tape";
  return (
    <div className="sfx-card-layout">
      <div className="sfx-card-row">
        <ParamKnob p={p} k="drive_db" />
        <ParamKnob p={p} k="tone_pct" />
        <ParamKnob p={p} k="output_db" />
      </div>
      <div className="sfx-card-row">
        <ParamChoice p={p} k="character" />
        <ParamKnob p={p} k="low_lift_db" disabled={!tape} />
        <ParamKnob p={p} k="high_cut_hz" disabled={!tape} />
      </div>
    </div>
  );
};
