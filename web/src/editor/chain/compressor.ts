/**
 * The Compressor's indicators, as pure functions of its parameters and the sound reaching it
 * (ADR 0017): its transfer curve, its Auto makeup, and its gain reduction over time.
 *
 * They mirror the backend module (backend/fx/ffmpeg_modules.py): `staticGainDb` and
 * `autoMakeupDb` are its `static_gain_db` / `auto_makeup_db`, and `compressorTrace` runs the
 * same level detector and gain computer the backend's filter runs (one-pole attack / release on
 * the channel-averaged level, squared for RMS, a soft knee in the log domain), so the trace is
 * what the render does, not an estimate of it. That is also why the card never hands over to
 * values a render reports (ADR 0017 point 3): there is no backend trace to hand over to, and
 * the one it reports (makeup) is the same formula.
 */

import { useMemo } from "react";
import { useSettled } from "../liveParams";
import type { ChainModule } from "./model";

/** Mirrors AUTO_MAKEUP_SHARE in backend/fx/ffmpeg_modules.py. */
export const AUTO_MAKEUP_SHARE = 0.5;
export const COMP_MAX_MAKEUP_DB = 36;

export interface CompressorSettings {
  thresholdDb: number;
  ratio: number;
  attackMs: number;
  releaseMs: number;
  kneeDb: number;
  /** The makeup applied: Auto makeup's when it is on, else the Makeup knob's. */
  makeupDb: number;
  /** 0..1, the compressed share of the output. */
  mix: number;
  rms: boolean;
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
    attackMs: num(m, "attack_ms", 10),
    releaseMs: num(m, "release_ms", 100),
    kneeDb,
    makeupDb: auto ? autoMakeupDb(thresholdDb, ratio, kneeDb) : num(m, "makeup_db", 0),
    mix: Math.min(1, Math.max(0, num(m, "mix_pct", 100) / 100)),
    rms: m.params.detection !== "peak",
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

export interface CompressorTrace {
  /** Samples per value. */
  hop: number;
  /** The detector's level (dB) per hop: the highest in the hop. */
  levelDb: Float32Array;
  /** What the compressor takes off (dB, <= 0) per hop, the most in the hop: the gain with the
   * Mix's dry part added back, before makeup (makeup is a separate, fixed gain). */
  gainDb: Float32Array;
  /** The most taken off anywhere (dB, <= 0), and where (hop index). */
  minGainDb: number;
  minAt: number;
}

function hermite(x: number, x0: number, x1: number, p0: number, p1: number, m0: number, m1: number): number {
  const width = x1 - x0;
  const t = (x - x0) / width;
  const a = m0 * width;
  const b = m1 * width;
  return (2 * p0 + a - 2 * p1 + b) * t ** 3 + (-3 * p0 - 2 * a + 3 * p1 - b) * t ** 2 + a * t + p0;
}

/** The gain the compressor applies over `channels`, one value per `hop` samples (about 1 ms). */
export function compressorTrace(
  channels: readonly Float32Array[],
  sampleRate: number,
  s: CompressorSettings
): CompressorTrace {
  const n = channels[0]?.length ?? 0;
  const nCh = Math.max(1, channels.length);
  const hop = Math.max(1, Math.round(sampleRate / 1000));
  const count = Math.ceil(n / hop);
  const levelDb = new Float32Array(count).fill(-180);
  const gainDb = new Float32Array(count);
  const thr = 10 ** (s.thresholdDb / 20);
  const knee = 10 ** (s.kneeDb / 20);
  const th = Math.log(thr);
  const kneeStartLin = thr / Math.sqrt(knee);
  const ks = Math.log(kneeStartLin);
  const ke = Math.log(thr * Math.sqrt(knee));
  const cke = (ke - th) / s.ratio + th;
  const attack = Math.min(1, 1 / ((Math.max(0.01, s.attackMs) * sampleRate) / 4000));
  const release = Math.min(1, 1 / ((Math.max(0.01, s.releaseMs) * sampleRate) / 4000));
  const detector = s.rms ? kneeStartLin * kneeStartLin : kneeStartLin;
  const delta = 1 / s.ratio;
  let env = 0;
  let minGainDb = 0;
  let minAt = 0;
  for (let h = 0; h < count; h++) {
    let peakEnv = 0;
    let minGain = 1;
    const end = Math.min(n, (h + 1) * hop);
    for (let i = h * hop; i < end; i++) {
      let a = 0;
      for (let c = 0; c < channels.length; c++) {
        a += Math.abs(channels[c][i]);
      }
      a /= nCh;
      if (s.rms) {
        a *= a;
      }
      env += (a - env) * (a > env ? attack : release);
      if (env > peakEnv) {
        peakEnv = env;
      }
      if (env > 0 && env > detector) {
        let slope = Math.log(env);
        if (s.rms) {
          slope *= 0.5;
        }
        let gain = (slope - th) / s.ratio + th;
        if (knee > 1 && slope < ke) {
          gain = hermite(slope, ks, ke, ks, cke, 1, delta);
        }
        const g = Math.exp(gain - slope);
        if (g < minGain) {
          minGain = g;
        }
      }
    }
    const level = s.rms ? Math.sqrt(peakEnv) : peakEnv;
    levelDb[h] = level > 1e-9 ? 20 * Math.log10(level) : -180;
    const db = mixedGainDb(20 * Math.log10(minGain), s.mix);
    gainDb[h] = db;
    if (db < minGainDb) {
      minGainDb = db;
      minAt = h;
    }
  }
  return { hop, levelDb, gainDb, minGainDb, minAt };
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

/** The last few traces, so the card and the waveform share one computation (no WeakMap: the
 * Studio empties superseded channel lists rather than dropping them, which would keep their
 * traces alive). */
const traceCache: { input: number; key: string; trace: CompressorTrace }[] = [];
const TRACE_CACHE_SIZE = 2;

export function cachedTrace(
  channels: readonly Float32Array[],
  sampleRate: number,
  s: CompressorSettings
): CompressorTrace {
  const key = `${sampleRate}|${JSON.stringify(s)}`;
  // By the input's id, so the cache holds no audio (an old source can be collected).
  const input = inputId(channels);
  const hit = traceCache.find((e) => e.input === input && e.key === key);
  if (hit) {
    return hit.trace;
  }
  const trace = compressorTrace(channels, sampleRate, s);
  traceCache.unshift({ input, key, trace });
  traceCache.length = Math.min(traceCache.length, TRACE_CACHE_SIZE);
  return trace;
}

/** The trace of `input` (null without one): follows the settings and the input at once on short
 * sounds, and once both settle on long ones (LIVE_TRACE_MAX_FRAMES). */
export function useCompressorTrace(
  input: readonly Float32Array[] | null,
  sampleRate: number,
  s: CompressorSettings | null
): CompressorTrace | null {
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
    return cachedTrace(src, Number(key.slice(a + 1, b)), JSON.parse(key.slice(b + 1)) as CompressorSettings);
    // `key` names the input and the settings; the rest is looked up by it.
  }, [key, inputs]);
}
