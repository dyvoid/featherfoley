import React, { useEffect, useId, useImperativeHandle, useRef } from "react";
import { fadeInGain, fadeOutGain, type FadeCurve } from "./audio/fades";
import type { LoopResult, ResolvedMode, SplitCut, SplitSegment } from "./audio/fxClient";
import { WaveScrollbar, type WaveScrollbarHandle } from "./WaveScrollbar";

export interface LoopMarkers {
  start: number;
  end: number;
  /** Crossfade length in samples. */
  fade: number;
  /** True when the fade region sits after loop start (post-roll mode). */
  fadeAtHead: boolean;
  /** Optional custom handle labels (default 'S' and 'E'; 'IN' and 'OUT' in crop mode). */
  startLabel?: string;
  endLabel?: string;
  /** Optional boundary fade-in / fade-out lengths in samples (for Trim & Gain visualization). */
  fadeInSamples?: number;
  fadeOutSamples?: number;
  /** Curve of the fade in and out; drawn as the overlay and applied to the waveform. */
  curve?: FadeCurve;
  /** Crossfade placement as baked (an Internal loop's head is dimmed). */
  mode?: ResolvedMode;
  /** The baked crossfade (the backend's), drawn in place of the sound where it sits. */
  crossfade?: LoopResult["crossfade"] | null;
  /** Draw outside start..end as silence, the original kept as a ghost (Trim & Gain). */
  silenceOutside?: boolean;
  /** The channels already contain the fades: draw their curves, but do not apply them again. */
  fadesApplied?: boolean;
}

/** Split page: the output files, the cuts, and the piece in focus. */
export interface SplitOverlay {
  segments: SplitSegment[];
  cuts: SplitCut[];
  active: SplitSegment | null;
  /** Per file: false when it is left out of the output (dimmed like the pauses). */
  included?: boolean[];
}

export interface EditorWaveformHandle {
  resetView: () => void;
  zoomToLoop: () => void;
  zoomToSeam: () => void;
  zoomByFactor: (factor: number) => void;
  setPlayhead: (sample: number | null) => void;
}

interface EditorWaveformProps {
  channels: Float32Array[] | null;
  sampleRate: number;
  loop: LoopMarkers | null;
  activeMarker: "start" | "end";
  onLoopChange: (start: number, end: number) => void;
  onSeek: (sample: number) => void;
  onSelectMarker?: (marker: "start" | "end") => void;
  split?: SplitOverlay | null;
  /** A click on a cut line (Split page): join it, cut again, or remove a manual cut. */
  onCutClick?: (cut: SplitCut) => void;
  /** A cut line dragged to `sample` (Split page); `done` on release. */
  onCutMove?: (cut: SplitCut, sample: number, done: boolean) => void;
  /** A double-click on the Split waveform, off the cut lines: add a cut there. */
  onAddCut?: (sample: number) => void;
  /** A level the module acts at (linear, at the shown sound's scale): the Clipper's threshold, the
   * Limiter's ceiling or the Gate's threshold. Dashed lines at plus and minus it, left out where
   * they would sit on the centre line. */
  clipLevel?: number | null;
  /** The sound before the selected module, same length: drawn faintly behind the wave where
   * it reaches beyond the shown sound (the module view). */
  ghost?: Float32Array[] | null;
  /** A dynamics module's gain reduction (dB, <= 0) every `hop` samples from `offset`: a line
   * hanging from the top, or shading behind the wave (see ReductionTrace). */
  reduction?: ReductionTrace | null;
  /** The part of the file a search matched (samples, in the shown sound's frame): a band
   * behind the waveform. */
  match?: { start: number; end: number } | null;
}

export interface ReductionTrace {
  db: Float32Array;
  hop: number;
  offset: number;
  /** "line": hanging from the top edge, `rangeDb` of reduction reaching the middle of the
   * waveform. "shade": the columns behind the wave tinted, full at `rangeDb` (where a gate is
   * closed, its attack and release included). */
  style: "line" | "shade";
  rangeDb: number;
  /** Its name and scale, on a pill at the top right. */
  label: string;
}

/** Level lines closer than this to the centre line (px) are left out: they would read as it. */
const LEVEL_LINE_MIN_PX = 3;

const OVERVIEW_BUCKETS = 4096;
const MIN_VIEW_SAMPLES = 256;
const MARKER_HIT_PX = 9;
const RULER_H = 22;

const TICK_STEPS = [
  0.001, 0.002, 0.005, 0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10, 15, 30,
  60, 120, 300, 600, 1800,
];
const TICK_MIN_PX = 68;

const COLOR_VARS = {
  wave: "--accent-2-400",
  grid: "--border-subtle",
  start: "--success-500",
  end: "--danger-400",
  clip: "--danger-500",
  fade: "--accent-1-muted-bg",
  fadeLabel: "--accent-1-400",
  outsideLoop: "--scrim",
  candidate: "--accent-3-muted-bg",
  playhead: "--text-primary",
  legend: "--text-secondary",
  rulerBg: "--surface-panel",
  hover: "--border-strong",
  pillBg: "oklch(from var(--gray-950) l c h / 0.85)",
  cut: "--accent-3-400",
  /** The search match: a machine proposal, kept faint so it never competes with the edit. */
  match: "oklch(from var(--accent-3-seed) l c h / 0.05)",
  matchEdge: "--accent-3-400",
  /** Cuts placed by hand: user intent. */
  userCut: "--primary",
} as const;
// The clip threshold is processing: drawn in the fades' accent (fadeLabel).

type ColorName = keyof typeof COLOR_VARS;
type Palette = Record<ColorName, string>;

const FALLBACKS: Palette = {
  wave: "#58b5c9",
  grid: "rgba(255, 255, 255, 0.10)",
  start: "#45c486",
  end: "#eb6565",
  clip: "#e04848",
  fade: "rgba(224, 178, 82, 0.20)",
  fadeLabel: "#e6b85c",
  outsideLoop: "rgba(8, 9, 14, 0.62)",
  candidate: "rgba(226, 122, 184, 0.14)",
  playhead: "rgba(255, 255, 255, 0.92)",
  legend: "rgba(215, 222, 234, 0.78)",
  rulerBg: "rgba(20, 22, 30, 0.85)",
  hover: "rgba(255, 255, 255, 0.22)",
  pillBg: "rgba(12, 14, 20, 0.85)",
  cut: "#e27ab8",
  match: "rgba(226, 122, 184, 0.05)",
  matchEdge: "#e27ab8",
  userCut: "#7b8cff",
};

let resolvedPalette: Palette | null = null;

