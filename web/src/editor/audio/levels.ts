/** Peak and RMS metering of rendered audio, and silence detection for Trim silence. */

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

/**
 * Scan the source audio from both ends to detect leading and trailing silence
 * below `thresholdDbfs` (default -50 dBFS), leaving a small natural safety pad.
 */
export function detectSilenceTrimMs(
  channels: readonly Float32Array[],
  sampleRate: number,
  thresholdDbfs = -50
): { trimStartMs: number; trimEndMs: number } {
  const len = channels[0]?.length ?? 0;
  if (len < 16 || channels.length === 0) {
    return { trimStartMs: 0, trimEndMs: 0 };
  }
  const thresh = Math.pow(10, thresholdDbfs / 20);
  const padSamples = Math.round(sampleRate * 0.006); // 6ms pre/post pad so onset isn't clipped

  let firstActive = 0;
  outerStart: for (let i = 0; i < len; i++) {
    for (let c = 0; c < channels.length; c++) {
      if (Math.abs(channels[c][i]) >= thresh) {
        firstActive = Math.max(0, i - padSamples);
        break outerStart;
      }
    }
  }

  let lastActive = len;
  outerEnd: for (let i = len - 1; i >= firstActive; i--) {
    for (let c = 0; c < channels.length; c++) {
      if (Math.abs(channels[c][i]) >= thresh) {
        lastActive = Math.min(len, i + 1 + padSamples);
        break outerEnd;
      }
    }
  }

  if (lastActive - firstActive < Math.round(sampleRate * 0.02)) {
    return { trimStartMs: 0, trimEndMs: 0 };
  }

  return {
    trimStartMs: Math.round((firstActive / sampleRate) * 1000),
    trimEndMs: Math.round(((len - lastActive) / sampleRate) * 1000),
  };
}
