/** Peak and RMS metering of rendered audio. */

export interface SignalStats {
  peakDbfs: number;
  rmsDbfs: number;
  crestDb: number;
}

export function measureSignalStats(
  channels: readonly Float32Array[],
  startSample = 0,
  endSample?: number
): SignalStats {
  const nCh = channels.length;
  const len = channels[0]?.length ?? 0;
  const s0 = Math.max(0, Math.min(Math.floor(startSample), len));
  const s1 = Math.max(s0, Math.min(Math.floor(endSample ?? len), len));
  const count = s1 - s0;
  if (nCh === 0 || count <= 0) {
    return { peakDbfs: -120, rmsDbfs: -120, crestDb: 0 };
  }
  let peak = 0;
  let sumSq = 0;
  for (const ch of channels) {
    for (let i = s0; i < s1; i++) {
      const v = ch[i];
      const a = Math.abs(v);
      if (a > peak) {
        peak = a;
      }
      sumSq += v * v;
    }
  }
  const rms = Math.sqrt(sumSq / (count * nCh));
  const peakDbfs = peak > 1e-6 ? 20 * Math.log10(peak) : -120;
  const rmsDbfs = rms > 1e-6 ? 20 * Math.log10(rms) : -120;
  const crestDb = Math.max(0, peakDbfs - rmsDbfs);
  return { peakDbfs, rmsDbfs, crestDb };
}
