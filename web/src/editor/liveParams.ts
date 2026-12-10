/**
 * Live parameter feedback: what a control shows is instant, what it costs to process is deferred.
 *
 * - Indicators of a parameter (threshold lines, transfer curves, estimates) are drawn from the
 *   parameter itself, with the pure functions below, so they follow a drag, a key nudge or a typed
 *   value on the same frame.
 * - Processing (the backend render) follows `useSettled`: a change of values waits until they have
 *   stopped changing for PARAM_SETTLE_MS, a change of structure goes through at once.
 * - Once the render of the settled values is back, a module's own reported values replace the
 *   estimates, so the backend stays the source of truth.
 */

import { useEffect, useState } from "react";

/** How long parameters must hold still before they are processed (ms). Lower: the sound follows
 * a drag more closely but renders more often; higher: fewer renders, a longer wait on release. */
export const PARAM_SETTLE_MS = 150;

/**
 * `value`, held back while it keeps changing. A change of `flushKey` (the structure around the
 * values: which modules exist, in which order, enabled or not, which source) passes through at
 * once. `pending` is true while a newer value waits.
 */
export function useSettled<T>(
  value: T,
  flushKey: string,
  delayMs: number = PARAM_SETTLE_MS
): { settled: T; pending: boolean } {
  const [held, setHeld] = useState({ settled: value, flushKey });
  // A structural change is applied during render (the documented derived-state pattern), so no
  // render sees the new structure with the old values.
  let current = held.settled;
  if (held.flushKey !== flushKey) {
    current = value;
    setHeld({ settled: value, flushKey });
  }
  useEffect(() => {
    if (Object.is(current, value)) {
      return;
    }
    const t = window.setTimeout(() => setHeld((h) => ({ ...h, settled: value })), delayMs);
    return () => window.clearTimeout(t);
  }, [value, current, delayMs]);
  return { settled: current, pending: !Object.is(current, value) };
}

/** The largest absolute sample over all channels. */
export function peakOf(channels: readonly Float32Array[]): number {
  let peak = 0;
  for (const ch of channels) {
    for (let i = 0; i < ch.length; i++) {
      const a = Math.abs(ch[i]);
      if (a > peak) {
        peak = a;
      }
    }
  }
  return peak;
}

/**
 * Where the Clipper clips (linear): `reductionDb` under the peak of what reaches it, the same rule
 * as `clip_threshold` in backend/fx/dsp.py. `maxReductionDb` is the parameter's schema maximum.
 * Null when it clips nothing.
 */
export function clipThreshold(
  inputPeak: number,
  reductionDb: number,
  maxReductionDb: number
): number | null {
  if (reductionDb <= 0.01 || inputPeak <= 1e-6) {
    return null;
  }
  return inputPeak * 10 ** (-Math.min(maxReductionDb, reductionDb) / 20);
}

/** Where the Clipper's knee starts (linear, under the threshold `t`): `dsp.knee_start`. Knee 0 is
 * the threshold itself, 1 is 0.4 of it (about 8 dB under). */
export function clipKneeStart(t: number, knee: number): number {
  return t * (1 - 0.6 * Math.max(0, Math.min(1, knee)));
}

/** The Clipper's curve at an input level `x` >= 0 (linear): straight up to the knee `k`, then
 * bending into the threshold `t`, never past it; `dsp.clip_curve`. */
export function clipCurve(x: number, t: number, k: number): number {
  if (x <= k) {
    return x;
  }
  const span = t - k;
  return span > 1e-12 ? k + span * Math.tanh((x - k) / span) : t;
}
