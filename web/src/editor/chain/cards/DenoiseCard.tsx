/** The De-noise card: how far the noise goes down and the floor it is measured from; Floor
 * stays in view but disabled while Auto floor sets it, with the measured value beneath. */

import React from "react";
import { ParamKnob, ParamSwitch, valueOf, type CardProps } from "./params";

export const DenoiseCard: React.FC<CardProps> = (p) => {
  const auto = valueOf<boolean>(p, "auto_floor", true);
  const measured = p.info?.floor_db;
  return (
    <div className="sfx-card-layout">
      <div className="sfx-card-row">
        <ParamKnob p={p} k="reduction_db" />
        <ParamKnob p={p} k="floor_db" disabled={auto} />
      </div>
      <ParamSwitch p={p} k="auto_floor" />
      {auto && measured !== undefined && (
        <div className="sfx-card-note ds-tnum">Floor set to {measured.toFixed(1)} dB</div>
      )}
    </div>
  );
};
