import React, { useEffect, useRef, useState } from "react";
import { fetchPeaks } from "../api";
import { matchRegion } from "../matchRegion";
import {
  drawMiniWave,
  miniWaveBarCount,
  sampleBars,
  type MiniWaveColors,
} from "./miniWaveformDraw";
import type { MiniWaveWorkerIn } from "./miniWaveformWorker";

export const MINI_WAVE_OVERSCAN_PX = 320;

interface MiniWaveformProps {
  fileId: string;
  durationS: number;
  bestOffsetS: number;
  bestEndS: number;
  /** The best window is a real audio match; otherwise no match region is drawn. */
  hasMatch: boolean;
  currentTimeS: number | null;
  isPlaying: boolean;
  onSeek: (timeS: number) => void;
  height?: number;
}

const peaksCache = new Map<string, number[]>();
const peakVersions = new Map<string, number>();
// A stable id per peaks array: the worker's bar cache is keyed on it, so new data of the same
// length can never be mistaken for the old.
const peaksIds = new WeakMap<number[], number>();
let nextPeaksId = 1;
function peaksIdOf(peaks: number[]): number {
  let id = peaksIds.get(peaks);
  if (id === undefined) {
    id = nextPeaksId++;
    peaksIds.set(peaks, id);
  }
  return id;
}
const invalidationListeners = new Map<string, Set<() => void>>();
const PEAKS_CACHE_MAX = 1500;

export function invalidatePeaks(fileId: string): void {
  peaksCache.delete(fileId);
  peakVersions.set(fileId, (peakVersions.get(fileId) ?? 0) + 1);
  invalidationListeners.get(fileId)?.forEach((fn) => fn());
}

function cachePeaks(fileId: string, peaks: number[]): void {
  if (peaksCache.size >= PEAKS_CACHE_MAX) {
    const oldest = peaksCache.keys().next().value;
    if (oldest !== undefined) {
      peaksCache.delete(oldest);
    }
  }
  peaksCache.set(fileId, peaks);
}

function resolveTokenColor(varName: string, fallback: string): string {
  const probe = document.createElement("div");
  probe.style.color = `var(${varName}, ${fallback})`;
  document.body.appendChild(probe);
  const val = getComputedStyle(probe).color;
  probe.remove();
  return val || fallback;
}

let waveColors: MiniWaveColors | null = null;

/** Token colours resolved once per page load and shared by every row (worker-safe). */
function getWaveColors(): MiniWaveColors {
  if (!waveColors) {
    waveColors = {
      waveColor: resolveTokenColor("--gray-500", "oklch(52% 0.015 260)"),
      progressColor: resolveTokenColor("--primary-400", "oklch(62% 0.14 275)"),
      regionColor: resolveTokenColor(
        "--accent-3-muted-bg",
        "oklch(64% 0.17 345 / 0.16)"
      ),
      matchColor: resolveTokenColor("--accent-3-400", "oklch(74% 0.14 345)"),
    };
  }
  return waveColors;
}

// Shared observers: one IntersectionObserver and one ResizeObserver for the entire list.
const visibilityCallbacks = new WeakMap<Element, (visible: boolean) => void>();
let sharedIO: IntersectionObserver | null = null;

function observeVisibility(
  el: Element,
  cb: (visible: boolean) => void
): () => void {
  if (typeof IntersectionObserver === "undefined") {
    cb(true);
    return () => {};
  }
  if (!sharedIO) {
    sharedIO = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          visibilityCallbacks.get(entry.target)?.(entry.isIntersecting);
        }
      },
      { rootMargin: `${MINI_WAVE_OVERSCAN_PX}px 0px` }
    );
  }
  visibilityCallbacks.set(el, cb);
  sharedIO.observe(el);
  return () => {
    visibilityCallbacks.delete(el);
    sharedIO?.unobserve(el);
  };
}

