/**
 * Core loop DSP: crossfade curves, loop baking, seam continuity analysis,
 * and zero-crossing snapping.
 *
 * A "loop" is defined by a start sample S, an end sample E (exclusive), and a
 * fade length F. The baked output is a buffer that loops seamlessly: every
 * sample of it plays once per cycle, and the wrap continues the source.
 * Three crossfade placements exist:
 *
 *  - 'pre':  the last F output samples blend the loop tail src[E-F..E] with the
 *            F samples *before* the loop start, src[S-F..S]. The seam then wraps
 *            into src[S] as natural continuation — always smooth. Needs S >= F.
 *  - 'post': the first F output samples blend src[S..S+F] with src[E..E+F], the
 *            audio *after* the loop end. Wraps src[E-1] -> src[E] naturally.
 *            Needs E+F <= length.
 *  - 'head' (Internal): no audio outside the loop is used. The loop's own head
 *            src[S..S+F] becomes the fade-in material for its tail
 *            src[E-F..E], and the output starts after it, at src[S+F]: the
 *            wrap goes from (mostly) src[S+F-1] to src[S+F]. The output is F
 *            samples shorter than the region, and F is at most half of it.
 *
 * 'auto' picks 'pre', then 'post', then 'head' by feasibility.
 */

export type FadeCurve = "linear" | "equal-power" | "cosine";
export type BakeMode = "auto" | "pre" | "post" | "head";
export type ResolvedMode = "pre" | "post" | "head";

export interface LoopSpec {
  /** Loop start, sample index (inclusive). */
  start: number;
  /** Loop end, sample index (exclusive). */
  end: number;
  /** Crossfade length in samples. */
  fadeLength: number;
  curve: FadeCurve;
  mode: BakeMode;
}

export interface BakedLoop {
  buffers: Float32Array[];
  mode: ResolvedMode;
  /** True when the crossfade sits at the head of the buffer (mode 'post'). */
  fadeAtHead: boolean;
  /**
   * Where the buffer's first sample sits after the loop start, in source samples: 0, or the
   * fade length for 'head' (its head was used up as fade-in material). Maps a loop playback
   * position p to the source: start + headSkip + p.
   */
  headSkip: number;
}

export function fadeInGain(curve: FadeCurve, t: number): number {
  switch (curve) {
    case "linear":
      return t;
    case "equal-power":
      return Math.sin((t * Math.PI) / 2);
    case "cosine":
      return (1 - Math.cos(t * Math.PI)) / 2;
  }
}

export function fadeOutGain(curve: FadeCurve, t: number): number {
  switch (curve) {
    case "linear":
      return 1 - t;
    case "equal-power":
      return Math.cos((t * Math.PI) / 2);
    case "cosine":
      return (1 + Math.cos(t * Math.PI)) / 2;
  }
}

function feasible(
  mode: ResolvedMode,
  start: number,
  end: number,
  fade: number,
  len: number
): boolean {
  switch (mode) {
    case "pre":
      return start - fade >= 0;
    case "post":
      return end + fade <= len;
    case "head":
      return true;
  }
}

/** Whether a placement has the audio it needs: Pre-roll a crossfade before S, Post-roll one
 * after E (the crossfade as loopLayout clamps it). Internal always fits. */
export function placementFits(
  mode: ResolvedMode,
  start: number,
  end: number,
  fadeLength: number,
  sourceLength: number
): boolean {
  const fade = Math.max(0, Math.min(Math.floor(fadeLength), end - start));
  return feasible(mode, start, end, fade, sourceLength);
}

/** Resolve the requested mode to a concrete placement, falling back through the auto chain. */
export function resolveMode(
  mode: BakeMode,
  start: number,
  end: number,
  fadeLength: number,
  sourceLength: number
): ResolvedMode {
  const order: ResolvedMode[] =
    mode === "auto" ? ["pre", "post", "head"] : [mode, "pre", "post", "head"];
  for (const m of order) {
    if (feasible(m, start, end, fadeLength, sourceLength)) {
      return m;
    }
  }
  return "head";
}

/** How a loop bakes: placement, the fade used, and the baked buffer's offset and length. */
export interface LoopLayout {
  mode: ResolvedMode;
  fade: number;
  /** Source samples between the loop start and the buffer's first sample (see BakedLoop). */
  headSkip: number;
  /** Length of the baked buffer. */
  length: number;
}

/** The layout bakeLoop uses for a region [start, end) of a source `sourceLength` long. */
export function loopLayout(
  start: number,
  end: number,
  fadeLength: number,
  mode: BakeMode,
  sourceLength: number
): LoopLayout {
  const loopLen = end - start;
  const F0 = Math.max(0, Math.min(Math.floor(fadeLength), loopLen));
  const resolved = resolveMode(mode, start, end, F0, sourceLength);
  // Internal crossfades take their fade-in from inside the region: at most half of it.
  const fade = resolved === "head" ? Math.min(F0, Math.floor(loopLen / 2)) : F0;
  const headSkip = resolved === "head" ? fade : 0;
  return { mode: resolved, fade, headSkip, length: loopLen - headSkip };
}

