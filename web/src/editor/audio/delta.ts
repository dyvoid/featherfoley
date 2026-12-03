/**
 * A module's delta: its input minus its output, sample by sample (what the module removes, or
 * with the polarity flipped, what it adds). Both come from the module view's stages, which are
 * the same length and aligned (modules compensate their own latency), so no alignment is done
 * here. Monitoring only: never saved, exported or baked.
 */
export function deltaOf(input: readonly Float32Array[], out: readonly Float32Array[]): Float32Array[] {
  const channels = Math.min(input.length, out.length);
  const delta: Float32Array[] = [];
  for (let c = 0; c < channels; c++) {
    const a = input[c];
    const b = out[c];
    const n = Math.min(a.length, b.length);
    const d = new Float32Array(n);
    for (let i = 0; i < n; i++) {
      d[i] = a[i] - b[i];
    }
    delta.push(d);
  }
  return delta;
}

/** A time-reversed copy of each channel. */
export function reversedCopy(channels: readonly Float32Array[]): Float32Array[] {
  return channels.map((ch) => ch.slice().reverse());
}
