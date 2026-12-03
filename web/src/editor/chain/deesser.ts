/**
 * The De-esser's indicators, as pure functions of its parameters and the sound reaching it
 * (ADR 0017): where its split sits, its response, and how much it turns the band above the split
 * down over time.
 *
 * They mirror the backend module (backend/fx/ffmpeg_modules.py): `deessFrequencyOption` and
 * `deessIntensityOption` are its `deess_frequency_option` / `deess_intensity_option` (the table
 * and constants are copied; a pytest checks they match), and `runDeesser` runs the filter's own
 * per-sample arithmetic at the module's reference rate (a one-pole split updated on alternating
 * samples, a sensitivity from the signal's sample-to-sample differences, the band above the
 * split divided by a ratio that rises with it and falls back), so the trace is what the render
 * does. The port must change with the filter or with the options the module sends it.
 */

import { traceHop, useDynamicsTrace, type DynamicsTrace } from "./dynamics";
import type { ChainModule } from "./model";

/** Mirrors DEESS_REF_RATE. */
export const DEESS_REF_RATE = 44100;
/** Mirrors DEESS_FREQ_TABLE: the split's crossover (Hz) at the reference rate per option. */
export const DEESS_FREQ_TABLE: readonly (readonly [number, number])[] = [
  [0.2, 141.0],
  [0.24, 206.0],
  [0.28, 283.0],
  [0.32, 370.0],
  [0.36, 475.0],
  [0.4, 603.0],
  [0.44, 746.0],
  [0.48, 904.0],
  [0.52, 1091.0],
  [0.56, 1296.0],
  [0.6, 1533.0],
  [0.64, 1836.0],
  [0.68, 2175.0],
  [0.72, 2591.0],
  [0.76, 3097.0],
  [0.8, 3752.0],
  [0.84, 4682.0],
  [0.88, 6183.0],
  [0.9, 7296.0],
  [0.91, 8393.0],
];
/** Mirrors DEESS_INTENSITY_SPAN_DB. */
export const DEESS_INTENSITY_SPAN_DB = 58.0;
/** Mirrors DEESS_RATE_COMP_DB. */
export const DEESS_RATE_COMP_DB = 60.0;
const SENSE_MAX = 8192;
const MAX_REDUCTION_DB = 48;

export interface DeEsserSettings {
  intensityPct: number;
  maxReductionDb: number;
  frequencyHz: number;
}

const num = (m: ChainModule, k: string, fallback: number): number => {
  const v = Number(m.params[k]);
  return Number.isFinite(v) ? v : fallback;
};

export function deesserSettings(m: ChainModule): DeEsserSettings {
  return {
    intensityPct: Math.min(100, Math.max(0, num(m, "intensity_pct", 50))),
    maxReductionDb: Math.min(MAX_REDUCTION_DB, Math.max(0, num(m, "max_reduction_db", 12))),
    frequencyHz: num(m, "frequency_hz", 3000),
  };
}

/** The filter's frequency option for a split at `frequencyHz`, and the split (Hz) it gives at
 * `sampleRate` (lower when the rate cannot reach the one asked for). */
export function deessFrequencyOption(frequencyHz: number, sampleRate: number): { option: number; hz: number } {
  const ref = (frequencyHz * DEESS_REF_RATE) / sampleRate;
  const t = DEESS_FREQ_TABLE;
  let f = t[0][0];
  let got = t[0][1];
  if (ref >= t[t.length - 1][1]) {
    [f, got] = t[t.length - 1];
  } else if (ref > t[0][1]) {
    for (let k = 0; k + 1 < t.length; k++) {
      const [f0, h0] = t[k];
      const [f1, h1] = t[k + 1];
      if (h0 <= ref && ref <= h1) {
        const u = (Math.log(ref) - Math.log(h0)) / (Math.log(h1) - Math.log(h0));
        f = f0 + u * (f1 - f0);
        got = ref;
        break;
      }
    }
  }
  return { option: f, hz: (got * sampleRate) / DEESS_REF_RATE };
}

/** The filter's intensity option (0..1) for Intensity (%) at `sampleRate`. */
export function deessIntensityOption(intensityPct: number, sampleRate: number): number {
  if (intensityPct <= 0) {
    return 0;
  }
  const senseDb =
    (intensityPct / 100) * DEESS_INTENSITY_SPAN_DB + DEESS_RATE_COMP_DB * Math.log10(sampleRate / DEESS_REF_RATE);
  return Math.min(1, Math.max(0, (10 ** (senseDb / 20) / SENSE_MAX) ** 0.2));
}

/** How the split turns the sound down at `hz` while the band above it is divided by `ratio`
 * (dB, <= 0): the split drawn as a one-pole crossover at `splitHz`, its measured -3 dB point. */
