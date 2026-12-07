import React, { useCallback, useEffect, useRef } from "react";

interface SeamScopeProps {
  /** Channel 0 on both sides of the baked loop's wrap, as the backend sends it
   * (backend/fx/loop.py seam_view): its last frames, then its first, equally many. */
  seam: { tail: Float32Array; head: Float32Array } | null;
  hasCrossfade: boolean;
}

const tokenColorCache = new Map<string, string>();

export function readTokenColor(varName: string, fallback: string): string {
  const key = `${varName}\0${fallback}`;
  const cached = tokenColorCache.get(key);
  if (cached !== undefined) {
    return cached;
  }
  const probe = document.createElement("div");
  document.body.appendChild(probe);
  probe.style.color = `var(${varName}, ${fallback})`;
  const c = getComputedStyle(probe).color || fallback;
  probe.remove();
  tokenColorCache.set(key, c);
  return c;
}

/**
 * Oscilloscope across the baked loop's wrap: the left half shows its last frames, the right
 * half its first, with the center hairline at the wrap (E -> S).
 */
export const SeamScope: React.FC<SeamScopeProps> = ({ seam, hasCrossfade }) => {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);

  const draw = useCallback(() => {
    const cv = canvasRef.current;
    if (!cv) {
      return;
    }
    const g = cv.getContext("2d");
    if (!g) {
      return;
    }

    const dpr = window.devicePixelRatio || 1;
    const w = cv.clientWidth || 260;
    const h = cv.clientHeight || 84;
    const rw = Math.round(w * dpr);
    const rh = Math.round(h * dpr);
    if (cv.width !== rw || cv.height !== rh) {
      cv.width = rw;
      cv.height = rh;
    }
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.clearRect(0, 0, w, h);

    const gridColor = readTokenColor(
      "--border-subtle",
      "rgba(255, 255, 255, 0.1)"
    );
    const tailColor = readTokenColor("--danger-400", "#eb6565");
    const headColor = readTokenColor("--success-500", "#45c486");
    const seamColor = readTokenColor("--accent-1-400", "#e6b85c");

    const midY = h / 2;
    const midX = w / 2;

    // Zero line and center wrap hairline
    g.strokeStyle = gridColor;
    g.lineWidth = 1;
    g.beginPath();
    g.moveTo(0, midY);
    g.lineTo(w, midY);
    g.stroke();

    g.save();
    g.strokeStyle = seamColor;
    g.globalAlpha = 0.65;
    g.setLineDash([2, 2]);
    g.beginPath();
    g.moveTo(midX, 0);
    g.lineTo(midX, h);
    g.stroke();
    g.restore();

    const tail = seam?.tail;
    const head = seam?.head;
    if (!tail || !head || tail.length === 0 || head.length === 0) {
      return;
    }
    let peak = 0.05;
    for (let i = 0; i < tail.length; i++) {
      peak = Math.max(peak, Math.abs(tail[i]), Math.abs(head[i] ?? 0));
    }
    const amp = (h / 2 - 6) / peak;

    // Left half: loop tail approaching the wrap
    g.strokeStyle = tailColor;
    g.lineWidth = 1.5;
    g.beginPath();
    for (let px = 0; px <= midX; px++) {
      const t = px / Math.max(1, midX);
      const idx = Math.min(tail.length - 1, Math.floor(t * (tail.length - 1)));
      const y = midY - tail[idx] * amp;
      if (px === 0) {
        g.moveTo(px, y);
      } else {
        g.lineTo(px, y);
      }
    }
    g.stroke();

    // Right half: loop head leaving the wrap
    g.strokeStyle = headColor;
    g.lineWidth = 1.5;
    g.beginPath();
    for (let px = midX; px <= w; px++) {
      const t = (px - midX) / Math.max(1, w - midX);
      const idx = Math.min(head.length - 1, Math.floor(t * (head.length - 1)));
      const y = midY - head[idx] * amp;
      if (px === midX) {
        g.moveTo(px, y);
      } else {
        g.lineTo(px, y);
      }
    }
    g.stroke();

    // Labels
    // Labels sit on a backing so the trace never overprints them.
    g.font = '500 12px "Geist", ui-sans-serif, system-ui, sans-serif';
    const labelBg = readTokenColor("--surface-sunken", "#0b0f17");
    const label = (text: string, x: number, baseline: number, color: string) => {
      const tw = g.measureText(text).width;
      g.globalAlpha = 0.85;
      g.fillStyle = labelBg;
      g.fillRect(x - 3, baseline - 12, tw + 6, 16);
      g.globalAlpha = 1;
      g.fillStyle = color;
      g.fillText(text, x, baseline);
    };
    label("Tail", 6, 15, tailColor);
    label("Head", w - g.measureText("Head").width - 6, 15, headColor);
    if (hasCrossfade) {
      label("Seam", midX + 4, h - 6, seamColor);
    }
  }, [seam, hasCrossfade]);

  const drawRef = useRef(draw);
  drawRef.current = draw;

  useEffect(() => {
    draw();
  }, [draw]);

  useEffect(() => {
    const cv = canvasRef.current;
    if (!cv) {
      return;
    }
    const ro = new ResizeObserver(() => drawRef.current());
    ro.observe(cv);
    return () => ro.disconnect();
  }, []);

  return (
    <canvas
      ref={canvasRef}
      className="sfx-seam-scope-canvas"
      aria-label="Loop seam phase and continuity oscilloscope"
    />
  );
};

