/**
 * The 5-band EQ in the browser: its settings, their limits, and the filter design. The Studio's
 * EQ module renders on the backend (backend/fx, ADR 0011); this is what the browser still needs:
 * response curves for the EQ graph, and the tone filter Variations applies per take. The
 * coefficients must stay the same as backend/fx/dsp.py, which draws the same curves.
 */

export type EqBandId = "hp" | "low" | "mid" | "high" | "lp";
export type EqSlope = 12 | 24 | 36 | 48;
export type EqToneType = "bell" | "shelf";

/** High-pass / low-pass band: Butterworth cut, 12-48 dB/oct. */
export interface EqCutBand {
  on: boolean;
  freqHz: number;
  slope: EqSlope;
}

/**
 * Low / mid / high band. `type` picks bell or shelf (low = low shelf,
 * high = high shelf); the mid band is always a bell.
 */
export interface EqToneBand {
  on: boolean;
  freqHz: number;
  /** Gain in dB (-18 to +18). */
  gainDb: number;
  q: number;
  type: EqToneType;
}

/** Five fixed bands in series: HP -> Low -> Mid -> High -> LP. */
export interface EqSpec {
  /** Global bypass: false skips every band (A/B against the dry sound). */
  on: boolean;
  hp: EqCutBand;
  low: EqToneBand;
  mid: EqToneBand;
  high: EqToneBand;
  lp: EqCutBand;
}

export const EQ_BAND_IDS: readonly EqBandId[] = ["hp", "low", "mid", "high", "lp"];
export const EQ_MIN_HZ = 20;
export const EQ_MAX_HZ = 20000;
export const EQ_MAX_GAIN_DB = 18;
export const EQ_MIN_Q = 0.3;
export const EQ_MAX_BELL_Q = 10;
/** Shelves above this Q overshoot into a bump/dip either side of the corner. */
export const EQ_MAX_SHELF_Q = 2;
export const EQ_SLOPES: readonly EqSlope[] = [12, 24, 36, 48];

export const DEFAULT_EQ_SPEC: EqSpec = {
  on: true,
  hp: { on: false, freqHz: 80, slope: 24 },
  // Only the Mid band starts on; the others are switched on when needed.
  low: { on: false, freqHz: 120, gainDb: 0, q: Math.SQRT1_2, type: "shelf" },
  mid: { on: true, freqHz: 1200, gainDb: 0, q: 1.0, type: "bell" },
  high: { on: false, freqHz: 4500, gainDb: 0, q: Math.SQRT1_2, type: "shelf" },
  lp: { on: false, freqHz: 16000, slope: 24 },
};

export function isCutBand(id: EqBandId): id is "hp" | "lp" {
  return id === "hp" || id === "lp";
}

export function eqQRange(band: EqToneBand): [number, number] {
  return [EQ_MIN_Q, band.type === "shelf" ? EQ_MAX_SHELF_Q : EQ_MAX_BELL_Q];
}

/**
 * The highest frequency a band can act at for this sample rate: the same limits the backend's
 * filters apply (backend/fx/dsp.py), so a node or readout never shows a frequency the filter
 * does not use. Below Nyquist, and never above EQ_MAX_HZ.
 */
export function eqMaxHz(id: EqBandId, sampleRate: number): number {
  const k = id === "hp" ? 0.48 : id === "lp" ? 0.49 : 0.45;
  return Math.max(EQ_MIN_HZ, Math.min(EQ_MAX_HZ, sampleRate * k));
}

/** Where a band acts: its frequency, limited by the sample rate (see eqMaxHz). */
export function eqEffectiveHz(spec: EqSpec, id: EqBandId, sampleRate: number): number {
  return Math.min(spec[id].freqHz, eqMaxHz(id, sampleRate));
}

/** Clamp a band to its valid ranges (shared by drag, keyboard and typed values). */
export function clampToneBand(band: EqToneBand, maxHz = EQ_MAX_HZ): EqToneBand {
  const [qMin, qMax] = eqQRange(band);
  return {
    ...band,
    freqHz: Math.max(EQ_MIN_HZ, Math.min(maxHz, band.freqHz)),
    gainDb: Math.max(-EQ_MAX_GAIN_DB, Math.min(EQ_MAX_GAIN_DB, band.gainDb)),
    q: Math.max(qMin, Math.min(qMax, band.q)),
  };
}

export function clampCutBand(band: EqCutBand, maxHz = EQ_MAX_HZ): EqCutBand {
  return {
    ...band,
    freqHz: Math.max(EQ_MIN_HZ, Math.min(maxHz, band.freqHz)),
  };
}

/**
 * What double-clicking a band's node resets: tone bands go back to 0 dB
 * (frequency, Q and type kept), cut bands back to their default cutoff.
 */
export function zeroEqBand(spec: EqSpec, id: EqBandId): EqSpec {
  if (isCutBand(id)) {
    return { ...spec, [id]: { ...spec[id], freqHz: DEFAULT_EQ_SPEC[id].freqHz } };
  }
  return { ...spec, [id]: { ...spec[id], gainDb: 0 } };
}

