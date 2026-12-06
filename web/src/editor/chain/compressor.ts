/**
 * The Compressor's live indicators (ADR 0029 decision 2): its transfer curve and its Auto
 * makeup, pure functions of its parameters that follow the knobs while they move.
 *
 * `staticGainDb` and `autoMakeupDb` mirror `static_gain_db` / `auto_makeup_db` in
 * backend/fx/ffmpeg_modules.py, pinned by a parity test (web/e2e/live-parity.spec.ts). Its gain
 * reduction over time is measured by the backend and arrives with the module view
 * (chain/dynamics.ts).
 */

import type { ChainModule } from "./model";

/** Mirrors AUTO_MAKEUP_SHARE in backend/fx/ffmpeg_modules.py. */
export const AUTO_MAKEUP_SHARE = 0.5;
export const COMP_MAX_MAKEUP_DB = 36;

export interface CompressorSettings {
  thresholdDb: number;
  ratio: number;
  kneeDb: number;
  /** The makeup applied: Auto makeup's when it is on, else the Makeup knob's. */
  makeupDb: number;
  /** 0..1, the compressed share of the output. */
  mix: number;
}

const num = (m: ChainModule, k: string, fallback: number): number => {
  const v = Number(m.params[k]);
  return Number.isFinite(v) ? v : fallback;
};

export function compressorSettings(m: ChainModule): CompressorSettings {
  const thresholdDb = num(m, "threshold_db", -18);
  const ratio = Math.max(1, num(m, "ratio", 4));
  const kneeDb = Math.max(0, num(m, "knee_db", 6));
  const auto = m.params.auto_makeup !== false;
  return {
    thresholdDb,
    ratio,
    kneeDb,
    makeupDb: auto ? autoMakeupDb(thresholdDb, ratio, kneeDb) : num(m, "makeup_db", 0),
    mix: Math.min(1, Math.max(0, num(m, "mix_pct", 100) / 100)),
  };
}

/** Steady-state gain (dB, <= 0) for a level: the standard soft knee centred on the threshold. */
export function staticGainDb(levelDb: number, thresholdDb: number, ratio: number, kneeDb: number): number {
  const over = levelDb - thresholdDb;
  const slope = 1 / ratio - 1;
  if (kneeDb > 0 && Math.abs(over) <= kneeDb / 2) {
    return (slope * (over + kneeDb / 2) ** 2) / (2 * kneeDb);
  }
  return over > 0 ? slope * over : 0;
}

/** A share of the reduction a 0 dBFS level would get. */
export function autoMakeupDb(thresholdDb: number, ratio: number, kneeDb: number): number {
  const reduction = -staticGainDb(0, thresholdDb, ratio, kneeDb);
  return Math.min(reduction * AUTO_MAKEUP_SHARE, COMP_MAX_MAKEUP_DB);
}

/** How the Mix turns the compressor's gain into what is taken off the sound (dB, <= 0). */
export function mixedGainDb(gainDb: number, mix: number): number {
  const g = mix * 10 ** (gainDb / 20) + (1 - mix);
  return g > 1e-9 ? 20 * Math.log10(g) : -180;
}

/** Output level (dB) for a steady input level (dB): the transfer curve. Makeup applies to the
 * compressed part of the Mix only, as in the backend (out = in * (gain * makeup * mix + 1 - mix)). */
export function transferDb(levelDb: number, s: CompressorSettings): number {
  const wet = staticGainDb(levelDb, s.thresholdDb, s.ratio, s.kneeDb) + s.makeupDb;
  return levelDb + mixedGainDb(wet, s.mix);
}