const widthCallbacks = new WeakMap<Element, (width: number) => void>();
let sharedRO: ResizeObserver | null = null;

function observeWidth(el: Element, cb: (width: number) => void): () => void {
  if (typeof ResizeObserver === "undefined") {
    return () => {};
  }
  if (!sharedRO) {
    sharedRO = new ResizeObserver((entries) => {
      for (const entry of entries) {
        const w = Math.round(entry.contentRect.width);
        if (w > 0) {
          widthCallbacks.get(entry.target)?.(w);
        }
      }
    });
  }
  widthCallbacks.set(el, cb);
  sharedRO.observe(el);
  return () => {
    widthCallbacks.delete(el);
    sharedRO?.unobserve(el);
  };
}

// Shared OffscreenCanvas worker + React StrictMode-safe transfer tracking.
let sharedWorker: Worker | null = null;
let workerFailed = false;
const workerFailListeners = new Set<() => void>();

function failWorker(): void {
  if (workerFailed) {
    return;
  }
  workerFailed = true;
  sharedWorker?.terminate();
  sharedWorker = null;
  workerFailListeners.forEach((fn) => fn());
}
let nextCanvasId = 1;
const canvasIds = new WeakMap<HTMLCanvasElement, number>();
const pendingDispose = new Map<number, number>();

function canUseOffscreenWorker(): boolean {
  return (
    !workerFailed &&
    typeof Worker !== "undefined" &&
    typeof HTMLCanvasElement !== "undefined" &&
    typeof HTMLCanvasElement.prototype.transferControlToOffscreen === "function"
  );
}

function getMiniWaveWorker(): Worker | null {
  if (!canUseOffscreenWorker()) {
    return null;
  }
  if (!sharedWorker) {
    try {
      sharedWorker = new Worker(
        new URL("./miniWaveformWorker.ts", import.meta.url),
        { type: "module" }
      );
      sharedWorker.onerror = failWorker;
    } catch {
      failWorker();
      return null;
    }
  }
  return sharedWorker;
}

function postWorker(msg: MiniWaveWorkerIn, transfer?: Transferable[]): void {
  const w = getMiniWaveWorker();
  if (!w) {
    return;
  }
  if (transfer && transfer.length > 0) {
    w.postMessage(msg, transfer);
  } else {
    w.postMessage(msg);
  }
}

