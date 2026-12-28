/**
 * The strip on the right edge of a card whose module has a Mix (ADR 0031): the Mix knob at the
 * top, the output gain after it (ADR 0045) and the level change the module makes at the bottom.
 * The same component in the same place on every such card, so none of them lives among a card's
 * own controls.
 */

import React from "react";
import { Tip } from "../../../components/Tip";
import type { FxModuleInfo } from "../../audio/fxClient";
import { dbfs, ParamKnob, type CardProps } from "./params";

export const MIX_KEY = "mix_pct";
export const OUTPUT_GAIN_KEY = "output_gain_db";
/** The parameters the strip holds, which a card therefore leaves out of its own controls. */
export const STRIP_KEYS: readonly string[] = [MIX_KEY, OUTPUT_GAIN_KEY];

/** Whether a module's card gets the strip. */
export function hasStrip(def: CardProps["def"]): boolean {
  return def.mix;
}

/** A signed level change, one decimal: "+1.2", "−3.4", "±0.0". */
export function signedDb(db: number): string {
  const r = Math.abs(db) < 0.05 ? 0 : db;
  const sign = r > 0 ? "+" : r < 0 ? "−" : "±";
  return `${sign}${Math.abs(r).toFixed(1)}`;
}

const ABOUT = "How much louder or quieter the sound comes out of this module";

function levelTip(enabled: boolean, info: FxModuleInfo | undefined): string {
  if (!enabled) {
    return `${ABOUT}. The module is off, so it changes nothing.`;
  }
  if (info === undefined) {
    return `${ABOUT}. Shown once the sound has been rendered through it.`;
  }
  const peaks = `Peak in ${dbfs(info.in_peak)} dBFS, out ${dbfs(info.out_peak)} dBFS.`;
  if (info.level_change_db === undefined) {
    return `${ABOUT}. The sound reaching it is silent. ${peaks}`;
  }
  return `${ABOUT} (RMS, silent parts left out). ${peaks}`;
}

const LevelChange: React.FC<{ enabled: boolean; info: FxModuleInfo | undefined }> = ({ enabled, info }) => {
  const change = enabled ? info?.level_change_db : undefined;
  const text = change === undefined ? "–" : signedDb(change);
  const tip = levelTip(enabled, info);
  return (
    <div className="sfx-mix-strip-level">
      <span className="sfx-mix-strip-key">Level</span>
      <Tip text={tip} label={`Level change ${text} dB`} className="sfx-mix-strip-value ds-tnum">
        <span className="sfx-mix-strip-num">{text}</span>
        <span className="sfx-mix-strip-unit"> dB</span>
      </Tip>
    </div>
  );
};

export const MixStrip: React.FC<CardProps> = (p) => (
  <div className="sfx-mix-strip">
    <ParamKnob p={p} k={MIX_KEY} />
    <ParamKnob p={p} k={OUTPUT_GAIN_KEY} />
    <LevelChange enabled={p.module.enabled} info={p.info} />
  </div>
);
