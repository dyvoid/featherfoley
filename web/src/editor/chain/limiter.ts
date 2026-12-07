/**
 * The Limiter's live indicator (ADR 0029 decision 2): its transfer curve, a pure function of its
 * parameters that follows the knobs while they move.
 *
 * `limiterStaticGainDb` mirrors `limiter_static_gain_db` in backend/fx/ffmpeg_modules.py, pinned
 * by a parity test (web/e2e/live-parity.spec.ts). Its gain reduction over time is measured by the
 * backend and arrives with the module view (chain/dynamics.ts).
 */

import type { ChainModule } from "./model";

export interface LimiterSettings {
  /** Gain before the limiting (dB, >= 0). */
  driveDb: number;
  /** The highest peak that comes out (dB, <= 0). */
  ceilingDb: number;
}

const num = (m: ChainModule, k: string, fallback: number): number => {
  const v = Number(m.params[k]);
  return Number.isFinite(v) ? v : fallback;
};

export function limiterSettings(m: ChainModule): LimiterSettings {
  return {
    driveDb: Math.max(0, num(m, "drive_db", 0)),
    ceilingDb: Math.min(0, num(m, "ceiling_db", -1)),
  };
}

/** Steady-state gain (dB, <= 0) for a level after the drive: none up to the ceiling, then
 * whatever brings it down to the ceiling. */
export function limiterStaticGainDb(levelDb: number, driveDb: number, ceilingDb: number): number {
  return Math.min(0, ceilingDb - (levelDb + driveDb));
}

/** Output level (dB) for a steady input level (dB): the transfer curve, drive included. The
 * module's own curve: the Mix after it is a blend, not part of the limiter (ADR 0031). */
export function limiterTransferDb(levelDb: number, s: LimiterSettings): number {
  return levelDb + s.driveDb + limiterStaticGainDb(levelDb, s.driveDb, s.ceilingDb);
}