interface BiquadCoeffs {
  b0: number;
  b1: number;
  b2: number;
  a1: number;
  a2: number;
}

function makeHighpass(fc: number, sr: number, q = Math.SQRT1_2): BiquadCoeffs {
  const w0 = (2 * Math.PI * Math.max(10, Math.min(fc, sr * 0.48))) / sr;
  const cos = Math.cos(w0);
  const alpha = Math.sin(w0) / (2 * q);
  const b0 = (1 + cos) / 2;
  const b1 = -(1 + cos);
  const b2 = (1 + cos) / 2;
  const a0 = 1 + alpha;
  const a1 = -2 * cos;
  const a2 = 1 - alpha;
  return { b0: b0 / a0, b1: b1 / a0, b2: b2 / a0, a1: a1 / a0, a2: a2 / a0 };
}

function makeLowpass(fc: number, sr: number, q = Math.SQRT1_2): BiquadCoeffs {
  const w0 = (2 * Math.PI * Math.max(20, Math.min(fc, sr * 0.49))) / sr;
  const cos = Math.cos(w0);
  const alpha = Math.sin(w0) / (2 * q);
  const b0 = (1 - cos) / 2;
  const b1 = 1 - cos;
  const b2 = (1 - cos) / 2;
  const a0 = 1 + alpha;
  const a1 = -2 * cos;
  const a2 = 1 - alpha;
  return { b0: b0 / a0, b1: b1 / a0, b2: b2 / a0, a1: a1 / a0, a2: a2 / a0 };
}

function makeLowShelf(
  fc: number,
  gainDb: number,
  q: number,
  sr: number
): BiquadCoeffs {
  const A = Math.pow(10, gainDb / 40);
  const w0 = (2 * Math.PI * Math.max(20, Math.min(fc, sr * 0.45))) / sr;
  const cos = Math.cos(w0);
  const sin = Math.sin(w0);
  const alpha = sin / (2 * Math.max(0.1, q));
  const twoSqrtAAlpha = 2 * Math.sqrt(A) * alpha;
  const b0 = A * (A + 1 - (A - 1) * cos + twoSqrtAAlpha);
  const b1 = 2 * A * (A - 1 - (A + 1) * cos);
  const b2 = A * (A + 1 - (A - 1) * cos - twoSqrtAAlpha);
  const a0 = A + 1 + (A - 1) * cos + twoSqrtAAlpha;
  const a1 = -2 * (A - 1 + (A + 1) * cos);
  const a2 = A + 1 + (A - 1) * cos - twoSqrtAAlpha;
  return { b0: b0 / a0, b1: b1 / a0, b2: b2 / a0, a1: a1 / a0, a2: a2 / a0 };
}

function makeHighShelf(
  fc: number,
  gainDb: number,
  q: number,
  sr: number
): BiquadCoeffs {
  const A = Math.pow(10, gainDb / 40);
  const w0 = (2 * Math.PI * Math.max(20, Math.min(fc, sr * 0.45))) / sr;
  const cos = Math.cos(w0);
  const sin = Math.sin(w0);
  const alpha = sin / (2 * Math.max(0.1, q));
  const twoSqrtAAlpha = 2 * Math.sqrt(A) * alpha;
  const b0 = A * (A + 1 + (A - 1) * cos + twoSqrtAAlpha);
  const b1 = -2 * A * (A - 1 + (A + 1) * cos);
  const b2 = A * (A + 1 + (A - 1) * cos - twoSqrtAAlpha);
  const a0 = A + 1 - (A - 1) * cos + twoSqrtAAlpha;
  const a1 = 2 * (A - 1 - (A + 1) * cos);
  const a2 = A + 1 - (A - 1) * cos - twoSqrtAAlpha;
  return { b0: b0 / a0, b1: b1 / a0, b2: b2 / a0, a1: a1 / a0, a2: a2 / a0 };
}

function makePeaking(
  fc: number,
  gainDb: number,
  q: number,
  sr: number
): BiquadCoeffs {
  const A = Math.pow(10, gainDb / 40);
  const w0 = (2 * Math.PI * Math.max(20, Math.min(fc, sr * 0.45))) / sr;
  const cos = Math.cos(w0);
  const alpha = Math.sin(w0) / (2 * Math.max(0.1, q));
  const b0 = 1 + alpha * A;
  const b1 = -2 * cos;
  const b2 = 1 - alpha * A;
  const a0 = 1 + alpha / A;
  const a1 = -2 * cos;
  const a2 = 1 - alpha / A;
  return { b0: b0 / a0, b1: b1 / a0, b2: b2 / a0, a1: a1 / a0, a2: a2 / a0 };
}

function applyBiquadInPlace(buf: Float32Array, c: BiquadCoeffs): void {
  const { b0, b1, b2, a1, a2 } = c;
  let z1 = 0;
  let z2 = 0;
  for (let i = 0; i < buf.length; i++) {
    const x = buf[i];
    const y = b0 * x + z1;
    z1 = b1 * x - a1 * y + z2;
    z2 = b2 * x - a2 * y;
    buf[i] = y;
  }
}