function resolvePalette(): Palette {
  if (resolvedPalette) {
    return resolvedPalette;
  }
  const probe = document.createElement("div");
  document.body.appendChild(probe);
  const out = { ...FALLBACKS };
  for (const name of Object.keys(COLOR_VARS) as ColorName[]) {
    const spec: string = COLOR_VARS[name];
    probe.style.color = ""; // never inherit the previous entry on a rejected value
    probe.style.color = spec.startsWith("--")
      ? `var(${spec}, ${FALLBACKS[name]})`
      : spec;
    if (!probe.style.color) {
      continue; // unsupported syntax: keep the fallback, not the inherited color
    }
    const v = getComputedStyle(probe).color;
    out[name] = v || FALLBACKS[name];
  }
  probe.remove();
  resolvedPalette = out;
  return out;
}

interface PeakCache {
  from: number;
  to: number;
  buckets: number;
  mins: Float32Array[];
  maxs: Float32Array[];
}

function fmtTick(t: number, step: number): string {
  const m = Math.floor(t / 60);
  const s = t - m * 60;
  if (m > 0) {
    if (step < 1) {
      return `${m}:${s.toFixed(2).padStart(5, "0")}`;
    }
    if (step < 60) {
      return `${m}:${s.toFixed(1).padStart(4, "0")}`;
    }
    return `${m}:${String(Math.round(s)).padStart(2, "0")}`;
  }
  if (step < 0.01) {
    return `${s.toFixed(3)}s`;
  }
  if (step < 1) {
    return `${s.toFixed(2)}s`;
  }
  if (step < 60) {
    return `${s.toFixed(1)}s`;
  }
  return `${Math.round(s)}s`;
}

/** The min and max of `ch` over `buckets` equal parts of [from, to). */
export function peaksFor(
  ch: Float32Array,
  from: number,
  to: number,
  buckets: number
): { min: Float32Array; max: Float32Array } {
  const min = new Float32Array(buckets);
  const max = new Float32Array(buckets);
  const span = to - from;
  for (let b = 0; b < buckets; b++) {
    const a = Math.max(0, from + Math.floor((b * span) / buckets));
    const c = Math.min(ch.length, from + Math.floor(((b + 1) * span) / buckets));
    let lo = Infinity;
    let hi = -Infinity;
    for (let i = a; i < c; i++) {
      const v = ch[i];
      if (v < lo) {
        lo = v;
      }
      if (v > hi) {
        hi = v;
      }
    }
    min[b] = lo === Infinity ? 0 : lo;
    max[b] = hi === -Infinity ? 0 : hi;
  }
  return { min, max };
}

/** Trace a gain curve (0 at the bottom, 1 at the top) from x0 to x1. */
function traceCurve(
  g: CanvasRenderingContext2D,
  x0: number,
  x1: number,
  h: number,
  gain: (t: number) => number
): void {
  const steps = Math.max(8, Math.min(512, Math.ceil(Math.abs(x1 - x0))));
  for (let i = 0; i <= steps; i++) {
    const t = i / steps;
    const x = x0 + t * (x1 - x0);
    const y = h - gain(t) * h;
    if (i === 0) {
      g.moveTo(x, y);
    } else {
      g.lineTo(x, y);
    }
  }
}

/**
 * Peaks of one channel as the fades and crossfade will render them, or null
 * when nothing visible changes. Fades scale each bucket by the gain at its
 * centre; the crossfade is drawn from the backend's bake.
 */
function fadedPeaks(
  ch: Float32Array,
  loop: LoopMarkers,
  peaks: PeakCache,
  ci: number
): { mins: Float32Array; maxs: Float32Array } | null {
  const { from, to, buckets } = peaks;
  const mins = peaks.mins[ci];
  const maxs = peaks.maxs[ci];
  const span = (to - from) / buckets;
  const curve = loop.curve ?? "linear";
  let outMin: Float32Array | null = null;
  let outMax: Float32Array | null = null;
  const bucketRange = (s0: number, s1: number): [number, number] => [
    Math.max(0, Math.floor((s0 - from) / span)),
    Math.min(buckets - 1, Math.floor((s1 - 1 - from) / span)),
  ];

  const scale = (s0: number, n: number, gain: (t: number) => number) => {
    if (n <= 1) {
      return;
    }
    const [b0, b1] = bucketRange(s0, s0 + n);
    for (let b = b0; b <= b1; b++) {
      const t = (from + (b + 0.5) * span - s0) / n;
      if (t < 0 || t > 1) {
        continue;
      }
      outMin ??= mins.slice();
      outMax ??= maxs.slice();
      const k = gain(t);
      outMin[b] = mins[b] * k;
      outMax[b] = maxs[b] * k;
    }
  };

  if (loop.silenceOutside) {
    const silence = (b0: number, b1: number) => {
      for (let b = b0; b <= b1; b++) {
        if (mins[b] === 0 && maxs[b] === 0) {
          continue;
        }
        outMin ??= mins.slice();
        outMax ??= maxs.slice();
        outMin[b] = 0;
        outMax[b] = 0;
      }
    };
    // A bucket is silent when its centre falls outside the region.
    silence(0, Math.min(buckets - 1, Math.ceil((loop.start - from) / span - 0.5) - 1));
    silence(Math.max(0, Math.ceil((loop.end - from) / span - 0.5)), buckets - 1);
  }

  const regionLen = loop.end - loop.start;
  if (!loop.fadesApplied) {
    scale(
      loop.start,
      Math.min(loop.fadeInSamples ?? 0, regionLen),
      (t) => fadeInGain(curve, t)
    );
    const fo = Math.min(loop.fadeOutSamples ?? 0, regionLen);
    scale(loop.end - fo, fo, (t) => fadeOutGain(curve, t));
  }

  const xf = loop.crossfade;
  const xMins = xf?.mins[ci];
  const xMaxs = xf?.maxs[ci];
  if (xf && xMins && xMaxs && xf.frames > 0) {
    // The crossfade as baked, in blocks of `block` frames from `at`; each bucket takes the
    // extremes of the blocks it covers, the sound itself outside them.
    const blockEnd = xf.at + xMins.length * xf.block;
    const [b0, b1] = bucketRange(xf.at, xf.at + xf.frames);
    for (let b = b0; b <= b1; b++) {
      const a = Math.max(0, Math.floor(from + b * span));
      const c = Math.min(ch.length, Math.floor(from + (b + 1) * span));
      let lo = Infinity;
      let hi = -Infinity;
      for (let i = a; i < c; ) {
        if (i >= xf.at && i < blockEnd) {
          const k = Math.floor((i - xf.at) / xf.block);
          lo = Math.min(lo, xMins[k]);
          hi = Math.max(hi, xMaxs[k]);
          i = xf.at + (k + 1) * xf.block;
        } else {
          lo = Math.min(lo, ch[i]);
          hi = Math.max(hi, ch[i]);
          i++;
        }
      }
      if (lo === Infinity) {
        continue;
      }
      outMin ??= mins.slice();
      outMax ??= maxs.slice();
      outMin[b] = lo;
      outMax[b] = hi;
    }
  }

  return outMin && outMax ? { mins: outMin, maxs: outMax } : null;
}

