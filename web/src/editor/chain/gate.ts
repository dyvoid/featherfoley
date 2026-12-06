/**
 * The Gate's live indicator (ADR 0029 decision 2): its transfer curve, a pure function of its
 * parameters that follows the knobs while they move.
 *
 * `gateStaticGainDb` mirrors `gate_static_gain_db` in backend/fx/ffmpeg_modules.py, pinned by a
 * parity test (web/e2e/live-parity.spec.ts). Its gain reduction over time is measured by the
 * backend and arrives with the module view (chain/dynamics.ts).
 */

import { hermite } from "./dynamics";
import type { ChainModule } from "./model";

export interface GateSettings {
  thresholdDb: number;
  ratio: number;
  /** The most it turns down (dB, >= 0). */
  rangeDb: number;
  kneeDb: number;
}

const num = (m: ChainModule, k: string, fallback: number): number => {
  const v = Number(m.params[k]);
  return Number.isFinite(v) ? v : fallback;
};

export function gateSettings(m: ChainModule): GateSettings {
  return {
    thresholdDb: num(m, "threshold_db", -40),
    ratio: Math.max(1, num(m, "ratio", 10)),
    rangeDb: Math.max(0, num(m, "range_db", 40)),
    kneeDb: Math.max(0, num(m, "knee_db", 6)),
  };
}

/** Steady-state gain (dB, <= 0) for a level: expansion under the threshold, the knee eased by a
 * cubic Hermite, never below -range. */
export function gateStaticGainDb(levelDb: number, s: GateSettings): number {
  const lo = s.thresholdDb - s.kneeDb / 2;
  const hi = s.thresholdDb + s.kneeDb / 2;
  if (levelDb >= hi) {
    return 0;
  }
  let gain: number;
  if (s.kneeDb > 0 && levelDb > lo) {
    gain = hermite(levelDb, lo, hi, (lo - s.thresholdDb) * s.ratio + s.thresholdDb, hi, s.ratio, 1) - levelDb;
  } else {
    gain = (s.ratio - 1) * (levelDb - s.thresholdDb);
  }
  return Math.max(-s.rangeDb, Math.min(0, gain));
}

/** Output level (dB) for a steady input level (dB): the transfer curve. */
export function gateTransferDb(levelDb: number, s: GateSettings): number {
  return levelDb + gateStaticGainDb(levelDb, s);
}