function stagesResponseDb(
  stages: readonly BiquadCoeffs[],
  hz: number,
  sampleRate: number
): number {
  if (stages.length === 0) {
    return 0;
  }
  const w = (2 * Math.PI * hz) / sampleRate;
  const cos1 = Math.cos(w);
  const sin1 = Math.sin(w);
  const cos2 = Math.cos(2 * w);
  const sin2 = Math.sin(2 * w);

  let totalMagSq = 1;
  for (const s of stages) {
    const nr = s.b0 + s.b1 * cos1 + s.b2 * cos2;
    const ni = -(s.b1 * sin1 + s.b2 * sin2);
    const dr = 1 + s.a1 * cos1 + s.a2 * cos2;
    const di = -(s.a1 * sin1 + s.a2 * sin2);
    const num = nr * nr + ni * ni;
    const den = Math.max(1e-12, dr * dr + di * di);
    totalMagSq *= num / den;
  }
  return 10 * Math.log10(Math.max(1e-6, totalMagSq));
}

/**
 * Evaluate the composite EQ magnitude response (in dB) at a given frequency `hz`
 * so the UI can draw an exact real-time response curve.
 */
export function evaluateEqResponseDb(
  spec: EqSpec,
  hz: number,
  sampleRate = 48000
): number {
  return stagesResponseDb(buildEqStages(spec, sampleRate), hz, sampleRate);
}

/** The composite response at many frequencies, building the stages once. */
export function eqResponseCurveDb(
  spec: EqSpec,
  freqsHz: ArrayLike<number>,
  sampleRate = 48000
): Float32Array {
  const stages = buildEqStages(spec, sampleRate);
  const out = new Float32Array(freqsHz.length);
  for (let i = 0; i < freqsHz.length; i++) {
    out[i] = stagesResponseDb(stages, freqsHz[i], sampleRate);
  }
  return out;
}

/**
 * Butterworth section Qs for an N-th order cut (N = slope / 6): a cascade of
 * N/2 biquads with these Qs gives a maximally flat passband at -3 dB on fc.
 */
function butterworthQs(slope: EqSlope): number[] {
  const order = slope / 6;
  const qs: number[] = [];
  for (let k = 1; k <= order / 2; k++) {
    qs.push(1 / (2 * Math.sin((Math.PI * (2 * k - 1)) / (2 * order))));
  }
  return qs;
}

function toneStage(
  id: "low" | "mid" | "high",
  band: EqToneBand,
  sampleRate: number
): BiquadCoeffs {
  if (band.type === "shelf" && id !== "mid") {
    return id === "low"
      ? makeLowShelf(band.freqHz, band.gainDb, band.q, sampleRate)
      : makeHighShelf(band.freqHz, band.gainDb, band.q, sampleRate);
  }
  return makePeaking(band.freqHz, band.gainDb, band.q, sampleRate);
}

/**
 * Switched-off bands, and tone bands at 0 dB, add no stage, so the default
 * spec yields none and the source passes through untouched.
 */
function buildEqStages(spec: EqSpec, sampleRate: number): BiquadCoeffs[] {
  const stages: BiquadCoeffs[] = [];
  if (!spec.on) {
    return stages;
  }
  if (spec.hp.on) {
    for (const q of butterworthQs(spec.hp.slope)) {
      stages.push(makeHighpass(spec.hp.freqHz, sampleRate, q));
    }
  }
  for (const id of ["low", "mid", "high"] as const) {
    const band = spec[id];
    if (band.on && Math.abs(band.gainDb) > 0.05) {
      stages.push(toneStage(id, band, sampleRate));
    }
  }
  if (spec.lp.on) {
    for (const q of butterworthQs(spec.lp.slope)) {
      stages.push(makeLowpass(spec.lp.freqHz, sampleRate, q));
    }
  }
  return stages;
}

/** Response of one band alone, ignoring its own and the global on switch. */
export function eqBandResponseCurveDb(
  spec: EqSpec,
  id: EqBandId,
  freqsHz: ArrayLike<number>,
  sampleRate = 48000
): Float32Array {
  const solo: EqSpec = {
    ...DEFAULT_EQ_SPEC,
    [id]: { ...spec[id], on: true },
  };
  return eqResponseCurveDb(solo, freqsHz, sampleRate);
}

export function isEqActive(eq: EqSpec): boolean {
  return buildEqStages(eq, 48000).length > 0;
}

/**
 * Filter `channels` through the EQ; switched-off and flat bands add no stage, so a flat spec
 * returns copies of the input unchanged.
 */
export function applyEq(
  channels: readonly Float32Array[],
  sampleRate: number,
  spec: EqSpec
): Float32Array[] {
  const stages = buildEqStages(spec, sampleRate);
  return channels.map((ch) => {
    const out = new Float32Array(ch);
    for (const stage of stages) {
      applyBiquadInPlace(out, stage);
    }
    return out;
  });
}
