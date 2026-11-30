/**
 * Soft clipper for Trim & Gain, placed before gain and normalization so a few
 * stray peaks no longer decide the normalized level.
 *
 * The threshold is relative to the input's own peak ("peak reduction" in dB),
 * so the control does the same thing on a quiet and a loud file. The curve is
 * linear up to the knee start `k` (see `kneeStart`) and then bends smoothly
 * (tanh) towards the threshold `T`, which it never exceeds: knee 0 is a hard
 * clip at `T`, knee 1 starts bending 8 dB below it.
 *
 * Clipping adds harmonics that alias at the base rate, so the curve runs at 4x
 * oversampling (windowed-sinc FIR up and down). Below the knee the curve is the
 * identity, so only the stretches that reach the knee, plus a filter margin,
 * are oversampled; the rest is copied. That keeps long files fast.
 */

export interface ClipSpec {
  /** Peak reduction in dB; 0 = off. */
  reductionDb: number;
  /** 0 = hard, 1 = softest. */
  knee: number;
}

export const CLIP_MAX_REDUCTION_DB = 12;

const OS = 4;
/** FIR length at the oversampled rate; odd, with (TAPS - 1) a multiple of OS. */
const TAPS = 129;
/** Kaiser beta: about 80 dB stopband. */
const BETA = 8;
const HALF = (TAPS - 1) / 2;
/** Input samples of filter context on each side (half the FIR, at the base rate). */
const CONTEXT = Math.ceil(HALF / OS) + 1;
/** Input samples kept around each oversampled stretch, so its edges are linear. */
const MARGIN = CONTEXT + 8;

let firCache: Float32Array | null = null;

function besselI0(x: number): number {
  let sum = 1;
  let term = 1;
  for (let k = 1; k < 40; k++) {
    term *= (x / (2 * k)) * (x / (2 * k));
    sum += term;
    if (term < 1e-12 * sum) {
      break;
    }
  }
  return sum;
}

/**
 * Kaiser-windowed sinc low-pass, cutoff at the base rate's Nyquist: flat to
 * ~0.42 of the base rate, stop band from ~0.58. Images of the input lie above
 * 0.58 and are removed; clip harmonics between 0.5 and 0.58 fold back above
 * 0.42 (above 20 kHz at 48 kHz), which halves the filter for inaudible cost.
 */
function fir(): Float32Array {
  if (firCache) {
    return firCache;
  }
  const h = new Float32Array(TAPS);
  const fc = 0.5 / OS; // cutoff in cycles per oversampled sample
  const i0b = besselI0(BETA);
  let sum = 0;
  for (let n = 0; n < TAPS; n++) {
    const m = n - HALF;
    const sinc = m === 0 ? 2 * fc : Math.sin(2 * Math.PI * fc * m) / (Math.PI * m);
    const r = m / HALF;
    const w = besselI0(BETA * Math.sqrt(Math.max(0, 1 - r * r))) / i0b;
    h[n] = sinc * w;
    sum += h[n];
  }
  for (let n = 0; n < TAPS; n++) {
    h[n] /= sum;
  }
  firCache = h;
  return h;
}

/** The static curve for threshold `t` (> 0) and knee start `k` (0 <= k < t). */
export function clipCurve(x: number, t: number, k: number): number {
  const a = Math.abs(x);
  if (a <= k) {
    return x;
  }
  const span = t - k;
  const y = span > 1e-12 ? k + span * Math.tanh((a - k) / span) : t;
  return x < 0 ? -y : y;
}

export function peakOf(channels: readonly Float32Array[], from = 0, to?: number): number {
  let peak = 0;
  for (const ch of channels) {
    const end = Math.min(ch.length, to ?? ch.length);
    for (let i = Math.max(0, from); i < end; i++) {
      const a = Math.abs(ch[i]);
      if (a > peak) {
        peak = a;
      }
    }
  }
  return peak;
}

/**
 * Where the curve leaves the straight line. The softest knee starts 8 dB under
 * the threshold: softer would be saturation of the whole sound, not clipping.
 */
export function kneeStart(t: number, knee: number): number {
  return t * (1 - 0.6 * Math.max(0, Math.min(1, knee)));
}