export function splitResponseDb(hz: number, splitHz: number, ratio: number): number {
  const x = hz / splitHz;
  // Low part L = 1 / (1 + jx), high part 1 - L = jx / (1 + jx); out = L + (1 - L) / ratio.
  const re = 1 / (1 + x * x);
  const im = -x / (1 + x * x);
  const outRe = re + (1 - re) / ratio;
  const outIm = im - im / ratio;
  return 10 * Math.log10(Math.max(1e-12, outRe * outRe + outIm * outIm));
}

/**
 * The filter's arithmetic over `channels` at the module's options for `sampleRate`, calling
 * `visit(channel, index, out, ratio, high)` per sample: the output sample, the ratio the band above
 * the split is divided by, and that band's sample before the division.
 */
export function runDeesser(
  channels: readonly Float32Array[],
  sampleRate: number,
  s: DeEsserSettings,
  visit: (ch: number, i: number, out: number, ratio: number, high: number) => void
): void {
  const intensity = deessIntensityOption(s.intensityPct, sampleRate) ** 5 * SENSE_MAX;
  const m = 1 - s.maxReductionDb / MAX_REDUCTION_DB;
  const maxdess = 1 / 10 ** (((m - 1) * 48) / 20);
  const iirAmount = deessFrequencyOption(s.frequencyHz, sampleRate).option ** 2;
  for (let c = 0; c < channels.length; c++) {
    const src = channels[c];
    let s1 = 0;
    let s2 = 0;
    let s3 = 0;
    let iirA = 0;
    let iirB = 0;
    let ratioA = 1;
    let ratioB = 1;
    let flip = false;
    for (let i = 0; i < src.length; i++) {
      const x = src[i];
      s3 = s2;
      s2 = s1;
      s1 = x;
      const m1 = (s1 - s2) * ((s1 - s2) / 1.3);
      const m2 = (s2 - s3) * ((s1 - s2) / 1.3);
      let sense = (m1 - m2) * ((m1 - m2) / 1.3);
      const attackspeed = 7 + sense * 1024;
      sense = 1 + intensity * intensity * sense;
      sense = Math.min(sense, intensity);
      const recovery = 1 + 0.01 / sense;
      const offset = 1 - Math.abs(x);
      let ratio: number;
      let low: number;
      if (flip) {
        iirA = iirA * (1 - offset * iirAmount) + x * (offset * iirAmount);
        ratioA = ratioA < sense ? (ratioA * attackspeed + sense) / (attackspeed + 1) : 1 + (ratioA - 1) / recovery;
        ratioA = Math.min(ratioA, maxdess);
        ratio = ratioA;
        low = iirA;
      } else {
        iirB = iirB * (1 - offset * iirAmount) + x * (offset * iirAmount);
        ratioB = ratioB < sense ? (ratioB * attackspeed + sense) / (attackspeed + 1) : 1 + (ratioB - 1) / recovery;
        ratioB = Math.min(ratioB, maxdess);
        ratio = ratioB;
        low = iirB;
      }
      flip = !flip;
      visit(c, i, low + (x - low) / ratio, ratio, x - low);
    }
  }
}

/** The De-esser's trace: `gainDb` is how far the band above the split is turned down (the most
 * over the channels in each hop), `levelDb` that band's peak level. */
export function deesserTrace(channels: readonly Float32Array[], sampleRate: number, s: DeEsserSettings): DynamicsTrace {
  const n = channels[0]?.length ?? 0;
  const hop = traceHop(sampleRate);
  const count = Math.ceil(n / hop);
  const maxRatio = new Float32Array(count).fill(1);
  const peak = new Float32Array(count);
  runDeesser(channels, sampleRate, s, (_c, i, _out, ratio, high) => {
    const h = Math.floor(i / hop);
    if (ratio > maxRatio[h]) {
      maxRatio[h] = ratio;
    }
    const a = Math.abs(high);
    if (a > peak[h]) {
      peak[h] = a;
    }
  });
  const levelDb = new Float32Array(count);
  const gainDb = new Float32Array(count);
  let minGainDb = 0;
  let minAt = 0;
  for (let h = 0; h < count; h++) {
    levelDb[h] = peak[h] > 1e-9 ? 20 * Math.log10(peak[h]) : -180;
    const db = -20 * Math.log10(Math.max(1, maxRatio[h]));
    gainDb[h] = db;
    if (db < minGainDb) {
      minGainDb = db;
      minAt = h;
    }
  }
  return { hop, levelDb, gainDb, minGainDb, minAt };
}

/** The trace of `input` (null without one), shared with the waveform (chain/dynamics.ts). */
export function useDeesserTrace(
  input: readonly Float32Array[] | null,
  sampleRate: number,
  s: DeEsserSettings | null
): DynamicsTrace | null {
  return useDynamicsTrace(deesserTrace, input, sampleRate, s);
}
