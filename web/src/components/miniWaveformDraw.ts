/**
 * The one drawing routine for library/inspector mini waveforms. It runs in the OffscreenCanvas
 * worker (`miniWaveformWorker.ts`) and, where that is unavailable, on the main thread
 * (`MiniWaveform.tsx`), so both draw identical pixels. No DOM or worker globals here.
 */

export const MINI_WAVE_BAR_WIDTH = 2;
export const MINI_WAVE_BAR_GAP = 1;

export interface MiniWaveColors {
  waveColor: string;
  progressColor: string;
  regionColor: string;
  matchColor: string;
}

export interface MiniWaveDrawParams {
  width: number;
  height: number;
  hasSubWindow: boolean;
  markerStartRatio: number;
  markerEndRatio: number;
  /** Played fraction 0..1, or a negative number when nothing is playing. */
  playRatio: number;
  colors: MiniWaveColors;
}

/** Either a 2D context on the page or in the worker. */
export type MiniWaveContext = CanvasRenderingContext2D | OffscreenCanvasRenderingContext2D;

export function miniWaveBarCount(width: number): number {
  return Math.max(16, Math.floor(width / (MINI_WAVE_BAR_WIDTH + MINI_WAVE_BAR_GAP)));
}

/** Resample peaks to `barCount` bars, normalised to the loudest peak. */
export function sampleBars(
  peaks: ArrayLike<number> | null,
  barCount: number
): Float32Array {
  const bars = new Float32Array(barCount);
  const n = peaks?.length ?? 0;
  if (!peaks || n === 0 || barCount <= 0) {
    return bars;
  }
  let maxPeak = 0;
  for (let i = 0; i < n; i++) {
    if (peaks[i] > maxPeak) {
      maxPeak = peaks[i];
    }
  }
  const normScale = maxPeak > 0.001 ? 1 / maxPeak : 1;
  for (let i = 0; i < barCount; i++) {
    const pos = (i / Math.max(1, barCount - 1)) * (n - 1);
    const idx0 = Math.floor(pos);
    const idx1 = Math.min(n - 1, idx0 + 1);
    const frac = pos - idx0;
    const v = (peaks[idx0] * (1 - frac) + peaks[idx1] * frac) * normScale;
    bars[i] = Math.min(1, Math.max(0, v));
  }
  return bars;
}

/** Paint the match region and the bars. The caller sizes the canvas and sets the DPR transform. */
export function drawMiniWave(
  ctx: MiniWaveContext,
  p: MiniWaveDrawParams,
  bars: Float32Array
): void {
  const { width, height, hasSubWindow, markerStartRatio, markerEndRatio, playRatio, colors } = p;
  ctx.clearRect(0, 0, width, height);

  if (hasSubWindow) {
    const rx = markerStartRatio * width;
    const rwMatch = Math.max(3, (markerEndRatio - markerStartRatio) * width);
    ctx.save();
    ctx.fillStyle = colors.regionColor;
    ctx.fillRect(rx, 2, rwMatch, height - 4);
    ctx.globalAlpha = 0.5;
    ctx.fillStyle = colors.matchColor;
    ctx.fillRect(rx, height - 1.5, rwMatch, 1.5);
    ctx.restore();
  }

  const step = MINI_WAVE_BAR_WIDTH + MINI_WAVE_BAR_GAP;
  const barCount = bars.length;
  const midY = height / 2;
  const maxBarHeight = height - 4;
  for (let i = 0; i < barCount; i++) {
    const barRatio = i / Math.max(1, barCount - 1);
    const amp = bars[i] || 0;
    const barH = amp < 0.015 ? 1.5 : Math.max(2, amp * maxBarHeight);
    if (playRatio >= 0 && barRatio <= playRatio) {
      ctx.fillStyle = colors.progressColor;
    } else if (hasSubWindow && barRatio >= markerStartRatio && barRatio <= markerEndRatio) {
      ctx.fillStyle = colors.matchColor;
    } else {
      ctx.fillStyle = colors.waveColor;
    }
    ctx.fillRect(i * step, midY - barH / 2, MINI_WAVE_BAR_WIDTH, barH);
  }
}