export const MiniWaveform: React.FC<MiniWaveformProps> = ({
  fileId,
  durationS,
  bestOffsetS,
  bestEndS,
  hasMatch,
  currentTimeS,
  isPlaying,
  onSeek,
  height = 36,
}) => {
  const wrapRef = useRef<HTMLDivElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const cursorRef = useRef<HTMLSpanElement | null>(null);
  const timePillRef = useRef<HTMLSpanElement | null>(null);
  const [peaks, setPeaks] = useState<number[]>(() => peaksCache.get(fileId) || []);
  const [hasLoadedOnce, setHasLoadedOnce] = useState<boolean>(() =>
    peaksCache.has(fileId)
  );
  const [onScreen, setOnScreen] = useState(true);
  const [reloadToken, setReloadToken] = useState(0);
  const [canvasWidth, setCanvasWidth] = useState<number>(320);
  // A canvas handed to the worker can never be drawn on the page again, so when the worker
  // dies we mount a fresh <canvas> (new key) and draw it on the main thread.
  const [canvasGen, setCanvasGen] = useState(0);

  const isScrubbingRef = useRef<boolean>(false);
  const hoverRatioRef = useRef<number | null>(null);
  const scrubRafRef = useRef<number>(0);
  const workerIdRef = useRef<number | null>(null);
  const sentPeaksKeyRef = useRef<string>("");
  const releasedRef = useRef(false);
  const fallbackCacheRef = useRef<{
    key: string;
    count: number;
    bars: Float32Array;
  } | null>(null);

  useEffect(() => {
    let listeners = invalidationListeners.get(fileId);
    if (!listeners) {
      listeners = new Set();
      invalidationListeners.set(fileId, listeners);
    }
    const onInvalidate = () => {
      sentPeaksKeyRef.current = "";
      fallbackCacheRef.current = null;
      setReloadToken((n) => n + 1);
    };
    listeners.add(onInvalidate);
    return () => {
      listeners!.delete(onInvalidate);
      if (listeners!.size === 0) {
        invalidationListeners.delete(fileId);
      }
    };
  }, [fileId]);

  useEffect(() => {
    setPeaks(peaksCache.get(fileId) || []);
    // Never lowered here: after an invalidation a visible row must refetch, and the shared
    // visibility observer will not report it again.
    setHasLoadedOnce((prev) => prev || peaksCache.has(fileId));
    sentPeaksKeyRef.current = "";
  }, [fileId, reloadToken]);

  useEffect(() => {
    const el = wrapRef.current;
    if (!el) {
      return;
    }
    const unsubVis = observeVisibility(el, (visible) => {
      setOnScreen(visible);
      if (visible) {
        setHasLoadedOnce(true);
      }
    });
    const unsubWidth = observeWidth(el, (w) => {
      setCanvasWidth(w);
    });
    return () => {
      unsubVis();
      unsubWidth();
    };
  }, []);

  useEffect(() => {
    if (!hasLoadedOnce) {
      return;
    }
    const cached = peaksCache.get(fileId);
    if (cached) {
      setPeaks(cached);
      return;
    }
    const controller = new AbortController();
    const ver = peakVersions.get(fileId) ?? 0;
    fetchPeaks(fileId, controller.signal)
      .then((p) => {
        if (
          !controller.signal.aborted &&
          (peakVersions.get(fileId) ?? 0) === ver &&
          p.length > 0
        ) {
          cachePeaks(fileId, p);
          setPeaks(p);
        }
      })
      .catch(() => {});
    return () => {
      controller.abort();
    };
  }, [fileId, hasLoadedOnce, reloadToken]);

  useEffect(() => {
    const onFail = () => {
      workerIdRef.current = null;
      fallbackCacheRef.current = null;
      setCanvasGen((n) => n + 1);
    };
    workerFailListeners.add(onFail);
    return () => {
      workerFailListeners.delete(onFail);
    };
  }, []);

  // Register OffscreenCanvas once per <canvas> element (StrictMode-safe).
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas || !getMiniWaveWorker()) {
      return;
    }
    let id = canvasIds.get(canvas);
    if (id !== undefined) {
      const timer = pendingDispose.get(id);
      if (timer !== undefined) {
        window.clearTimeout(timer);
        pendingDispose.delete(id);
      }
    } else {
      id = nextCanvasId++;
      try {
        const offscreen = canvas.transferControlToOffscreen();
        canvasIds.set(canvas, id);
        postWorker({ type: "register", id, canvas: offscreen }, [offscreen]);
      } catch {
        failWorker();
        return;
      }
    }
    workerIdRef.current = id;

    return () => {
      const disposeId = workerIdRef.current;
      workerIdRef.current = null;
      if (disposeId !== null) {
        const timer = window.setTimeout(() => {
          pendingDispose.delete(disposeId);
          postWorker({ type: "dispose", id: disposeId });
        }, 50);
        pendingDispose.set(disposeId, timer);
      }
    };
  }, [canvasGen]);

  // Draw waveform bars via OffscreenCanvas worker (or fallback main-thread 2D canvas).
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) {
      return;
    }
    const workerId = workerIdRef.current;
    // Handed to the worker but the worker is gone: wait for the fresh canvas (see canvasGen).
    if (workerId === null && canvasIds.has(canvas)) {
      return;
    }

    if (!onScreen) {
      if (workerId !== null && getMiniWaveWorker()) {
        if (!releasedRef.current) {
          releasedRef.current = true;
          postWorker({ type: "release", id: workerId });
        }
      } else {
        canvas.width = 0;
        canvas.height = 0;
      }
      return;
    }

    releasedRef.current = false;
    const dpr = window.devicePixelRatio || 1;
    const width = canvasWidth || wrapRef.current?.clientWidth || 320;
    const h = height;
    const colors = getWaveColors();
    const safeDur = Math.max(0.01, durationS);
    const hasSubWindow =
      matchRegion({
        duration_s: durationS,
        best_offset_s: bestOffsetS,
        best_end_s: bestEndS,
        has_match: hasMatch,
      }) !== null;
    const markerStartRatio = Math.min(1, Math.max(0, bestOffsetS / safeDur));
    const markerEndRatio = Math.min(
      1,
      Math.max(markerStartRatio, bestEndS / safeDur)
    );
    const playRatio =
      currentTimeS !== null
        ? Math.min(1, Math.max(0, currentTimeS / safeDur))
        : -1;
    const peaksKey = `${fileId}:${peaksIdOf(peaks)}`;

    if (workerId !== null && getMiniWaveWorker()) {
      const needsPeaks = sentPeaksKeyRef.current !== peaksKey;
      const peakArray = needsPeaks ? new Float32Array(peaks) : null;
      sentPeaksKeyRef.current = peaksKey;
      postWorker(
        {
          type: "draw",
          id: workerId,
          width,
          height: h,
          dpr,
          peaks: peakArray,
          peaksKey,
          hasSubWindow,
          markerStartRatio,
          markerEndRatio,
          playRatio,
          colors,
        },
        peakArray ? [peakArray.buffer] : undefined
      );
      return;
    }

    // Fallback: the same drawing routine on the page's own 2D canvas.
    const ctx = canvas.getContext("2d");
    if (!ctx) {
      return;
    }
    const rw = Math.max(1, Math.round(width * dpr));
    const rh = Math.max(1, Math.round(h * dpr));
    if (canvas.width !== rw || canvas.height !== rh) {
      canvas.width = rw;
      canvas.height = rh;
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const barCount = miniWaveBarCount(width);
    let fc = fallbackCacheRef.current;
    if (!fc || fc.key !== peaksKey || fc.count !== barCount) {
      fc = { key: peaksKey, count: barCount, bars: sampleBars(peaks, barCount) };
      fallbackCacheRef.current = fc;
    }
    drawMiniWave(
      ctx,
      {
        width,
        height: h,
        hasSubWindow,
        markerStartRatio,
        markerEndRatio,
        playRatio,
        colors,
      },
      fc.bars
    );
  }, [
    fileId,
    peaks,
    durationS,
    bestOffsetS,
    bestEndS,
    hasMatch,
    currentTimeS,
    canvasWidth,
    height,
    onScreen,
    canvasGen,
  ]);

  useEffect(() => {
    return () => {
      if (scrubRafRef.current) {
        window.cancelAnimationFrame(scrubRafRef.current);
      }
    };
  }, []);

  const updateScrubOverlay = () => {
    scrubRafRef.current = 0;
    const ratio = hoverRatioRef.current;
    const cursor = cursorRef.current;
    const pill = timePillRef.current;
    const wrap = wrapRef.current;
    if (!cursor || !pill || !wrap) {
      return;
    }
    if (ratio === null) {
      cursor.style.opacity = "0";
      cursor.dataset.scrubbing = "false";
      pill.style.opacity = "0";
      return;
    }
    const w = wrap.clientWidth || canvasWidth || 320;
    const x = Math.min(Math.max(0, ratio * w), Math.max(0, w - 1));
    cursor.style.transform = `translate3d(${x.toFixed(1)}px, 0, 0)`;
    cursor.style.opacity = "1";
    cursor.dataset.scrubbing = isScrubbingRef.current ? "true" : "false";

    const t = ratio * Math.max(0.01, durationS);
    pill.textContent = `${t.toFixed(2)}s`;
    const pw = pill.offsetWidth || 46;
    const px = Math.min(Math.max(4, x - pw * 0.5), Math.max(4, w - pw - 4));
    pill.style.transform = `translate3d(${px.toFixed(1)}px, 0, 0)`;
    pill.style.opacity = "1";
  };

  const scheduleScrubOverlay = () => {
    if (!scrubRafRef.current) {
      scrubRafRef.current = window.requestAnimationFrame(updateScrubOverlay);
    }
  };

  const ratioFromClientX = (
    el: HTMLCanvasElement,
    clientX: number
  ): number => {
    const rect = el.getBoundingClientRect();
    return Math.min(1, Math.max(0, (clientX - rect.left) / Math.max(1, rect.width)));
  };

  const handlePointerDown = (e: React.PointerEvent<HTMLCanvasElement>) => {
    if (e.button !== 0) {
      return;
    }
    e.preventDefault();
    e.stopPropagation();
    isScrubbingRef.current = true;
    try {
      e.currentTarget.setPointerCapture(e.pointerId);
    } catch {
      // ignore
    }
    const ratio = ratioFromClientX(e.currentTarget, e.clientX);
    hoverRatioRef.current = ratio;
    scheduleScrubOverlay();
    onSeek(ratio * Math.max(0.01, durationS));
  };

  const handlePointerMove = (e: React.PointerEvent<HTMLCanvasElement>) => {
    const ratio = ratioFromClientX(e.currentTarget, e.clientX);
    hoverRatioRef.current = ratio;
    scheduleScrubOverlay();
    if (isScrubbingRef.current) {
      onSeek(ratio * Math.max(0.01, durationS));
    }
  };

  const handlePointerUp = (e: React.PointerEvent<HTMLCanvasElement>) => {
    if (isScrubbingRef.current) {
      isScrubbingRef.current = false;
      scheduleScrubOverlay();
      try {
        e.currentTarget.releasePointerCapture(e.pointerId);
      } catch {
        // ignore
      }
    }
  };

  const safeDur = Math.max(0.01, durationS);
  const region = matchRegion({
    duration_s: durationS,
    best_offset_s: bestOffsetS,
    best_end_s: bestEndS,
    has_match: hasMatch,
  });
  const playX =
    currentTimeS !== null
      ? Math.min(
          Math.max(0, canvasWidth - 1.5),
          Math.max(0, (currentTimeS / safeDur) * canvasWidth)
        )
      : null;

  return (
    <div
      ref={wrapRef}
      className="sfx-mini-wave-wrap"
      style={{ height }}
    >
      <canvas
        key={canvasGen}
        ref={canvasRef}
        aria-label="Waveform preview. Click and drag to seek."
        onClick={(e) => e.stopPropagation()}
        onMouseDown={(e) => e.preventDefault()}
        onPointerDown={handlePointerDown}
        onPointerMove={handlePointerMove}
        onPointerUp={handlePointerUp}
        onPointerCancel={handlePointerUp}
        onPointerLeave={() => {
          isScrubbingRef.current = false;
          hoverRatioRef.current = null;
          scheduleScrubOverlay();
        }}
        className="sfx-mini-wave-canvas"
      />
      {playX !== null && (
        <span
          className={`sfx-mini-wave-playhead${isPlaying ? " is-playing" : ""}`}
          style={{ transform: `translate3d(${playX.toFixed(1)}px, 0, 0)` }}
          aria-hidden="true"
        />
      )}
      <span
        ref={cursorRef}
        className="sfx-mini-wave-cursor"
        aria-hidden="true"
      />
      <span
        ref={timePillRef}
        className="sfx-mini-wave-time ds-tnum"
        aria-hidden="true"
      />
      {region !== null && region.startS > 0.5 && (
        <span className="sfx-mini-wave-match-badge ds-tnum">
          @{region.startS.toFixed(1)}s
        </span>
      )}
    </div>
  );
};
