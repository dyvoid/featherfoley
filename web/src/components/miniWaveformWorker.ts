/**
 * OffscreenCanvas Web Worker for Library & Inspector MiniWaveform rendering.
 *
 * Keeps peak resampling and drawing off the main thread, caches the resampled bars per
 * peaksKey + barCount, and avoids reallocating the canvas backing store when the size has not
 * changed. The drawing itself is `miniWaveformDraw.ts`, shared with the main-thread fallback.
 * Import types only from this file: loading it outside a worker would take over `onmessage`.
 */
import {
  drawMiniWave,
  miniWaveBarCount,
  sampleBars,
  type MiniWaveColors,
} from "./miniWaveformDraw";

export type MiniWaveWorkerIn =
  | { type: "register"; id: number; canvas: OffscreenCanvas }
  | {
      type: "draw";
      id: number;
      width: number;
      height: number;
      dpr: number;
      peaks: Float32Array | null;
      peaksKey: string;
      hasSubWindow: boolean;
      markerStartRatio: number;
      markerEndRatio: number;
      playRatio: number;
      colors: MiniWaveColors;
    }
  | { type: "release"; id: number }
  | { type: "dispose"; id: number };

interface CanvasEntry {
  canvas: OffscreenCanvas;
  ctx: OffscreenCanvasRenderingContext2D | null;
  lastW: number;
  lastH: number;
  peaks: Float32Array | null;
  cachedKey: string;
  cachedCount: number;
  cachedBars: Float32Array | null;
}

const entries = new Map<number, CanvasEntry>();

function drawEntry(
  entry: CanvasEntry,
  msg: Extract<MiniWaveWorkerIn, { type: "draw" }>
): void {
  const ctx = entry.ctx;
  if (!ctx) {
    return;
  }
  const { width, height, dpr, peaks, peaksKey } = msg;
  const rw = Math.max(1, Math.round(width * dpr));
  const rh = Math.max(1, Math.round(height * dpr));
  if (entry.lastW !== rw || entry.lastH !== rh) {
    entry.canvas.width = rw;
    entry.canvas.height = rh;
    entry.lastW = rw;
    entry.lastH = rh;
  }
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

  if (peaks !== null) {
    entry.peaks = peaks;
  }
  const barCount = miniWaveBarCount(width);
  if (!entry.cachedBars || entry.cachedKey !== peaksKey || entry.cachedCount !== barCount) {
    entry.cachedBars = sampleBars(entry.peaks, barCount);
    entry.cachedKey = peaksKey;
    entry.cachedCount = barCount;
  }
  drawMiniWave(ctx, msg, entry.cachedBars);
}

const workerScope = self as unknown as {
  onmessage: ((e: MessageEvent<MiniWaveWorkerIn>) => void) | null;
};

workerScope.onmessage = (e: MessageEvent<MiniWaveWorkerIn>) => {
  const msg = e.data;
  if (msg.type === "register") {
    entries.set(msg.id, {
      canvas: msg.canvas,
      ctx: msg.canvas.getContext("2d"),
      lastW: -1,
      lastH: -1,
      peaks: null,
      cachedKey: "",
      cachedCount: 0,
      cachedBars: null,
    });
    return;
  }
  const entry = entries.get(msg.id);
  if (!entry) {
    return;
  }
  if (msg.type === "draw") {
    drawEntry(entry, msg);
  } else if (msg.type === "release") {
    if (entry.lastW !== 0 || entry.lastH !== 0) {
      entry.canvas.width = 0;
      entry.canvas.height = 0;
      entry.lastW = 0;
      entry.lastH = 0;
    }
  } else if (msg.type === "dispose") {
    entry.peaks = null;
    entry.cachedBars = null;
    entries.delete(msg.id);
  }
};
