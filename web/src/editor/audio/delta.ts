/**
 * A module's delta: what it removes (or, with the polarity flipped, adds), sample by sample,
 * from the module view's stages. Both are the same length and aligned (modules compensate their
 * own latency), so no alignment is done here. Monitoring only: never saved, exported or baked.
 *
 * The output stage is after the module's Mix (ADR 0031) and its output gain (ADR 0045):
 * out = outputGain * ((1 - mix) * input + mix * wet). The output gain is undone first; what is
 * left is the blend, where wet carries the module's fixed gain (a compressor's makeup, a limiter's drive), which the
 * backend reports as `delta_gain_db`. The delta takes both back out (ADR 0034):
 *
 *   delta = mix * input - (out / outputGain - (1 - mix) * input) / gain
 *
 * so a sound the module leaves alone gives silence at any Mix and output gain, Mix 0 gives silence, and the
 * delta shrinks with the Mix as the module's share of the result does. With mix 1 and no gain it
 * is input minus output.
 */
export function deltaOf(
  input: readonly Float32Array[],
  out: readonly Float32Array[],
  mix = 1,
  gainDb = 0,
  outputGainDb = 0
): Float32Array[] {
  const m = Math.min(1, Math.max(0, mix));
  const undo = 10 ** (-gainDb / 20);
  const undoOutput = 10 ** (-outputGainDb / 20);
  const channels = Math.min(input.length, out.length);
  const delta: Float32Array[] = [];
  for (let c = 0; c < channels; c++) {
    const a = input[c];
    const b = out[c];
    const n = Math.min(a.length, b.length);
    const d = new Float32Array(n);
    for (let i = 0; i < n; i++) {
      d[i] = m * a[i] - (b[i] * undoOutput - (1 - m) * a[i]) * undo;
    }
    delta.push(d);
  }
  return delta;
}

/** A time-reversed copy of each channel. */
export function reversedCopy(channels: readonly Float32Array[]): Float32Array[] {
  return channels.map((ch) => ch.slice().reverse());
}
