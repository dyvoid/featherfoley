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
