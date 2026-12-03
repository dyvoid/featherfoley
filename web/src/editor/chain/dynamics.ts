/**
 * What the dynamics modules' live indicators share (ADR 0016 item 7, ADR 0017): a gain trace of
 * the sound reaching the module, computed in the browser by a port of the module's own detector
 * and gain computer, cached so the card and the waveform share one computation, and held back on
 * long sounds until the settings and the input settle.
 *
 * Each module brings its settings and its trace function (chain/compressor.ts, chain/gate.ts).
 */

import { useMemo } from "react";
import { useSettled } from "../liveParams";

export interface DynamicsTrace {
  /** Samples per value. */
  hop: number;
  /** The detector's level (dB) per hop: the highest in the hop. */
  levelDb: Float32Array;
  /** What the module takes off (dB, <= 0) per hop, the most in the hop. */
  gainDb: Float32Array;
  /** The most taken off anywhere (dB, <= 0), and where (hop index). */
  minGainDb: number;
  minAt: number;
}

/** A module's trace of `channels` at `sampleRate` with settings `s` (plain JSON data). */
export type TraceFn<S> = (channels: readonly Float32Array[], sampleRate: number, s: S) => DynamicsTrace;

/** One trace value per this many samples: about 1 ms. */
export const traceHop = (sampleRate: number): number => Math.max(1, Math.round(sampleRate / 1000));

/** The cubic Hermite the filters ease their knees with (x0..x1, values p0..p1, slopes m0..m1). */
export function hermite(x: number, x0: number, x1: number, p0: number, p1: number, m0: number, m1: number): number {
  const width = x1 - x0;
  const t = (x - x0) / width;
  const a = m0 * width;
  const b = m1 * width;
  return (2 * p0 + a - 2 * p1 + b) * t ** 3 + (-3 * p0 - 2 * a + 3 * p1 - b) * t ** 2 + a * t + p0;
}

/** Inputs longer than this (frames) trace once the settings and the input settle, not every
 * step of a drag: a trace costs about 2 ms per second of stereo, too much per frame on long
 * sounds. */
export const LIVE_TRACE_MAX_FRAMES = 5 * 48000;

let nextInputId = 1;
const inputIds = new WeakMap<object, number>();
const inputId = (x: object): number => {
  let id = inputIds.get(x);
  if (id === undefined) {
    id = nextInputId++;
    inputIds.set(x, id);
  }
  return id;
};

/** The last few traces, so a card and the waveform share one computation (no WeakMap: the
 * Studio empties superseded channel lists rather than dropping them, which would keep their
 * traces alive). */
const traceCache: { input: number; key: string; trace: DynamicsTrace }[] = [];
const TRACE_CACHE_SIZE = 4;

/** Identifies a trace function in the cache key; one per module type. */
let nextFnId = 1;
const fnIds = new WeakMap<object, number>();
const fnId = (f: object): number => {
  let id = fnIds.get(f);
  if (id === undefined) {
    id = nextFnId++;
    fnIds.set(f, id);
  }
  return id;
};

export function cachedTrace<S>(
  fn: TraceFn<S>,
  channels: readonly Float32Array[],
  sampleRate: number,
  s: S
): DynamicsTrace {
  const key = `${fnId(fn)}|${sampleRate}|${JSON.stringify(s)}`;
  // By the input's id, so the cache holds no audio (an old source can be collected).
  const input = inputId(channels);
  const hit = traceCache.find((e) => e.input === input && e.key === key);
  if (hit) {
    return hit.trace;
  }
  const trace = fn(channels, sampleRate, s);
  traceCache.unshift({ input, key, trace });
  traceCache.length = Math.min(traceCache.length, TRACE_CACHE_SIZE);
  return trace;
}

/** The trace of `input` (null without one): follows the settings and the input at once on short
 * sounds, and once both settle on long ones (LIVE_TRACE_MAX_FRAMES). */
export function useDynamicsTrace<S>(
  fn: TraceFn<S>,
  input: readonly Float32Array[] | null,
  sampleRate: number,
  s: S | null
): DynamicsTrace | null {
  const usable = input && input[0]?.length && s ? input : null;
  const live = usable && s ? `${inputId(usable)}|${sampleRate}|${JSON.stringify(s)}` : "";
  const long = (usable?.[0]?.length ?? 0) > LIVE_TRACE_MAX_FRAMES;
  // Short sounds: the value is also the flush key, so it passes through with no timer.
  const { settled } = useSettled(live, long ? "long" : live);
  const inputs = useMemo(() => new Map<string, readonly Float32Array[]>(), []);
  if (usable && !inputs.has(live)) {
    // The inputs a pending key may still name; a few is enough, as the key only lags behind.
    inputs.set(live, usable);
    for (const k of inputs.keys()) {
      if (inputs.size <= 4) {
        break;
      }
      inputs.delete(k);
    }
  }
  const key = long ? settled : live;
  return useMemo(() => {
    const src = key ? inputs.get(key) : undefined;
    if (!src || !src[0]?.length) {
      return null;
    }
    // The key is `${input id}|${sample rate}|${settings JSON}`: use its own rate, not the
    // current one, which may already belong to a newer source.
    const a = key.indexOf("|");
    const b = key.indexOf("|", a + 1);
    return cachedTrace(fn, src, Number(key.slice(a + 1, b)), JSON.parse(key.slice(b + 1)) as S);
    // `key` names the input and the settings; the rest is looked up by it.
  }, [fn, key, inputs]);
}
