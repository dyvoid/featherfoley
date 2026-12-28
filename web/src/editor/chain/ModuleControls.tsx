import React from "react";
import {
  isShown,
  ParamChoice,
  ParamKnob,
  ParamQuickValues,
  ParamSwitch,
  schemaOf,
  type CardProps,
} from "./cards/params";
import { STRIP_KEYS } from "./cards/MixStrip";

/**
 * Generated controls for a module without a hand-built card (see cards/index.ts), from its
 * parameter schema: numbers are knobs (with quick values when offered), booleans switches, choices
 * segmented groups, each with the schema's tooltip. Knobs fill columns of three; switches and
 * choices stack in columns of their own. A control whose `shown_when` does not hold is left
 * out, since it would do nothing (a knob keeps its empty slot, so the card's width holds). Nested objects need a hand-built card.
 */
export const ModuleControls: React.FC<CardProps> = (p) => {
  // The Mix knob lives in the card's edge strip (MixStrip), not among the module's controls.
  const keys = Object.keys(p.def.params.properties).filter((k) => !(p.def.mix && STRIP_KEYS.includes(k)));
  if (keys.length === 0) {
    return <p className="sfx-module-card-empty">{p.def.description}</p>;
  }
  const knobs: React.ReactNode[] = [];
  const switches: React.ReactNode[] = [];
  const choices: React.ReactNode[] = [];
  for (const k of keys) {
    const s = schemaOf(p.def, k);
    const shown = isShown(p, s);
    if (!shown && (s.type === "number" || s.type === "integer") && !s.enum) {
      // Keep a hidden knob's slots (and its quick values'), so the card keeps its width when the
      // knob comes and goes.
      for (const slot of s.quick_values?.length ? [k, `${k}-quick`] : [k]) {
        knobs.push(
          <div key={slot} className="sfx-module-cell" aria-hidden="true" style={{ visibility: "hidden" }} />
        );
      }
      continue;
    }
    if (!shown) {
      continue;
    }
    if ((s.type === "number" || s.type === "integer") && !s.enum) {
      knobs.push(
        <div key={k} className="sfx-module-cell">
          <ParamKnob p={p} k={k} />
        </div>
      );
      if (s.quick_values?.length) {
        knobs.push(
          <div key={`${k}-quick`} className="sfx-module-cell">
            <ParamQuickValues p={p} k={k} />
          </div>
        );
      }
    } else if (s.type === "boolean") {
      switches.push(<ParamSwitch key={k} p={p} k={k} />);
    } else if (s.enum) {
      choices.push(<ParamChoice key={k} p={p} k={k} />);
    }
  }
  return (
    <div className="sfx-module-controls">
      {knobs.length > 0 && <div className="sfx-module-knob-grid">{knobs}</div>}
      {switches.length > 0 && <div className="sfx-module-switches">{switches}</div>}
      {choices}
    </div>
  );
};
