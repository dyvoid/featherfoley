/**
 * The De-esser's live indicators (ADR 0029 decision 2): where its split sits and its response,
 * pure functions of its parameters that follow the knobs while they move.
 *
 * `deessFrequencyOption` mirrors `deess_frequency_option` in backend/fx/ffmpeg_modules.py, on
 * the table the backend serves with the module (its `tables`), pinned by a parity test
 * (web/e2e/live-parity.spec.ts). How much it turns the band above the split down over time is
 * measured by the backend and arrives with the module view (chain/dynamics.ts).
 */

import type { ChainModule } from "./model";

/** The module's static data (backend/fx/ffmpeg_modules.py, the de-esser's `tables`). */
export interface DeEsserTables {
  /** The rate the filter runs at, whatever the sound's rate. */
  ref_rate: number;
  /** [option, crossover Hz at ref_rate], rising. */
  frequency_table: [number, number][];
}

export interface DeEsserSettings {
  maxReductionDb: number;
  frequencyHz: number;
}

const num = (m: ChainModule, k: string, fallback: number): number => {
  const v = Number(m.params[k]);
  return Number.isFinite(v) ? v : fallback;
};

export function deesserSettings(m: ChainModule): DeEsserSettings {
  return {
    maxReductionDb: Math.max(0, num(m, "max_reduction_db", 12)),
    frequencyHz: num(m, "frequency_hz", 3000),
  };
}

/** The filter's frequency option for a split at `frequencyHz`, and the split (Hz) it gives at
 * `sampleRate` (lower when the rate cannot reach the one asked for). */
export function deessFrequencyOption(
  frequencyHz: number,
  sampleRate: number,
  tables: DeEsserTables
): { option: number; hz: number } {
  const ref = (frequencyHz * tables.ref_rate) / sampleRate;
  const t = tables.frequency_table;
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
  return { option: f, hz: (got * sampleRate) / tables.ref_rate };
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