interface VariationWaveCardCanvasProps {
  peaks: ArrayLike<number>;
  pitchCurve: ArrayLike<number>;
  volumeCurve: ArrayLike<number>;
  isActive: boolean;
  playheadRatio?: number | null;
}

export const VariationWaveCardCanvas: React.FC<
  VariationWaveCardCanvasProps
> = ({ peaks, pitchCurve, volumeCurve, isActive, playheadRatio = null }) => {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);

  const draw = useCallback(() => {
    const cv = canvasRef.current;
    if (!cv) {
      return;
    }
    const g = cv.getContext("2d");
    if (!g) {
      return;
    }
    const dpr = window.devicePixelRatio || 1;
    const w = cv.clientWidth || 180;
    const h = cv.clientHeight || 42;
    const rw = Math.round(w * dpr);
    const rh = Math.round(h * dpr);
    if (cv.width !== rw || cv.height !== rh) {
      cv.width = rw;
      cv.height = rh;
    }
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.clearRect(0, 0, w, h);

    const waveColor = readTokenColor(
      isActive ? "--primary-400" : "--gray-500",
      isActive ? "#7a86f5" : "#6c7385"
    );
    const pitchColor = readTokenColor("--accent-1-400", "#e6b85c");
    const volColor = readTokenColor("--accent-2-400", "#58b5c9");
    const playheadColor = readTokenColor(
      "--text-primary",
      "rgba(255, 255, 255, 0.95)"
    );

    const midY = h / 2;
    const bins = peaks.length;
    if (bins === 0) {
      return;
    }

    // Draw mirrored waveform bars
    const step = w / bins;
    const barW = Math.max(1.2, step - 1);
    g.fillStyle = waveColor;
    for (let i = 0; i < bins; i++) {
      const amp = Math.max(0.05, peaks[i]);
      const bh = amp * (h - 6);
      g.fillRect(i * step, midY - bh / 2, barW, bh);
    }

    // Draw Volume modulation spline
    if (volumeCurve.length > 1) {
      g.strokeStyle = volColor;
      g.lineWidth = 1.1;
      g.globalAlpha = 0.65;
      g.beginPath();
      for (let i = 0; i < volumeCurve.length; i++) {
        const x = (i / (volumeCurve.length - 1)) * w;
        const y = midY - volumeCurve[i] * (h * 0.38);
        if (i === 0) {
          g.moveTo(x, y);
        } else {
          g.lineTo(x, y);
        }
      }
      g.stroke();
    }

    // Draw Pitch modulation spline
    if (pitchCurve.length > 1) {
      g.strokeStyle = pitchColor;
      g.lineWidth = 1.4;
      g.globalAlpha = 0.9;
      g.beginPath();
      for (let i = 0; i < pitchCurve.length; i++) {
        const x = (i / (pitchCurve.length - 1)) * w;
        const y = midY - pitchCurve[i] * (h * 0.4);
        if (i === 0) {
          g.moveTo(x, y);
        } else {
          g.lineTo(x, y);
        }
      }
      g.stroke();
    }
    g.globalAlpha = 1;

    // Non-interactive mini playhead
    if (playheadRatio !== null && playheadRatio >= 0 && playheadRatio <= 1) {
      const px = Math.max(0.75, Math.min(w - 0.75, playheadRatio * w));
      g.strokeStyle = playheadColor;
      g.lineWidth = 1.5;
      g.beginPath();
      g.moveTo(px, 0);
      g.lineTo(px, h);
      g.stroke();
      g.lineWidth = 1;
    }
  }, [peaks, pitchCurve, volumeCurve, isActive, playheadRatio]);

  const drawRef = useRef(draw);
  drawRef.current = draw;

  useEffect(() => {
    draw();
  }, [draw]);

  useEffect(() => {
    const cv = canvasRef.current;
    if (!cv) {
      return;
    }
    const ro = new ResizeObserver(() => drawRef.current());
    ro.observe(cv);
    return () => ro.disconnect();
  }, []);

  return (
    <canvas
      ref={canvasRef}
      className="sfx-var-wave-canvas"
      aria-label="Variation waveform and modulation spline preview"
    />
  );
};
