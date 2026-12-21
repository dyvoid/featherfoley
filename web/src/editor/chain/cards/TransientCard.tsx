/** The Transient shaper's card: the attack's amount and time on one row, the sustain's on the next. */

import React from "react";
import { ParamKnob, type CardProps } from "./params";

export const TransientCard: React.FC<CardProps> = (p) => (
  <div className="sfx-card-layout">
    <div className="sfx-card-row">
      <ParamKnob p={p} k="attack_db" />
      <ParamKnob p={p} k="attack_ms" />
    </div>
    <div className="sfx-card-row">
      <ParamKnob p={p} k="sustain_db" />
      <ParamKnob p={p} k="sustain_ms" />
    </div>
  </div>
);