export const EditorWaveform = React.forwardRef<
  EditorWaveformHandle,
  EditorWaveformProps
>(
  (
    {
      channels,
      sampleRate,
      loop,
      activeMarker,
      onLoopChange,
      onSeek,
      onSelectMarker,
      split = null,
      onCutClick,
      onCutMove,
      onAddCut,
      clipLevel = null,
      ghost = null,
      reduction = null,
      match = null,
    },
    ref
  ) => {
    const canvasRef = useRef<HTMLCanvasElement | null>(null);
    const reductionCols = useRef<{
      db: Float32Array;
      hop: number;
      offset: number;
      start: number;
      end: number;
      w: number;
      cols: Float32Array;
    } | null>(null);

    const stateRef = useRef<{
      channels: Float32Array[];
      length: number;
      sampleRate: number;
      pad: number;
      viewStart: number;
      viewEnd: number;
      loop: LoopMarkers | null;
      split: SplitOverlay | null;
      match: { start: number; end: number } | null;
      clipLevel: number | null;
      reduction: ReductionTrace | null;
      ghost: Float32Array[] | null;
      ghostOverview: { mins: Float32Array[]; maxs: Float32Array[] } | null;
      ghostCache: PeakCache | null;
      activeMarker: "start" | "end";
      playhead: number | null;
      overview: { mins: Float32Array[]; maxs: Float32Array[] } | null;
      peakCache: PeakCache | null;
      dragging: "start" | "end" | null;
      /** A cut line held down (Split page); `moved` once it is dragged, not clicked. */
      cutDrag: { cut: SplitCut; downX: number; moved: boolean; at?: number } | null;
      panning: boolean;
      lastX: number;
      downX: number;
      hoverSample: number | null;
    }>({
      channels: [],
      length: 0,
      sampleRate: 48000,
      pad: 0,
      viewStart: 0,
      viewEnd: 1,
      loop: null,
      split: null,
      match: null,
      clipLevel: null,
      reduction: null,
      ghost: null,
      ghostOverview: null,
      ghostCache: null,
      activeMarker: "start",
      playhead: null,
      overview: null,
      peakCache: null,
      dragging: null,
      cutDrag: null,
      panning: false,
      lastX: 0,
      downX: 0,
      hoverSample: null,
    });

    const callbacksRef = useRef({
      onLoopChange,
      onSeek,
      onSelectMarker,
      onCutClick,
      onCutMove,
      onAddCut,
    });
    callbacksRef.current = {
      onLoopChange,
      onSeek,
      onSelectMarker,
      onCutClick,
      onCutMove,
      onAddCut,
    };

    const renderRef = useRef<() => void>(() => {});
    const scrollRef = useRef<WaveScrollbarHandle | null>(null);
    const setViewRef = useRef<(start: number, end: number) => void>(() => {});
    const canvasId = useId();

    useEffect(() => {
      const cv = canvasRef.current;
      if (!cv) {
        return;
      }
      const st = stateRef.current;

      const width = () => cv.clientWidth || 1;
      const height = () => cv.clientHeight || 1;
      const pxToSample = (px: number) =>
        st.viewStart + (px / width()) * (st.viewEnd - st.viewStart);
      const sampleToPx = (s: number) =>
        ((s - st.viewStart) / (st.viewEnd - st.viewStart)) * width();

      const clampView = () => {
        const lo = -st.pad;
        const hi = st.length + st.pad;
        let w = st.viewEnd - st.viewStart;
        w = Math.max(MIN_VIEW_SAMPLES, Math.min(w, hi - lo));
        if (st.viewStart < lo) {
          st.viewStart = lo;
        }
        if (st.viewStart + w > hi) {
          st.viewStart = hi - w;
        }
        if (st.viewStart < lo) {
          st.viewStart = lo;
        }
        st.viewEnd = st.viewStart + w;
      };

      /** Peaks of `chans` for the view; the ghost uses the same buckets as the wave. */
      const peaksInView = (
        chans: Float32Array[],
        overview: { mins: Float32Array[]; maxs: Float32Array[] } | null,
        c: PeakCache | null
      ): PeakCache => {
        const buckets = Math.max(64, Math.floor(width()));
        const from = Math.floor(st.viewStart);
        const to = Math.ceil(st.viewEnd);
        if (c && c.from === from && c.to === to && c.buckets === buckets) {
          return c;
        }

        const samplesPerBucket = (to - from) / buckets;
        const overviewBucket = Math.max(1, st.length / OVERVIEW_BUCKETS);
        const mins: Float32Array[] = [];
        const maxs: Float32Array[] = [];

        for (const [ci, ch] of chans.slice(0, 2).entries()) {
          if (samplesPerBucket >= overviewBucket && overview) {
            const oMin = overview.mins[ci];
            const oMax = overview.maxs[ci];
            const min = new Float32Array(buckets);
            const max = new Float32Array(buckets);
            for (let b = 0; b < buckets; b++) {
              const a = from + (b * (to - from)) / buckets;
              const d = from + ((b + 1) * (to - from)) / buckets;
              const oa = Math.max(
                0,
                Math.floor((a / st.length) * OVERVIEW_BUCKETS)
              );
              const ob = Math.min(
                OVERVIEW_BUCKETS - 1,
                Math.floor((d / st.length) * OVERVIEW_BUCKETS)
              );
              let lo = Infinity;
              let hi = -Infinity;
              for (let j = oa; j <= ob; j++) {
                if (oMin[j] < lo) {
                  lo = oMin[j];
                }
                if (oMax[j] > hi) {
                  hi = oMax[j];
                }
              }
              min[b] = lo === Infinity ? 0 : lo;
              max[b] = hi === -Infinity ? 0 : hi;
            }
            mins.push(min);
            maxs.push(max);
          } else {
            const p = peaksFor(ch, from, to, buckets);
            mins.push(p.min);
            maxs.push(p.max);
          }
        }
        return { from, to, buckets, mins, maxs };
      };
      const visiblePeaks = (): PeakCache => {
        st.peakCache = peaksInView(st.channels, st.overview, st.peakCache);
        return st.peakCache;
      };
      const ghostPeaks = (): PeakCache | null => {
        if (!st.ghost) {
          return null;
        }
        st.ghostCache = peaksInView(st.ghost, st.ghostOverview, st.ghostCache);
        return st.ghostCache;
      };

      // Recomputed only when the view or the markers change, not per playhead frame.
      let fadedCache: {
        peaks: PeakCache;
        loop: LoopMarkers | null;
        result: ({ mins: Float32Array; maxs: Float32Array } | null)[];
      } | null = null;
      const fadedFor = (peaks: PeakCache, ci: number) => {
        if (!st.loop) {
          return null;
        }
        if (!fadedCache || fadedCache.peaks !== peaks || fadedCache.loop !== st.loop) {
          fadedCache = { peaks, loop: st.loop, result: [] };
        }
        if (fadedCache.result[ci] === undefined) {
          const ch = st.channels[ci];
          fadedCache.result[ci] = ch ? fadedPeaks(ch, st.loop, peaks, ci) : null;
        }
        return fadedCache.result[ci];
      };

      const drawMarker = (
        g: CanvasRenderingContext2D,
        x: number,
        color: string,
        h: number,
        w: number,
        label: string,
        isActive: boolean
      ) => {
        const lx = Math.max(1, Math.min(x, w - 1));
        g.strokeStyle = color;
        g.lineWidth = isActive ? 2 : 1.5;
        g.beginPath();
        g.moveTo(lx, 0);
        g.lineTo(lx, h);
        g.stroke();

        // Top handle flag
        const hx = Math.max(7, Math.min(lx, w - 7));
        g.fillStyle = color;
        g.beginPath();
        g.moveTo(hx - 6, 0);
        g.lineTo(hx + 6, 0);
        g.lineTo(hx, 11);
        g.closePath();
        g.fill();

        if (isActive) {
          g.font = '600 12px "DM Mono", ui-monospace, monospace';
          const tw = g.measureText(label).width;
          const pillX = Math.max(4, Math.min(hx + 8, w - tw - 14));
          g.fillStyle = resolvePalette().pillBg;
          g.fillRect(pillX, 3, tw + 10, 18);
          g.strokeStyle = color;
          g.lineWidth = 1;
          g.strokeRect(pillX, 3, tw + 10, 18);
          g.fillStyle = color;
          g.fillText(label, pillX + 5, 16);
        }
        g.lineWidth = 1;
      };

      const renderRuler = (
        g: CanvasRenderingContext2D,
        w: number,
        wh: number,
        COLORS: Palette
      ) => {
        g.fillStyle = COLORS.rulerBg;
        g.fillRect(0, wh, w, RULER_H);

        const pxPerSec = (w * st.sampleRate) / (st.viewEnd - st.viewStart);
        let step = TICK_STEPS[TICK_STEPS.length - 1];
        for (const s of TICK_STEPS) {
          if (s * pxPerSec >= TICK_MIN_PX) {
            step = s;
            break;
          }
        }
        const t0 = Math.max(0, st.viewStart / st.sampleRate);
        const t1 = Math.min(
          st.length / st.sampleRate,
          st.viewEnd / st.sampleRate
        );

        g.strokeStyle = COLORS.grid;
        g.beginPath();
        g.moveTo(0, wh + 0.5);
        g.lineTo(w, wh + 0.5);
        const minor = step / 5;
        if (minor * pxPerSec >= 9) {
          for (
            let t = Math.ceil(t0 / minor) * minor;
            t <= t1 + 1e-9;
            t += minor
          ) {
            const x = Math.round(sampleToPx(t * st.sampleRate)) + 0.5;
            g.moveTo(x, wh);
            g.lineTo(x, wh + 4);
          }
        }
        g.stroke();

        g.beginPath();
        const labels: Array<[number, number]> = [];
        for (let t = Math.ceil(t0 / step) * step; t <= t1 + 1e-9; t += step) {
          const x = Math.round(sampleToPx(t * st.sampleRate)) + 0.5;
          g.moveTo(x, wh);
          g.lineTo(x, wh + 7);
          labels.push([x, t]);
        }
        g.stroke();

        g.fillStyle = COLORS.legend;
        g.font = '12px "DM Mono", ui-monospace, monospace';
        for (const [x, t] of labels) {
          const text = fmtTick(t, step);
          const tx = Math.min(x + 4, w - g.measureText(text).width - 3);
          g.fillText(text, Math.max(3, tx), wh + 17);
        }
      };

      const render = () => {
        const dpr = window.devicePixelRatio || 1;
        const w = width();
        const h = height();
        if (
          cv.width !== Math.round(w * dpr) ||
          cv.height !== Math.round(h * dpr)
        ) {
          cv.width = Math.round(w * dpr);
          cv.height = Math.round(h * dpr);
        }
        const g = cv.getContext("2d");
        if (!g) {
          return;
        }
        g.setTransform(dpr, 0, 0, dpr, 0, 0);
        g.clearRect(0, 0, w, h);
        scrollRef.current?.sync({
          start: st.viewStart,
          end: st.viewEnd,
          lo: -st.pad,
          hi: st.length + st.pad,
          min: MIN_VIEW_SAMPLES,
          length: st.length,
          sampleRate: st.sampleRate,
        });
        if (st.length === 0) {
          return;
        }
        const COLORS = resolvePalette();
        const wh = Math.max(10, h - RULER_H);

        // The search match, behind the waveform so it stays readable
        const matchX0 = st.match ? Math.max(0, sampleToPx(st.match.start)) : 0;
        const matchX1 = st.match ? Math.min(w, sampleToPx(st.match.end)) : 0;
        if (matchX1 > matchX0) {
          g.fillStyle = COLORS.match;
          g.fillRect(matchX0, 0, matchX1 - matchX0, wh);
        }

        // Split page: the piece in focus, behind the waveform so it stays readable
        const act = st.split?.active;
        if (act) {
          const x0 = Math.max(0, sampleToPx(act.start));
          const x1 = Math.min(w, sampleToPx(act.end));
          if (x1 > x0) {
            g.fillStyle = COLORS.candidate;
            g.fillRect(x0, 0, x1 - x0, wh);
          }
        }

        // Gain reduction: the most per pixel column, kept while the trace and the view stay (the
        // playhead redraws every frame during playback).
        const r = st.reduction;
        let cols: Float32Array | null = null;
        if (r) {
          const c = reductionCols.current;
          cols =
            c && c.db === r.db && c.hop === r.hop && c.offset === r.offset && c.start === st.viewStart && c.end === st.viewEnd && c.w === w
              ? c.cols
              : null;
          if (!cols) {
            cols = new Float32Array(Math.ceil(w)).fill(NaN);
            for (let x = 0; x < cols.length; x++) {
              const a = Math.floor((pxToSample(x) - r.offset) / r.hop);
              const b = Math.max(a + 1, Math.ceil((pxToSample(x + 1) - r.offset) / r.hop));
              if (b <= 0 || a >= r.db.length) {
                continue;
              }
              let most = 0;
              for (let i = Math.max(0, a); i < Math.min(r.db.length, b); i++) {
                if (r.db[i] < most) {
                  most = r.db[i];
                }
              }
              cols[x] = most;
            }
            reductionCols.current = { db: r.db, hop: r.hop, offset: r.offset, start: st.viewStart, end: st.viewEnd, w, cols };
          }
        }

        // Shaded reduction is processing (the fades' tint), behind the waveform so it stays
        // readable: deeper where more is taken off.
        if (r && cols && r.style === "shade") {
          g.save();
          g.fillStyle = COLORS.fade;
          for (let x = 0; x < cols.length; x++) {
            const most = cols[x];
            if (Number.isNaN(most) || most >= 0) {
              continue;
            }
            g.globalAlpha = Math.min(1, -most / r.rangeDb);
            g.fillRect(x, 0, 1, wh);
          }
          g.restore();
        }

        // Waveform — mono full height, stereo+ stacked in two halves
        const peaks = visiblePeaks();
        const nCh = peaks.mins.length;
        const rowH = wh / Math.max(1, nCh);
        for (let ci = 0; ci < nCh; ci++) {
          const midY = rowH * ci + rowH / 2;
          const amp = rowH / 2 - 4;
          const faded = fadedFor(peaks, ci);
          const mins = faded?.mins ?? peaks.mins[ci];
          const maxs = faded?.maxs ?? peaks.maxs[ci];

          // Subtle center zero-line
          g.strokeStyle = COLORS.grid;
          g.beginPath();
          g.moveTo(0, midY);
          g.lineTo(w, midY);
          g.stroke();

          // Channel divider for stereo
          if (ci > 0) {
            g.strokeStyle = COLORS.grid;
            g.beginPath();
            g.moveTo(0, rowH * ci);
            g.lineTo(w, rowH * ci);
            g.stroke();
          }

          // Where fades change the sound, the original stays as a faint ghost
          if (faded) {
            g.save();
            g.globalAlpha = 0.22;
            g.strokeStyle = COLORS.wave;
            g.beginPath();
            const oMins = peaks.mins[ci];
            const oMaxs = peaks.maxs[ci];
            for (let x = 0; x < peaks.buckets; x++) {
              if (oMins[x] === mins[x] && oMaxs[x] === maxs[x]) {
                continue;
              }
              const y0 = midY - Math.min(1, oMaxs[x]) * amp;
              const y1 = midY - Math.max(-1, oMins[x]) * amp;
              g.moveTo(x + 0.5, y0);
              g.lineTo(x + 0.5, Math.max(y0 + 0.5, y1));
            }
            g.stroke();
            g.restore();
          }

          // The module view: the selected module's input, faint and behind the wave, so it
          // shows where the module took something away (clipped peaks, fades, a cut).
          const gPeaks = ghostPeaks();
          if (gPeaks && gPeaks.mins[ci]) {
            const gMins = gPeaks.mins[ci];
            const gMaxs = gPeaks.maxs[ci];
            g.save();
            g.globalAlpha = 0.24;
            g.strokeStyle = COLORS.wave;
            g.beginPath();
            for (let x = 0; x < gPeaks.buckets; x++) {
              if (gMaxs[x] <= maxs[x] && gMins[x] >= mins[x]) {
                continue;
              }
              const y0 = midY - Math.min(1, gMaxs[x]) * amp;
              const y1 = midY - Math.max(-1, gMins[x]) * amp;
              g.moveTo(x + 0.5, y0);
              g.lineTo(x + 0.5, Math.max(y0 + 0.5, y1));
            }
            g.stroke();
            g.restore();
          }

          // Over full scale (gain past 0 dBFS) draws flat at the lane edge,
          // as the file will clip, with the clipped columns marked.
          g.strokeStyle = COLORS.wave;
          g.beginPath();
          for (let x = 0; x < peaks.buckets; x++) {
            const y0 = midY - Math.min(1, maxs[x]) * amp;
            const y1 = midY - Math.max(-1, mins[x]) * amp;
            g.moveTo(x + 0.5, y0);
            g.lineTo(x + 0.5, Math.max(y0 + 0.5, y1));
          }
          g.stroke();

          if (st.clipLevel !== null && st.clipLevel < 1 && st.clipLevel * amp >= LEVEL_LINE_MIN_PX) {
            g.save();
            g.strokeStyle = COLORS.fadeLabel;
            g.globalAlpha = 0.8;
            g.setLineDash([5, 4]);
            g.beginPath();
            for (const y of [midY - st.clipLevel * amp, midY + st.clipLevel * amp]) {
              g.moveTo(0, Math.round(y) + 0.5);
              g.lineTo(w, Math.round(y) + 0.5);
            }
            g.stroke();
            g.restore();
          }

          g.fillStyle = COLORS.clip;
          for (let x = 0; x < peaks.buckets; x++) {
            if (maxs[x] > 1) {
              g.fillRect(x, midY - amp - 2, 1, 3);
            }
            if (mins[x] < -1) {
              g.fillRect(x, midY + amp - 1, 1, 3);
            }
          }
        }

        if (r && cols) {
          // Gain reduction is processing: the fades' accent, a line hanging from the top edge.
          g.save();
          if (r.style === "line") {
            const scale = wh / 2 / r.rangeDb;
            g.strokeStyle = COLORS.fadeLabel;
            g.lineWidth = 1.5;
            g.beginPath();
            let started = false;
            for (let x = 0; x < cols.length; x++) {
              const most = cols[x];
              if (Number.isNaN(most)) {
                started = false;
                continue;
              }
              const y = 1 + Math.min(r.rangeDb, -most) * scale;
              if (started) {
                g.lineTo(x + 0.5, y);
              } else {
                g.moveTo(x + 0.5, y);
                started = true;
              }
            }
            g.stroke();
          }
          // Its name and scale, on a pill at the top right so the line can pass under it.
          g.font = '500 12px "Geist", ui-sans-serif, system-ui, sans-serif';
          const label = r.label;
          const tw = g.measureText(label).width;
          const lx = w - tw - 48; // clear of an OUT marker at the end
          g.fillStyle = COLORS.pillBg;
          g.fillRect(lx - 6, 8, tw + 12, 20);
          g.fillStyle = COLORS.fadeLabel;
          g.fillText(label, lx, 22);
          g.restore();
        }

        // The match's edge along the bottom and its name, over the waveform.
        if (matchX1 > matchX0) {
          g.save();
          g.fillStyle = COLORS.matchEdge;
          g.globalAlpha = 0.35;
          g.fillRect(matchX0, wh - 1, matchX1 - matchX0, 1);
          g.globalAlpha = 0.7;
          g.font = '500 12px "Geist", ui-sans-serif, system-ui, sans-serif';
          const label = "Search match";
          const tw = g.measureText(label).width;
          if (matchX1 - matchX0 > tw + 16) {
            const lx = matchX0 + 6;
            g.fillStyle = COLORS.pillBg;
            g.fillRect(lx - 4, wh - 26, tw + 8, 18);
            g.fillStyle = COLORS.matchEdge;
            g.fillText(label, lx, wh - 13);
          }
          g.restore();
        }

        if (st.split) {
          // Outside every file is left out of the output: dim it (a pause between joined pieces is in).
          g.fillStyle = COLORS.outsideLoop;
          let prev = 0;
          for (const seg of [...st.split.segments, { start: st.length, end: st.length }]) {
            const x0 = Math.max(0, sampleToPx(prev));
            const x1 = Math.min(w, sampleToPx(seg.start));
            if (x1 > x0) {
              g.fillRect(x0, 0, x1 - x0, wh);
            }
            prev = Math.max(prev, seg.end);
          }
          // Files left out of the output are dimmed the same way.
          st.split.segments.forEach((seg, i) => {
            if (st.split?.included?.[i] === false) {
              const x0 = Math.max(0, sampleToPx(seg.start));
              const x1 = Math.min(w, sampleToPx(seg.end));
              if (x1 > x0) {
                g.fillRect(x0, 0, x1 - x0, wh);
              }
            }
          });
          for (const c of st.split.cuts) {
            const x = Math.round(sampleToPx(c.at)) + 0.5;
            if (x < 0 || x > w) {
              continue;
            }
            g.save();
            const color = c.id !== undefined ? COLORS.userCut : COLORS.cut;
            g.strokeStyle = color;
            if (c.state === "cut" || c.state === "manual") {
              g.lineWidth = 1.5;
            } else {
              g.globalAlpha = 0.45;
              g.setLineDash(c.state === "joined" ? [6, 4] : [2, 4]);
            }
            g.beginPath();
            g.moveTo(x, 0);
            g.lineTo(x, wh);
            g.stroke();
            if (c.state === "cut" || c.state === "manual") {
              g.fillStyle = color;
              g.beginPath();
              g.moveTo(x - 5, 0);
              g.lineTo(x + 5, 0);
              g.lineTo(x, 9);
              g.closePath();
              g.fill();
            }
            g.restore();
          }
        }

        if (st.loop) {
          const sPx = sampleToPx(st.loop.start);
          const ePx = sampleToPx(st.loop.end);
          const fx0 = st.loop.fadeAtHead
            ? sPx
            : sampleToPx(st.loop.end - st.loop.fade);
          const fx1 = st.loop.fadeAtHead
            ? sampleToPx(st.loop.start + st.loop.fade)
            : ePx;

          // Dim outside the loop
          g.fillStyle = COLORS.outsideLoop;
          if (sPx > 0) {
            g.fillRect(0, 0, Math.min(w, sPx), wh);
          }
          if (ePx < w) {
            g.fillRect(Math.max(0, ePx), 0, Math.max(0, w - Math.max(0, ePx)), wh);
          }
          // An Internal loop's head is fade-in material for its tail, not part of the loop.
          if (st.loop.mode === "head" && st.loop.fade > 0) {
            const hx = Math.min(w, sampleToPx(st.loop.start + st.loop.fade));
            if (hx > Math.max(0, sPx)) {
              g.fillRect(Math.max(0, sPx), 0, hx - Math.max(0, sPx), wh);
            }
          }

          // Crossfade zone: no gain lines, as the blend differs per frequency (ADR 0041)
          if (st.loop.fade > 0 && fx1 > fx0) {
            const cfx0 = Math.max(0, fx0);
            const cfx1 = Math.min(w, fx1);
            if (cfx1 > cfx0) {
              g.fillStyle = COLORS.fade;
              g.fillRect(cfx0, 0, cfx1 - cfx0, wh);

              if (cfx1 - cfx0 > 72) {
                g.fillStyle = COLORS.fadeLabel;
                g.font = '500 12px "Geist", ui-sans-serif, system-ui, sans-serif';
                g.fillText("Crossfade", Math.max(6, fx0 + 6), wh - 8);
              }
            }
          }

          // Optional boundary Fade-In and Fade-Out visualization (Trim & Gain mode)
          if (st.loop.fadeInSamples && st.loop.fadeInSamples > 0) {
            const fiEndPx = Math.min(
              ePx,
              sampleToPx(st.loop.start + st.loop.fadeInSamples)
            );
            if (fiEndPx > sPx + 2) {
              g.save();
              g.fillStyle = COLORS.fade;
              g.fillRect(
                Math.max(0, sPx),
                0,
                Math.min(w, fiEndPx) - Math.max(0, sPx),
                wh
              );
              g.strokeStyle = COLORS.fadeLabel;
              g.globalAlpha = 0.65;
              g.beginPath();
              const fiCurve = st.loop.curve ?? "linear";
              traceCurve(
                g,
                sPx,
                sampleToPx(Math.min(st.loop.end, st.loop.start + st.loop.fadeInSamples)),
                wh,
                (t) => fadeInGain(fiCurve, t)
              );
              g.stroke();
              g.restore();
            }
          }

          if (st.loop.fadeOutSamples && st.loop.fadeOutSamples > 0) {
            const foStartPx = Math.max(
              sPx,
              sampleToPx(st.loop.end - st.loop.fadeOutSamples)
            );
            if (ePx > foStartPx + 2) {
              g.save();
              g.fillStyle = COLORS.fade;
              g.fillRect(
                Math.max(0, foStartPx),
                0,
                Math.min(w, ePx) - Math.max(0, foStartPx),
                wh
              );
              g.strokeStyle = COLORS.fadeLabel;
              g.globalAlpha = 0.65;
              g.beginPath();
              const foCurve = st.loop.curve ?? "linear";
              traceCurve(
                g,
                sampleToPx(Math.max(st.loop.start, st.loop.end - st.loop.fadeOutSamples)),
                ePx,
                wh,
                (t) => fadeOutGain(foCurve, t)
              );
              g.stroke();
              g.restore();
            }
          }

          drawMarker(
            g,
            sPx,
            COLORS.start,
            wh,
            w,
            st.loop.startLabel || "S",
            st.activeMarker === "start"
          );
          drawMarker(
            g,
            ePx,
            COLORS.end,
            wh,
            w,
            st.loop.endLabel || "E",
            st.activeMarker === "end"
          );
        }

        // Hover hairline
        if (st.hoverSample !== null && !st.dragging && !st.panning) {
          const hx = sampleToPx(st.hoverSample);
          if (hx >= 0 && hx <= w) {
            g.strokeStyle = COLORS.hover;
            g.beginPath();
            g.moveTo(hx, 0);
            g.lineTo(hx, wh);
            g.stroke();
          }
        }

        // Playhead
        if (st.playhead !== null) {
          const x = sampleToPx(st.playhead);
          if (x >= 0 && x <= w) {
            g.strokeStyle = COLORS.playhead;
            g.lineWidth = 1.5;
            g.beginPath();
            g.moveTo(x, 0);
            g.lineTo(x, h);
            g.stroke();
            g.lineWidth = 1;
          }
        }

        renderRuler(g, w, wh, COLORS);
      };

      renderRef.current = render;
      setViewRef.current = (start, end) => {
        st.viewStart = start;
        st.viewEnd = end;
        clampView();
        render();
      };

      const markerAt = (px: number): "start" | "end" | null => {
        if (!st.loop) {
          return null;
        }
        const sPx = sampleToPx(st.loop.start);
        const ePx = sampleToPx(st.loop.end);
        const ds = Math.abs(px - sPx);
        const de = Math.abs(px - ePx);
        if (ds <= MARKER_HIT_PX && ds <= de) {
          return "start";
        }
        if (de <= MARKER_HIT_PX) {
          return "end";
        }
        return null;
      };

      /** The cut line under `px` that can be toggled (not one merged for length). */
      const cutAt = (px: number): SplitCut | null => {
        if (!st.split) {
          return null;
        }
        let best: SplitCut | null = null;
        let bestD = MARKER_HIT_PX + 1;
        for (const c of st.split.cuts) {
          const d = Math.abs(px - sampleToPx(c.at));
          if (c.state !== "merged" && d < bestD) {
            best = c;
            bestD = d;
          }
        }
        return best;
      };

      const onPointerDown = (e: PointerEvent) => {
        if (e.button !== 0 || st.length === 0) {
          return;
        }
        try {
          cv.setPointerCapture(e.pointerId);
        } catch {
          // ignore
        }
        const cut = cutAt(e.offsetX);
        if (cut) {
          // A click joins or removes it; a drag moves it (decided on release).
          st.cutDrag = { cut, downX: e.offsetX, moved: false };
          return;
        }
        const hit = markerAt(e.offsetX);
        if (hit) {
          st.dragging = hit;
          st.activeMarker = hit;
          callbacksRef.current.onSelectMarker?.(hit);
          render();
        } else {
          st.panning = true;
          st.lastX = e.offsetX;
          st.downX = e.offsetX;
        }
      };

      const onPointerMove = (e: PointerEvent) => {
        const s = pxToSample(e.offsetX);
        st.hoverSample = s;
        const cd = st.cutDrag;
        if (cd) {
          if (!cd.moved && Math.abs(e.offsetX - cd.downX) >= 4) {
            cd.moved = true;
          }
          if (cd.moved) {
            cv.style.cursor = "ew-resize";
            const at = Math.max(1, Math.min(st.length - 1, Math.round(s)));
            cd.at = at;
            callbacksRef.current.onCutMove?.(cd.cut, at, false);
          }
          render();
          return;
        }
        if (st.dragging && st.loop) {
          cv.style.cursor = "ew-resize";
          const samp = Math.round(s);
          let { start, end } = st.loop;
          if (st.dragging === "start") {
            start = Math.max(0, Math.min(samp, end - 2));
          } else {
            end = Math.max(start + 2, Math.min(samp, st.length));
          }
          st.loop = { ...st.loop, start, end };
          callbacksRef.current.onLoopChange(start, end);
          render();
        } else if (st.panning) {
          const dx = e.offsetX - st.lastX;
          st.lastX = e.offsetX;
          const perPx = (st.viewEnd - st.viewStart) / width();
          st.viewStart -= dx * perPx;
          st.viewEnd -= dx * perPx;
          clampView();
          cv.style.cursor = "grabbing";
          render();
        } else {
          if (cutAt(e.offsetX)) {
            cv.style.cursor = "ew-resize";
          } else if (markerAt(e.offsetX)) {
            cv.style.cursor = "ew-resize";
          } else {
            cv.style.cursor = "crosshair";
          }
          render();
        }
      };

      const endDrag = () => {
        st.dragging = null;
        st.panning = false;
        st.cutDrag = null;
      };

      /** A cancelled drag (e.g. the pointer was taken away) ends a moved cut where it was. */
      const onPointerCancel = () => {
        const cd = st.cutDrag;
        if (cd?.moved && cd.at !== undefined) {
          callbacksRef.current.onCutMove?.(cd.cut, cd.at, true);
        }
        endDrag();
        render();
      };

      const onPointerUp = (e: PointerEvent) => {
        const cd = st.cutDrag;
        if (cd) {
          if (cd.moved) {
            const at = Math.max(1, Math.min(st.length - 1, Math.round(pxToSample(e.offsetX))));
            callbacksRef.current.onCutMove?.(cd.cut, at, true);
          } else {
            callbacksRef.current.onCutClick?.(cd.cut);
          }
          endDrag();
          render();
          return;
        }
        if (st.panning && Math.abs(e.offsetX - st.downX) < 4) {
          callbacksRef.current.onSeek(pxToSample(st.downX));
        }
        endDrag();
        render();
      };

      const onPointerLeave = () => {
        st.hoverSample = null;
        render();
      };

      const onWheel = (e: WheelEvent) => {
        e.preventDefault();
        if (st.length === 0) {
          return;
        }
        if (e.shiftKey) {
          const perPx = (st.viewEnd - st.viewStart) / width();
          const d = (e.deltaY + e.deltaX) * perPx;
          st.viewStart += d;
          st.viewEnd += d;
          clampView();
        } else {
          const anchor = pxToSample(e.offsetX);
          const factor = Math.exp(e.deltaY * 0.0015);
          const w0 = st.viewEnd - st.viewStart;
          const w1 = Math.max(
            MIN_VIEW_SAMPLES,
            Math.min(w0 * factor, st.length + 2 * st.pad)
          );
          const frac = (anchor - st.viewStart) / w0;
          st.viewStart = anchor - frac * w1;
          st.viewEnd = st.viewStart + w1;
          clampView();
        }
        render();
      };

      const onDblClick = (e: MouseEvent) => {
        // On the Split page a double-click adds a cut (Fit resets the zoom there).
        if (st.split && callbacksRef.current.onAddCut) {
          if (!cutAt(e.offsetX)) {
            const at = Math.round(pxToSample(e.offsetX));
            if (at > 0 && at < st.length) {
              callbacksRef.current.onAddCut(at);
            }
          }
          return;
        }
        st.viewStart = -st.pad;
        st.viewEnd = st.length + st.pad;
        render();
      };

      cv.addEventListener("pointerdown", onPointerDown);
      cv.addEventListener("pointermove", onPointerMove);
      cv.addEventListener("pointerup", onPointerUp);
      cv.addEventListener("pointercancel", onPointerCancel);
      cv.addEventListener("pointerleave", onPointerLeave);
      cv.addEventListener("wheel", onWheel, { passive: false });
      cv.addEventListener("dblclick", onDblClick);

      const ro = new ResizeObserver(() => render());
      ro.observe(cv);

      return () => {
        cv.removeEventListener("pointerdown", onPointerDown);
        cv.removeEventListener("pointermove", onPointerMove);
        cv.removeEventListener("pointerup", onPointerUp);
        cv.removeEventListener("pointercancel", endDrag);
        cv.removeEventListener("pointerleave", onPointerLeave);
        cv.removeEventListener("wheel", onWheel);
        cv.removeEventListener("dblclick", onDblClick);
        ro.disconnect();
      };
    }, []);

    // Update audio channels when source or processed channels change
    const prevLengthRef = useRef<number>(0);
    useEffect(() => {
      const st = stateRef.current;
      const chs = channels || [];
      const newLen = chs[0]?.length ?? 0;
      const isNewFile = newLen !== prevLengthRef.current || st.sampleRate !== sampleRate;
      prevLengthRef.current = newLen;

      st.channels = chs;
      st.sampleRate = sampleRate;
      st.length = newLen;
      st.pad = newLen * 0.02;
      if (isNewFile) {
        st.viewStart = -st.pad;
        st.viewEnd = newLen + st.pad;
        st.playhead = null;
      }
      st.overview = null;
      st.peakCache = null;

      if (newLen > 0) {
        const mins: Float32Array[] = [];
        const maxs: Float32Array[] = [];
        for (const ch of chs.slice(0, 2)) {
          const p = peaksFor(ch, 0, newLen, OVERVIEW_BUCKETS);
          mins.push(p.min);
          maxs.push(p.max);
        }
        st.overview = { mins, maxs };
      }
      renderRef.current();
    }, [channels, sampleRate]);

    useEffect(() => {
      const st = stateRef.current;
      st.clipLevel = clipLevel;
      st.ghost = ghost && ghost[0]?.length === st.length ? ghost : null;
      st.ghostCache = null;
      st.ghostOverview = null;
      if (st.ghost) {
        const mins: Float32Array[] = [];
        const maxs: Float32Array[] = [];
        for (const ch of st.ghost.slice(0, 2)) {
          const p = peaksFor(ch, 0, st.length, OVERVIEW_BUCKETS);
          mins.push(p.min);
          maxs.push(p.max);
        }
        st.ghostOverview = { mins, maxs };
      }
      renderRef.current();
    }, [clipLevel, ghost, channels]);

    useEffect(() => {
      // Its own effect: a knob step on a dynamics module only redraws.
      stateRef.current.reduction = reduction;
      renderRef.current();
    }, [reduction]);

    useEffect(() => {
      const st = stateRef.current;
      st.loop = loop;
      st.split = split;
      st.match = match;
      st.activeMarker = activeMarker;
      renderRef.current();
    }, [loop, split, match, activeMarker]);

    useImperativeHandle(
      ref,
      () => ({
        resetView: () => {
          const st = stateRef.current;
          st.viewStart = -st.pad;
          st.viewEnd = st.length + st.pad;
          renderRef.current();
        },
        zoomToLoop: () => {
          const st = stateRef.current;
          if (!st.loop || st.length === 0) {
            return;
          }
          const span = Math.max(MIN_VIEW_SAMPLES, st.loop.end - st.loop.start);
          const margin = span * 0.08;
          st.viewStart = Math.max(-st.pad, st.loop.start - margin);
          st.viewEnd = Math.min(st.length + st.pad, st.loop.end + margin);
          renderRef.current();
        },
        zoomToSeam: () => {
          const st = stateRef.current;
          if (!st.loop || st.length === 0) {
            return;
          }
          const windowSamples = Math.max(
            MIN_VIEW_SAMPLES,
            Math.max(st.loop.fade * 3, Math.round(st.sampleRate * 0.4))
          );
          const center = st.loop.fadeAtHead ? st.loop.start : st.loop.end;
          st.viewStart = Math.max(-st.pad, center - windowSamples);
          st.viewEnd = Math.min(st.length + st.pad, center + windowSamples);
          renderRef.current();
        },
        zoomByFactor: (factor: number) => {
          const st = stateRef.current;
          if (st.length === 0) {
            return;
          }
          const mid = (st.viewStart + st.viewEnd) / 2;
          const w0 = st.viewEnd - st.viewStart;
          const w1 = Math.max(
            MIN_VIEW_SAMPLES,
            Math.min(w0 * factor, st.length + 2 * st.pad)
          );
          st.viewStart = Math.max(-st.pad, mid - w1 / 2);
          st.viewEnd = Math.min(st.length + st.pad, st.viewStart + w1);
          renderRef.current();
        },
        setPlayhead: (sample: number | null) => {
          const st = stateRef.current;
          if (st.playhead !== sample) {
            st.playhead = sample;
            renderRef.current();
          }
        },
      }),
      []
    );

    return (
      <div className="sfx-wave">
        <div className="sfx-wave-view">
          <canvas
            ref={canvasRef}
            id={canvasId}
            className="sfx-editor-wave-canvas"
            data-ghost={ghost ? "true" : undefined}
            data-clip-level={clipLevel ?? undefined}
            data-reduction={reduction ? "true" : undefined}
            role="img"
            aria-label="Audio editor waveform. Click to seek, scroll to zoom, drag to pan, drag green S and red E markers to adjust loop points."
          />
        </div>
        <WaveScrollbar
          ref={scrollRef}
          controls={canvasId}
          onView={(start, end) => setViewRef.current(start, end)}
        />
      </div>
    );
  }
);
EditorWaveform.displayName = "EditorWaveform";