/**
 * Bake the loop into a new set of channel buffers that loop seamlessly.
 * Throws on an invalid loop region; clamps fadeLength to the loop length.
 */
export function bakeLoop(
  channels: readonly Float32Array[],
  spec: LoopSpec
): BakedLoop {
  if (channels.length === 0) {
    throw new RangeError("no channels");
  }
  const len = channels[0].length;
  const start = Math.floor(spec.start);
  const end = Math.floor(spec.end);
  if (start < 0 || end > len || end - start < 2) {
    throw new RangeError(
      `invalid loop region [${start}, ${end}) in ${len} samples`
    );
  }
  const { mode, fade: F, headSkip, length } = loopLayout(start, end, spec.fadeLength, spec.mode, len);

  const buffers = channels.map((src) => {
    const out = new Float32Array(length);
    out.set(src.subarray(start + headSkip, end));
    const n = out.length;
    for (let q = 0; q < F; q++) {
      // mid-sample t keeps the gains strictly inside (0,1) at the edges
      const t = (q + 0.5) / F;
      const g = fadeOutGain(spec.curve, t);
      const f = fadeInGain(spec.curve, t);
      if (mode === "pre") {
        out[n - F + q] = src[end - F + q] * g + src[start - F + q] * f;
      } else if (mode === "post") {
        out[q] = src[end + q] * g + src[start + q] * f;
      } else {
        out[n - F + q] = src[end - F + q] * g + src[start + q] * f;
      }
    }
    return out;
  });

  return { buffers, mode, fadeAtHead: mode === "post", headSkip };
}

export type ZeroCrossEdge = "rising" | "falling" | "any";

/**
 * Find the nearest zero crossing to `position` within `maxDeviation` samples.
 * Returns the crossing index (the first sample of the new sign), or the
 * original position clamped into range when no crossing is found.
 */
export function snapToZeroCrossing(
  channel: Float32Array,
  position: number,
  maxDeviation = 4096,
  edge: ZeroCrossEdge = "rising"
): number {
  const len = channel.length;
  const pos = Math.max(1, Math.min(Math.round(position), len - 1));
  const lo = Math.max(1, pos - maxDeviation);
  const hi = Math.min(len - 1, pos + maxDeviation);
  let best = -1;
  let bestDist = Infinity;
  for (let p = lo + 1; p <= hi; p++) {
    const a = channel[p - 1];
    const b = channel[p];
    const rising = a <= 0 && b > 0;
    const falling = a >= 0 && b < 0;
    const hit =
      edge === "any"
        ? rising || falling
        : edge === "rising"
        ? rising
        : falling;
    if (hit) {
      const d = Math.abs(p - pos);
      if (d < bestDist) {
        bestDist = d;
        best = p;
      }
    }
  }
  return best >= 0 ? best : pos;
}

export interface SeamMetrics {
  /** Absolute sample jump at the wrap boundary (0 = sample-continuous). */
  stepDelta: number;
  /** First-derivative (slope) continuity score in [0, 1]. */
  slopeContinuity: number;
  /** RMS ratio consistency across the wrap window in [0, 1]. */
  energyMatch: number;
  /** Composite seam quality in [0, 1]. */
  seamScore: number;
}

/**
 * Evaluate how smooth the baked loop's wrap-around boundary is (`out[len-1] -> out[0]`).
 */
export function evaluateBakedSeam(
  bakedChannels: readonly Float32Array[],
  sampleRate: number
): SeamMetrics {
  const ch = bakedChannels[0];
  if (!ch || ch.length < 8) {
    return { stepDelta: 0, slopeContinuity: 1, energyMatch: 1, seamScore: 1 };
  }
  const n = ch.length;
  const stepDelta = Math.abs(ch[0] - ch[n - 1]);

  const slopeTail = ch[n - 1] - ch[n - 2];
  const slopeWrap = ch[0] - ch[n - 1];
  const slopeHead = ch[1] - ch[0];
  const avgSlopeJump =
    (Math.abs(slopeWrap - slopeTail) + Math.abs(slopeHead - slopeWrap)) / 2;
  const slopeContinuity = Math.max(0, Math.min(1, 1 - avgSlopeJump * 6));

  const win = Math.min(Math.floor(n / 4), Math.max(32, Math.round(sampleRate * 0.05)));
  let rmsTail = 0;
  let rmsHead = 0;
  for (let i = 0; i < win; i++) {
    const a = ch[n - win + i];
    const b = ch[i];
    rmsTail += a * a;
    rmsHead += b * b;
  }
  rmsTail = Math.sqrt(rmsTail / Math.max(1, win));
  rmsHead = Math.sqrt(rmsHead / Math.max(1, win));
  const maxRms = Math.max(rmsTail, rmsHead, 1e-6);
  const minRms = Math.min(rmsTail, rmsHead);
  const energyMatch = maxRms < 1e-4 ? 1 : minRms / maxRms;

  const stepScore = Math.max(0, Math.min(1, 1 - stepDelta * 4));
  const seamScore = Math.max(
    0,
    Math.min(1, stepScore * 0.45 + slopeContinuity * 0.25 + energyMatch * 0.3)
  );
  return {
    stepDelta,
    slopeContinuity,
    energyMatch,
    seamScore,
  };
}
