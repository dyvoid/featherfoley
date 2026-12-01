/**
 * The edit page's settings as a backend chain (ADR 0011). The edit page still has its fixed
 * modules (Trim & Gain, Tone & EQ), so they map to the order the client chain used (ADR 0010):
 * DC remove, reverse, EQ, soft clip, gain or normalize, fades, over the trimmed region.
 * Modules that would do nothing are left out, so untouched settings render nothing.
 */

import type { FxChainSpec, FxModuleInfo, FxModuleSpec } from "./audio/fxClient";
import { EqCutBand, EqSpec, EqToneBand, isEqActive } from "./audio/eq";
import { ShaperSpec } from "./audio/shaper";

/** Module ids in the mapped chain; display code reads their info by these. */
export const EDIT_MODULE_IDS = {
  clip: "clip",
  gain: "gain",
  normalize: "normalize",
} as const;

function cut(b: EqCutBand): Record<string, unknown> {
  return { on: b.on, freq_hz: b.freqHz, slope: b.slope };
}

function tone(b: EqToneBand, typed: boolean): Record<string, unknown> {
  const out: Record<string, unknown> = { on: b.on, freq_hz: b.freqHz, gain_db: b.gainDb, q: b.q };
  if (typed) {
    out.type = b.type;
  }
  return out;
}

/** Trimmed region [start, end) in source frames, as the crop markers show it. */
export function cropRegion(shaper: ShaperSpec, sampleRate: number, frames: number): [number, number] {
  if (frames <= 4) {
    return [0, frames];
  }
  const start = Math.min(
    Math.max(0, Math.round((shaper.trimStartMs / 1000) * sampleRate)),
    frames - 4
  );
  const end = Math.max(
    start + 4,
    frames - Math.max(0, Math.round((shaper.trimEndMs / 1000) * sampleRate))
  );
  return [start, end];
}

export function editChain(
  shaper: ShaperSpec,
  eq: EqSpec,
  sampleRate: number,
  frames: number
): FxChainSpec {
  const m: FxModuleSpec[] = [];
  const add = (id: string, type: string, params: Record<string, unknown> = {}) =>
    m.push({ id, type, version: 1, params });
  if (shaper.dcOffsetRemove) {
    add("dc", "dc_remove");
  }
  if (shaper.reverse) {
    add("reverse", "reverse");
  }
  if (eq.on && isEqActive(eq)) {
    add("eq", "eq", {
      hp: cut(eq.hp),
      low: tone(eq.low, true),
      mid: tone(eq.mid, false),
      high: tone(eq.high, true),
      lp: cut(eq.lp),
    });
  }
  if (shaper.clipReductionDb > 0.01) {
    add(EDIT_MODULE_IDS.clip, "soft_clip", {
      reduction_db: shaper.clipReductionDb,
      knee: shaper.clipKnee,
      oversample: shaper.clipOversample,
    });
  }
  if (shaper.normalizePeakDbfs !== null) {
    add(EDIT_MODULE_IDS.normalize, "normalize", { peak_dbfs: shaper.normalizePeakDbfs });
  } else if (Math.abs(shaper.gainDb) > 0.01) {
    add(EDIT_MODULE_IDS.gain, "gain", { gain_db: shaper.gainDb });
  }
  if (shaper.fadeInMs > 0 || shaper.fadeOutMs > 0) {
    add("fades", "fades", {
      fade_in_ms: shaper.fadeInMs,
      fade_out_ms: shaper.fadeOutMs,
      curve: shaper.fadeCurve,
    });
  }
  const region = cropRegion(shaper, sampleRate, frames);
  return {
    version: 1,
    region: region[0] === 0 && region[1] === frames ? null : region,
    modules: m,
  };
}

/** Soft clip threshold at output level: the clip stage's threshold times the gain after it. */
export function clipLevelOf(info: Record<string, FxModuleInfo>): number | null {
  const t = info[EDIT_MODULE_IDS.clip]?.threshold;
  if (t === undefined) {
    return null;
  }
  const after = info[EDIT_MODULE_IDS.normalize]?.scale ?? info[EDIT_MODULE_IDS.gain]?.scale ?? 1;
  return t * after;
}
