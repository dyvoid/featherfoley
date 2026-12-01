/**
 * Trim & Gain settings as the edit page holds them, and silence detection for Trim silence.
 * The Studio maps them to backend modules (fxChain.ts); nothing here processes audio.
 */

import { FadeCurve } from "./loopdsp";

/** Soft clip: the most peak reduction offered (dB). */
export const CLIP_MAX_REDUCTION_DB = 12;

export interface ShaperSpec {
  /** Crop / trim start offset from the beginning of the source file (ms). */
  trimStartMs: number;
  /** Crop / trim amount removed from the end of the source file (ms). */
  trimEndMs: number;
  /** Output gain in dB (-24 to +24); not used while normalizing. */
  gainDb: number;
  /** Soft clip: dB shaved off the peak (0 = off, up to 12). */
  clipReductionDb: number;
  /** Soft clip knee, 0 = hard to 1 = soft. */
  clipKnee: number;
  /** 4x oversampled clipping; off is a fast draft that aliases. */
  clipOversample: boolean;
  /** Target peak normalization in dBFS (null = off, e.g. -1.0 dBFS). */
  normalizePeakDbfs: number | null;
  /** Fade-in at start of cropped region in milliseconds. */
  fadeInMs: number;
  /** Fade-out at end of cropped region in milliseconds. */
  fadeOutMs: number;
  fadeCurve: FadeCurve;
  reverse: boolean;
  dcOffsetRemove: boolean;
}

export const DEFAULT_SHAPER_SPEC: ShaperSpec = {
  trimStartMs: 0,
  trimEndMs: 0,
  gainDb: 0,
  clipReductionDb: 0,
  clipKnee: 0.5,
  clipOversample: true,
  normalizePeakDbfs: null,
  fadeInMs: 0,
  fadeOutMs: 0,
  fadeCurve: "cosine",
  reverse: false,
  dcOffsetRemove: false,
};

/** The trim markers moved off the file's ends. */
export function isTrimmed(shaper: ShaperSpec): boolean {
  return shaper.trimStartMs > 0 || shaper.trimEndMs > 0;
}

/** Any Trim & Gain setting other than the trim (which lives on the waveform) does something. */
export function isShaperActive(shaper: ShaperSpec): boolean {
  return (
    Math.abs(shaper.gainDb) > 0.01 ||
    shaper.clipReductionDb > 0.01 ||
    shaper.normalizePeakDbfs !== null ||
    shaper.fadeInMs > 0 ||
    shaper.fadeOutMs > 0 ||
    shaper.reverse ||
    shaper.dcOffsetRemove
  );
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
