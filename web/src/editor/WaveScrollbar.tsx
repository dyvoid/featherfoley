import React, { useImperativeHandle, useRef } from "react";

/** The waveform's view, in samples: `lo..hi` is full view, `length` the sound itself. */
export interface WaveView {
  start: number;
  end: number;
  lo: number;
  hi: number;
  /** The narrowest view the zoom allows. */
  min: number;
  length: number;
  sampleRate: number;
}

export interface WaveScrollbarHandle {
  /** Show `view`; cheap to call on every redraw. */
  sync: (view: WaveView) => void;
}

type Part = "start" | "pan" | "end";

/** The thumb never gets narrower than this, so both edges and the middle stay grabbable. */
const MIN_THUMB_PX = 40;
/** An arrow key moves by this part of the view (Shift: a tenth of it); PageUp/Down by ten. */
const KEY_STEP = 0.1;

const clamp = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(v, hi));

/** The view after moving `part` by `delta` samples from `from`: the thumb keeps its span, an
 * edge leaves the other edge where it is. */
function moved(from: WaveView, part: Part, delta: number): [number, number] {
  const { start, end, lo, hi, min } = from;
  if (part === "start") {
    return [clamp(start + delta, lo, end - min), end];
  }
  if (part === "end") {
    return [start, clamp(end + delta, start + min, hi)];
  }
  const s = clamp(start + delta, lo, hi - (end - start));
  return [s, s + (end - start)];
}

/**
 * The scrollbar under the zoomed waveform: its thumb is the visible range. Drag the thumb to
 * pan, drag an edge to zoom, click the track to move by one view. Hidden at full view, where
 * it keeps its room so the waveform never changes height.
 */
export const WaveScrollbar = React.forwardRef<
  WaveScrollbarHandle,
  { controls: string; onView: (start: number, end: number) => void }
