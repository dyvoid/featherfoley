/**
 * What the dynamics modules' indicators share (ADR 0016 item 7, ADR 0029): the gain-reduction
 * trace the backend measures from the module's input and output (POST /api/fx/trace,
 * backend/fx/traces.py), which arrives with the module view after a render, and the Hermite the
 * live static curves ease their knees with.
 *
 * Each module brings its settings and its static curve (chain/compressor.ts, chain/gate.ts).
 */

export interface DynamicsTrace {
  /** Samples per value (about 1 ms). */
  hop: number;
  /** The input's level (dB) per hop. */
  levelDb: Float32Array;
  /** What the module takes off (dB, <= 0) per hop, the most in the hop. */
  gainDb: Float32Array;
  /** The most taken off anywhere (dB, <= 0), and where (hop index). */
  minGainDb: number;
  minAt: number;
  /** A module that works in bands: each band's gain (dB, either way) per hop (ADR 0042). */
  bandsDb?: Float32Array[];
}

/** The cubic Hermite the filters ease their knees with (x0..x1, values p0..p1, slopes m0..m1). */
export function hermite(x: number, x0: number, x1: number, p0: number, p1: number, m0: number, m1: number): number {
  const width = x1 - x0;
  const t = (x - x0) / width;
  const a = m0 * width;
  const b = m1 * width;
  return (2 * p0 + a - 2 * p1 + b) * t ** 3 + (-3 * p0 - 2 * a + 3 * p1 - b) * t ** 2 + a * t + p0;
}