/** Linear threshold for a given input peak, or null when the clipper is off. */
export function clipThreshold(peak: number, spec: ClipSpec): number | null {
  if (spec.reductionDb <= 0.01 || peak <= 1e-6) {
    return null;
  }
  const r = Math.min(CLIP_MAX_REDUCTION_DB, spec.reductionDb);
  return peak * Math.pow(10, -r / 20);
}

/** Stretches [start, end) where |x| reaches `k` in any channel, merged and padded. */
function activeRanges(channels: readonly Float32Array[], k: number): [number, number][] {
  const len = channels[0]?.length ?? 0;
  const out: [number, number][] = [];
  let i = 0;
  while (i < len) {
    let hot = false;
    for (const ch of channels) {
      if (Math.abs(ch[i]) > k) {
        hot = true;
        break;
      }
    }
    if (!hot) {
      i++;
      continue;
    }
    const start = Math.max(0, i - MARGIN);
    let lastHot = i;
    let j = i + 1;
    // Extend while hot samples keep coming within two margins.
    while (j < len && j - lastHot <= 2 * MARGIN) {
      for (const ch of channels) {
        if (Math.abs(ch[j]) > k) {
          lastHot = j;
          break;
        }
      }
      j++;
    }
    const end = Math.min(len, lastHot + 1 + MARGIN);
    const prev = out[out.length - 1];
    if (prev && start <= prev[1]) {
      prev[1] = end;
    } else {
      out.push([start, end]);
    }
    i = end;
  }
  return out;
}

/** Oversample `x[a, b)`, clip, and write the band-limited result into `y[a, b)`. */
function clipStretch(
  x: Float32Array,
  y: Float32Array,
  a: number,
  b: number,
  t: number,
  k: number
): void {
  const h = fir();
  const P = HALF / OS; // input-rate delay of each filter
  // The down filter for y[a] and y[b-1] needs oversampled signal CONTEXT samples
  // beyond the stretch, so the up stage covers input samples [u0, u1).
  const u0 = a - CONTEXT;
  const u1 = b + CONTEXT;
  const n = u1 - u0;
  // Input with P samples of context each side, zero outside the file.
  const xs = new Float32Array(n + 2 * P + 1);
  for (let i = 0; i < xs.length; i++) {
    const xi = u0 - P + i;
    xs[i] = xi >= 0 && xi < x.length ? x[xi] : 0;
  }
  // Up (polyphase): up[q*OS + p] = OS * sum_j h[p + j*OS] * x[u0 + q + P - j].
  // Stored with HALF zeros on both sides so the down filter needs no checks.
  const up = new Float32Array(n * OS + 2 * HALF);
  for (let p = 0; p < OS; p++) {
    const taps = Math.floor((TAPS - 1 - p) / OS) + 1;
    for (let q = 0; q < n; q++) {
      let acc = 0;
      const base = q + 2 * P; // index of x[u0 + q + P] in xs
      for (let j = 0; j < taps; j++) {
        acc += h[p + j * OS] * xs[base - j];
      }
      up[HALF + q * OS + p] = clipCurve(acc * OS, t, k);
    }
  }
  // Down: low-pass and keep every OS-th sample.
  for (let m = a; m < b; m++) {
    const c = HALF + (m - u0) * OS + HALF; // index of up[(m-u0)*OS + HALF] with the zero pad
    let acc = 0;
    for (let tap = 0; tap < TAPS; tap++) {
      acc += h[tap] * up[c - tap];
    }
    y[m] = acc;
  }
}

/**
 * Clip `channels` in place with threshold `t`. Returns false when nothing
 * reached the knee (the input is untouched).
 */
export function applyClipInPlace(
  channels: Float32Array[],
  t: number,
  knee: number,
  oversample = true
): boolean {
  const k = kneeStart(t, knee);
  const ranges = activeRanges(channels, k);
  if (ranges.length === 0) {
    return false;
  }
  if (!oversample) {
    // Draft: the curve per sample at the base rate. Fast, but clip harmonics alias.
    for (const ch of channels) {
      for (const [a, b] of ranges) {
        for (let i = a; i < b; i++) {
          ch[i] = clipCurve(ch[i], t, k);
        }
      }
    }
    return true;
  }
  for (const ch of channels) {
    const src = new Float32Array(ch); // the stretches read the unclipped input
    for (const [a, b] of ranges) {
      clipStretch(src, ch, a, b, t, k);
    }
    // Stretch edges sit in the linear region; the filter's margin makes them meet the copy.
  }
  return true;
}