>(({ controls, onView }, ref) => {
  const barRef = useRef<HTMLDivElement | null>(null);
  const thumbRef = useRef<HTMLDivElement | null>(null);
  const viewRef = useRef<WaveView | null>(null);
  const drawnRef = useRef("");
  const dragRef = useRef<{ part: Part; x: number; from: WaveView; perPx: number } | null>(null);

  /** Where the thumb sits, in pixels of a track `track` wide. */
  const thumbBox = (v: WaveView, track: number) => {
    const total = v.hi - v.lo;
    const span = Math.min(v.end - v.start, total);
    const width = clamp((span / total) * track, Math.min(MIN_THUMB_PX, track), track);
    const left = total > span ? ((v.start - v.lo) / (total - span)) * (track - width) : 0;
    return { left, width };
  };

  const draw = () => {
    const v = viewRef.current;
    const bar = barRef.current;
    const thumb = thumbRef.current;
    if (!v || !bar || !thumb) {
      return;
    }
    const track = bar.clientWidth;
    const key = `${v.start} ${v.end} ${v.lo} ${v.hi} ${v.sampleRate} ${track}`;
    if (key === drawnRef.current) {
      return;
    }
    drawnRef.current = key;
    const total = v.hi - v.lo;
    bar.toggleAttribute("data-zoomed", v.length > 0 && v.end - v.start < total - 0.5);
    if (v.length === 0 || total <= 0) {
      return;
    }
    const { left, width } = thumbBox(v, track);
    thumb.style.left = `${left}px`;
    thumb.style.width = `${width}px`;

    const sec = (s: number) => clamp(s, 0, v.length) / v.sampleRate;
    const text = (s: number) => `${sec(s).toFixed(3)} s`;
    const set = (part: Part, now: number, max: number, label: string) => {
      const el = thumb.querySelector(`[data-part="${part}"]`);
      el?.setAttribute("aria-valuemin", "0");
      el?.setAttribute("aria-valuemax", String(max));
      el?.setAttribute("aria-valuenow", String(now));
      el?.setAttribute("aria-valuetext", label);
    };
    const duration = Number((v.length / v.sampleRate).toFixed(3));
    set("start", Number(sec(v.start).toFixed(3)), duration, text(v.start));
    set("end", Number(sec(v.end).toFixed(3)), duration, text(v.end));
    const room = total - (v.end - v.start);
    const at = room > 0 ? Math.round(((v.start - v.lo) / room) * 100) : 0;
    set("pan", at, 100, `${text(v.start)} to ${text(v.end)}`);
  };

  useImperativeHandle(ref, () => ({
    sync: (view) => {
      viewRef.current = view;
      draw();
    },
  }));

  const onPointerDown = (e: React.PointerEvent) => {
    const v = viewRef.current;
    const bar = barRef.current;
    const thumb = thumbRef.current;
    if (e.button !== 0 || !v || !bar || !thumb) {
      return;
    }
    // As a click on the waveform: nothing keeps the focus, so Space and the arrows act on the
    // Studio afterwards.
    e.preventDefault();
    (document.activeElement as HTMLElement | null)?.blur();
    const part = (e.target as HTMLElement).dataset.part as Part | undefined;
    if (!part) {
      // The track: one view towards the click.
      const before = e.clientX < thumb.getBoundingClientRect().left;
      onView(...moved(v, "pan", (before ? -1 : 1) * (v.end - v.start)));
      return;
    }
    const track = bar.clientWidth;
    const span = v.end - v.start;
    const room = track - thumbBox(v, track).width;
    // The thumb follows the pointer across the track's free room; an edge across the whole track.
    const perPx =
      part === "pan" ? (room > 0 ? (v.hi - v.lo - span) / room : 0) : (v.hi - v.lo) / track;
    dragRef.current = { part, x: e.clientX, from: v, perPx };
    bar.dataset.dragging = part;
    bar.setPointerCapture(e.pointerId);
  };

  const onPointerMove = (e: React.PointerEvent) => {
    const d = dragRef.current;
    if (d) {
      onView(...moved(d.from, d.part, (e.clientX - d.x) * d.perPx));
    }
  };

  const endDrag = () => {
    dragRef.current = null;
    delete barRef.current?.dataset.dragging;
  };

  const onKeyDown = (e: React.KeyboardEvent) => {
    const v = viewRef.current;
    const part = (e.target as HTMLElement).dataset.part as Part | undefined;
    if (!v || !part || e.ctrlKey || e.metaKey || e.altKey) {
      return;
    }
    const step = (v.end - v.start) * KEY_STEP * (e.shiftKey ? 0.1 : 1);
    const all = v.hi - v.lo;
    const delta = {
      ArrowLeft: -step,
      ArrowDown: -step,
      ArrowRight: step,
      ArrowUp: step,
      PageDown: -(v.end - v.start) * KEY_STEP * 10,
      PageUp: (v.end - v.start) * KEY_STEP * 10,
      Home: -all,
      End: all,
    }[e.key];
    if (delta === undefined && e.key !== "Escape") {
      return;
    }
    // These keys are the scrollbar's: not a marker nudge, a restart or Back.
    e.preventDefault();
    e.stopPropagation();
    if (delta === undefined) {
      (e.target as HTMLElement).blur();
    } else {
      onView(...moved(v, part, delta));
    }
  };

  return (
    <div
      ref={barRef}
      className="sfx-wave-scroll"
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={endDrag}
      onPointerCancel={endDrag}
      onLostPointerCapture={endDrag}
      onKeyDown={onKeyDown}
    >
      <div ref={thumbRef} className="sfx-wave-thumb">
        <div
          className="sfx-wave-edge"
          data-part="start"
          role="slider"
          tabIndex={0}
          aria-label="Zoomed range start"
          aria-controls={controls}
          title="Drag to zoom"
        />
        <div
          className="sfx-wave-pan"
          data-part="pan"
          role="scrollbar"
          tabIndex={0}
          aria-orientation="horizontal"
          aria-label="Zoomed range"
          aria-controls={controls}
          title="Drag to pan"
        />
        <div
          className="sfx-wave-edge"
          data-part="end"
          role="slider"
          tabIndex={0}
          aria-label="Zoomed range end"
          aria-controls={controls}
          title="Drag to zoom"
        />
      </div>
    </div>
  );
});
WaveScrollbar.displayName = "WaveScrollbar";
