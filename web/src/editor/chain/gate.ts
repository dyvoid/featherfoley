/**
 * The Gate's indicators, as pure functions of its parameters and the sound reaching it
 * (ADR 0017): its transfer curve and its gain reduction over time.
 *
 * They mirror the backend module (backend/fx/ffmpeg_modules.py): `gateStaticGainDb` is its
 * `gate_static_gain_db`, and `gateTrace` runs the same level detector and gain computer the
 * backend's filter runs with the module's options (peak level averaged over the channels, a
 * one-pole attack / release on it, downward expansion under the threshold eased over the knee by
 * a cubic Hermite in the log domain, floored at the range), so the trace is what the render does.
 * The port must change with the filter or with the options the module sends it.
 */

import { hermite, traceHop, useDynamicsTrace, type DynamicsTrace } from "./dynamics";
import type { ChainModule } from "./model";

export interface GateSettings {
  thresholdDb: number;
  ratio: number;
  /** The most it turns down (dB, >= 0). */
  rangeDb: number;
  attackMs: number;
  releaseMs: number;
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
    attackMs: num(m, "attack_ms", 1),
    releaseMs: num(m, "release_ms", 100),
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

/** The gain the gate applies over `channels`, one value per hop (about 1 ms). */
export function gateTrace(channels: readonly Float32Array[], sampleRate: number, s: GateSettings): DynamicsTrace {
  const n = channels[0]?.length ?? 0;
  const nCh = Math.max(1, channels.length);
  const hop = traceHop(sampleRate);
  const count = Math.ceil(n / hop);
  const levelDb = new Float32Array(count).fill(-180);
  const gainDb = new Float32Array(count);
  const thr = 10 ** (s.thresholdDb / 20);
  const knee = 10 ** (s.kneeDb / 20);
  const range = 10 ** (-s.rangeDb / 20);
  const th = Math.log(thr);
  const ks = Math.log(thr / Math.sqrt(knee));
  const ke = Math.log(thr * Math.sqrt(knee));
  const kneeStopLin = thr * Math.sqrt(knee);
  const kneeStartGain = (ks - th) * s.ratio + th;
  const attack = Math.min(1, 1 / ((Math.max(0.01, s.attackMs) * sampleRate) / 4000));
  const release = Math.min(1, 1 / ((Math.max(0.01, s.releaseMs) * sampleRate) / 4000));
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
      env += (a - env) * (a > env ? attack : release);
      if (env > peakEnv) {
        peakEnv = env;
      }
      if (env > 0 && env < kneeStopLin) {
        const slope = Math.log(env);
        let gain = (slope - th) * s.ratio + th;
        if (knee > 1 && slope > ks) {
          gain = hermite(slope, ks, ke, kneeStartGain, ke, s.ratio, 1);
        }
        const g = Math.max(range, Math.exp(gain - slope));
        if (g < minGain) {
          minGain = g;
        }
      }
    }
    levelDb[h] = peakEnv > 1e-9 ? 20 * Math.log10(peakEnv) : -180;
    const db = minGain > 1e-9 ? 20 * Math.log10(minGain) : -180;
    gainDb[h] = db;
    if (db < minGainDb) {
      minGainDb = db;
      minAt = h;
    }
  }
  return { hop, levelDb, gainDb, minGainDb, minAt };
}

/** The trace of `input` (null without one), shared with the waveform (chain/dynamics.ts). */
export function useGateTrace(
  input: readonly Float32Array[] | null,
  sampleRate: number,
  s: GateSettings | null
): DynamicsTrace | null {
  return useDynamicsTrace(gateTrace, input, sampleRate, s);
}
