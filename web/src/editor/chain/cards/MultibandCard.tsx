/**
 * The Multiband compressor's card: one picture that is both the display and most of the controls.
 * Over the spectrum of the sound reaching it, each band has a window for how far it may be
 * turned up and down (its top edge is the band's Up amount, its bottom edge the Down amount), and
 * the splits between the bands are lines to drag. While playing, a bright line in each window is the gain the band gets right now;
 * stopped, a dashed range shows how far it moves over the whole sound. The handles follow the
 * pointer at once; the gains come with the render, from the backend's trace (ADR 0042).
 */

import React, { useMemo, useRef, useState } from "react";
import { Tip } from "../../../components/Tip";
import { averageSpectrumDb, binsToCurveDb, frameSpectrumDb } from "../../audio/spectrum";
import { parseHz } from "../../panels/EqBandPopover";
import { formatParam } from "../describe";
import {
  bandRanges,
  BANDS,
  effectiveSplits,
  EDGES,
  limitDb,
  splitRange,
  type Edge,
  type MultibandTables,
  type SplitKey,
} from "../multiband";
import { useMarkedHop, type DynamicsLive } from "./DynamicsParts";
import { ParamKnob, schemaOf, setParam, valueOf, type CardProps } from "./params";

/** The picture's size (px, drawn 1:1): the dB scale, the plot, the labels above, the splits below. */
const GUTTER = 30;
const W = 402;
const TOP = 26;
const PLOT_H = 216;
const AXIS_H = 28;
const MID = TOP + PLOT_H / 2;
/** dB of gain from the zero line to the plot's edge. */
const GAIN_SPAN_DB = 33;
const MIN_HZ = 20;
const DECADES = 3;
/** dB of spectrum the plot shows, from a little above its loudest point. */
const SPECTRUM_SPAN_DB = 78;
const SPECTRUM_HEADROOM_DB = 6;
const POINTS = 160;
/** An amount's handles stay this far (px) from the zero line, so 0% can still be grabbed. */
const MIN_GRIP_PX = 10;
/** A label takes a third of the width and stays put: bands get narrower than their label, and a
 * gain that comes and goes with playback must not move its neighbours. */
const LABEL_W = W / 3;
/** Room between a band's window and its splits (px). */
const PAD_X = 5;
const TAG_W = 88;
/** Shift drags at this share of the speed, as on the knobs. */
const FINE = 0.1;
const SEMITONE = Math.pow(2, 1 / 12);

const HZ_TICKS: readonly [number, string][] = [
  [50, "50"],
  [200, "200"],
  [1000, "1k"],
  [5000, "5k"],
  [10000, "10k"],
];
const DB_TICKS = [24, 12, 0, -12, -24];

const FREQS = Float64Array.from({ length: POINTS }, (_, i) => MIN_HZ * 10 ** ((i / (POINTS - 1)) * DECADES));

const toX = (hz: number) => (Math.log10(hz / MIN_HZ) / DECADES) * W;
const toY = (db: number) => MID - (db / GAIN_SPAN_DB) * (PLOT_H / 2);
const clamp = (v: number, [min, max]: readonly [number, number]) => Math.max(min, Math.min(max, v));
const signed = (v: number, digits: number) => {
  const text = Math.abs(v).toFixed(digits);
  return Number(text) === 0 ? text : `${v > 0 ? "+" : "-"}${text}`;
};

/** A value shown as text that turns into a field when clicked, as a knob's readout does. */
const TypedValue: React.FC<{
  label: string;
  text: string;
  value: number;
  parse: (text: string) => number | null;
  onCommit: (v: number) => void;
}> = ({ label, text, value, parse, onCommit }) => {
  const [typing, setTyping] = useState<string | null>(null);
  const button = useRef<HTMLButtonElement>(null);
  const done = useRef(false);
  const shown = String(Number(value.toPrecision(6)));
  const finish = (commit: boolean, refocus: boolean) => {
    if (done.current || typing === null) {
      return;
    }
    done.current = true;
    // Left as it was: no edit, so no undo step.
    const v = commit && typing.trim() !== shown ? parse(typing) : null;
    if (v !== null && Number.isFinite(v)) {
      onCommit(v);
    }
    setTyping(null);
    if (refocus) {
      requestAnimationFrame(() => button.current?.focus({ preventScroll: true }));
    }
  };
  return typing === null ? (
    <button
      ref={button}
      type="button"
      className="sfx-mb-value ds-tnum"
      aria-label={`${label} value, type to set`}
      onClick={() => {
        done.current = false;
        setTyping(shown);
      }}
    >
      {text}
    </button>
  ) : (
    <input
      className="sfx-mb-value typing ds-tnum"
      aria-label={`${label} value`}
      autoFocus
      value={typing}
      onChange={(e) => setTyping(e.target.value)}
      onFocus={(e) => e.currentTarget.select()}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === "Escape") {
          e.preventDefault();
          e.stopPropagation();
          finish(e.key === "Enter", true);
        }
      }}
      onBlur={() => finish(true, false)}
    />
  );
};

const parsePercent = (text: string): number | null => {
  const n = parseFloat(text.trim().replace(",", "."));
  return Number.isFinite(n) ? n : null;
};

/** A press on a handle's other part (a split's line) focuses its slider, as a
 * press on the slider itself does. */
const focusOnPress = (slider: React.RefObject<HTMLElement>) => ({
  onMouseDown: (e: React.MouseEvent) => {
    e.preventDefault();
    slider.current?.focus({ preventScroll: true });
  },
});

/** Pointer handlers for a handle that moves by pixels: `onMove` gets the distance since the last
 * event (Shift: a tenth of it), so Shift can be pressed mid-drag without a jump. */
function useHandleDrag(opts: {
  start: () => void;
  move: (dx: number, dy: number, e: React.PointerEvent) => void;
  end: () => void;
  reset: () => void;
}) {
  const last = useRef<{ x: number; y: number; id: number } | null>(null);
  const stop = (e: React.PointerEvent) => {
    if (last.current?.id === e.pointerId) {
      last.current = null;
      opts.end();
    }
  };
  return {
    onPointerDown: (e: React.PointerEvent<HTMLElement>) => {
      if (e.button !== 0) {
        return;
      }
      if (e.ctrlKey || e.metaKey) {
        e.preventDefault();
        opts.reset(); // Ctrl+click (Cmd+click) resets, as on the knobs
        return;
      }
      e.currentTarget.setPointerCapture(e.pointerId);
      last.current = { x: e.clientX, y: e.clientY, id: e.pointerId };
      opts.start();
    },
    onPointerMove: (e: React.PointerEvent) => {
      const d = last.current;
      if (!d || d.id !== e.pointerId) {
        return;
      }
      const k = e.shiftKey ? FINE : 1;
      last.current = { ...d, x: e.clientX, y: e.clientY };
      opts.move((e.clientX - d.x) * k, (e.clientY - d.y) * k, e);
    },
    onPointerUp: stop,
    onPointerCancel: stop,
    onDoubleClick: () => opts.reset(),
  };
}

/** The steps a slider key asks for (Shift: a tenth), "min" / "max", or null for other keys. */
function sliderKey(e: React.KeyboardEvent): number | "min" | "max" | null {
  if (e.ctrlKey || e.metaKey || e.altKey) {
    return null;
  }
  const fine = e.shiftKey ? FINE : 1;
  switch (e.key) {
    case "ArrowUp":
    case "ArrowRight":
      return fine;
    case "ArrowDown":
    case "ArrowLeft":
      return -fine;
    case "PageUp":
      return 10;
    case "PageDown":
      return -10;
    case "Home":
      return "min";
    case "End":
      return "max";
    default:
      return null;
  }
}

/** One of a band's two amounts: a handle on that edge of its window, with its value outside it. */
const AmountHandle: React.FC<{
  edge: Edge;
  label: string;
  tip: string;
  pct: number;
  /** The band's other amount, which Alt moves along. */
  otherPct: number;
  defaultPct: number;
  /** Pixels from the zero line to this edge at 100%. */
  fullPx: number;
  left: number;
  width: number;
  y: number;
  /** `dragging`: part of a drag, which is one undo step also when Alt is pressed halfway. */
  onChange: (pct: number, otherPct: number, dragging: boolean) => void;
}> = ({ edge, label, tip, pct, otherPct, defaultPct, fullPx, left, width, y, onChange }) => {
  // The unrounded values of a drag, so slow and Shift drags add up; null while not dragging. They
  // run on past the limits, so the two edges keep their distance and stay with the pointer.
  const raw = useRef<{ pct: number; other: number } | null>(null);
  const usedAlt = useRef(false);
  const set = (v: number, other = otherPct, digits = 1) => {
    const next = Number(clamp(v, [0, 100]).toFixed(digits));
    if (next !== pct || other !== otherPct) {
      onChange(next, other, raw.current !== null);
    }
  };
  const drag = useHandleDrag({
    start: () => {
      raw.current = { pct, other: otherPct };
    },
    move: (_dx, dy, e) => {
      const d = raw.current;
      if (!d) {
        return;
      }
      // Away from the zero line is more.
      const by = ((edge === "up" ? -dy : dy) / fullPx) * 100;
      const digits = e.shiftKey ? 1 : 0;
      d.pct += by;
      if (e.altKey) {
        usedAlt.current = true;
        d.other += by;
        set(d.pct, Number(clamp(d.other, [0, 100]).toFixed(digits)), digits);
      } else {
        set(d.pct, otherPct, digits);
      }
    },
    end: () => {
      raw.current = null;
    },
    reset: () => set(defaultPct),
  });
  // Alt was part of a drag, not a trip to the browser's menu; it is often let go after the button.
  const keepAlt = (e: React.KeyboardEvent) => {
    if (e.key === "Alt" && (raw.current || usedAlt.current)) {
      e.preventDefault();
      usedAlt.current = e.type === "keydown" && usedAlt.current;
    }
  };
  return (
    <>
      <div
        role="slider"
        tabIndex={0}
        aria-label={label}
        aria-orientation="vertical"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={pct}
        aria-valuetext={`${pct}%`}
        className={`sfx-mb-edge ${edge}`}
        style={{ left, width, top: y }}
        title={`${label}: ${pct}% (drag or arrows; Shift: fine; Alt: both edges; double-click or Ctrl+click: reset). ${tip}`}
        onKeyDown={(e) => {
          keepAlt(e);
          const step = sliderKey(e);
          if (step !== null) {
            e.preventDefault();
            e.stopPropagation(); // not a marker nudge (S7)
            set(step === "min" ? 0 : step === "max" ? 100 : pct + step);
          }
        }}
        onKeyUp={keepAlt}
        {...drag}
      />
      <div className={`sfx-mb-edge-value ${edge}`} style={{ left: left + width / 2, top: y }}>
        <TypedValue
          label={label}
          text={`${Number(pct.toFixed(1))}%`}
          value={pct}
          parse={parsePercent}
          onCommit={(v) => set(v)}
        />
      </div>
    </>
  );
};

const SplitHandle: React.FC<{
  label: string;
  tip: string;
  hz: number;
  text: string;
  range: readonly [number, number];
  defaultHz: number;
  tagLeft: number;
  onChange: (hz: number) => void;
}> = ({ label, tip, hz, text, range, defaultHz, tagLeft, onChange }) => {
  const raw = useRef(hz);
  const slider = useRef<HTMLDivElement>(null);
  const set = (v: number) => {
    const next = clamp(Number(v.toPrecision(4)), range);
    if (next !== hz) {
      onChange(next);
    }
  };
  const drag = useHandleDrag({
    start: () => {
      raw.current = hz;
    },
    move: (dx) => {
      raw.current = clamp(raw.current * 10 ** ((dx / W) * DECADES), range);
      set(raw.current);
    },
    end: () => {},
    reset: () => set(defaultHz),
  });
  const title = `${label}: ${text} (drag or arrows; Shift: fine; double-click or Ctrl+click: reset). ${tip}`;
  return (
    <div className="sfx-mb-split">
      <div className="sfx-mb-split-line" aria-hidden="true" style={{ left: GUTTER + toX(hz), top: TOP, height: PLOT_H }} title={title} {...drag} {...focusOnPress(slider)} />
      <div className="sfx-mb-tag" style={{ left: GUTTER + tagLeft, top: TOP + PLOT_H + 4, width: TAG_W }}>
        <div
          ref={slider}
          role="slider"
          tabIndex={0}
          aria-label={label}
          aria-valuemin={Math.round(range[0])}
          aria-valuemax={Math.round(range[1])}
          aria-valuenow={Math.round(hz)}
          aria-valuetext={text}
          className="sfx-mb-tag-grip"
          title={title}
          onKeyDown={(e) => {
            const step = sliderKey(e);
            if (step !== null) {
              e.preventDefault();
              e.stopPropagation();
              // A semitone per press, as an EQ node's frequency.
              set(step === "min" ? range[0] : step === "max" ? range[1] : hz * SEMITONE ** step);
            }
          }}
          {...drag}
        />
        <TypedValue label={label} text={text} value={hz} parse={parseHz} onCommit={set} />
      </div>
    </div>
  );
};

/** The spectrum behind the bands: the frame at the playhead, or the average while stopped, and
 * the level (dB) at the plot's top. */
function useSpectrum(live: DynamicsLive | null, hop: number | null): { db: Float32Array; ceil: number } | null {
  const input = live?.input ?? null;
  const trace = live?.trace ?? null;
  const sampleRate = live?.sampleRate ?? 48000;
  const curve = (bins: Float32Array) => binsToCurveDb(bins, sampleRate, FREQS);
  const top = (db: Float32Array) => db.reduce((a, b) => Math.max(a, b), -140) + SPECTRUM_HEADROOM_DB;
  const average = useMemo(() => {
    if (!input) {
      return null;
    }
    const db = curve(averageSpectrumDb(input, 0, input[0]?.length ?? 0));
    return { db, ceil: top(db) };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [input, sampleRate]);
  // While playing the scale stays put: its top is the loudest moment's.
  const ceil = useMemo(() => {
    if (!input || !trace || trace.levelDb.length === 0) {
      return null;
    }
    let at = 0;
    trace.levelDb.forEach((v, i) => {
      if (v > trace.levelDb[at]) {
        at = i;
      }
    });
    return top(curve(frameSpectrumDb(input, (at + 0.5) * trace.hop)));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [input, trace, sampleRate]);
  const frame = useMemo(
    () => (input && trace && hop !== null ? curve(frameSpectrumDb(input, (hop + 0.5) * trace.hop)) : null),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [input, trace, hop, sampleRate]
  );
  return frame && ceil !== null ? { db: frame, ceil } : average;
}

export const MultibandCard: React.FC<CardProps & { live: DynamicsLive | null }> = (p) => {
  const tables = p.def.tables as unknown as MultibandTables;
  const trace = p.live?.trace ?? null;
  const marked = useMarkedHop(trace, p.live);
  const hop = marked?.now ? marked.hop : null;
  const ranges = useMemo(() => bandRanges(trace?.bandsDb), [trace]);
  const spectrum = useSpectrum(p.live, hop);

  const depth = valueOf(p, "depth_pct", 100) / 100;
  // A sound's highs end at half its sample rate: the splits and the curve end there too.
  const nyquist = (p.live?.sampleRate ?? 48000) / 2;
  const splits = effectiveSplits(valueOf(p, "low_hz", 120), valueOf(p, "high_hz", 2500), nyquist, tables);
  const edges = [0, toX(splits[0]), toX(splits[1]), W];
  // The splits' tags sit under their lines, apart when the lines are too close for both.
  const pair = Math.max(edges[2] - edges[1], TAG_W + 4);
  const middle = (edges[1] + edges[2]) / 2;
  const tagLefts = [middle - pair / 2 - TAG_W / 2, Math.min(W, middle + pair / 2 + TAG_W / 2) - TAG_W];

  const area = useMemo(() => {
    if (!spectrum) {
      return null;
    }
    const pts: string[] = [];
    let x = 0;
    for (let i = 0; i < POINTS && FREQS[i] <= nyquist; i++) {
      x = toX(FREQS[i]);
      const t = clamp((spectrum.db[i] - spectrum.ceil + SPECTRUM_SPAN_DB) / SPECTRUM_SPAN_DB, [0, 1]);
      pts.push(`${x.toFixed(1)},${(TOP + PLOT_H - t * PLOT_H).toFixed(1)}`);
    }
    return `0,${TOP + PLOT_H} ${pts.join(" ")} ${x.toFixed(1)},${TOP + PLOT_H}`;
  }, [spectrum, nyquist]);

  const bands = BANDS.map((b, i) => ({
    name: b.name,
    x: edges[i] + PAD_X,
    width: Math.max(0, edges[i + 1] - edges[i] - 2 * PAD_X),
    // The window is what the band may do at this Depth; its handles show the amounts alone.
    top: toY(limitDb("up", valueOf(p, b.up, 0), tables) * depth),
    bottom: toY(limitDb("down", valueOf(p, b.down, 0), tables) * depth),
    range: p.module.enabled ? ranges?.[i] ?? null : null,
    now: p.module.enabled && hop !== null ? trace?.bandsDb?.[i]?.[hop] ?? null : null,
  }));
  const splitProps = (["low_hz", "high_hz"] as const).map((key: SplitKey, i) => {
    const s = schemaOf(p.def, key);
    return {
      key,
      label: s.title ?? key,
      tip: s.description ?? "",
      hz: splits[i],
      text: formatParam(s, splits[i]),
      range: splitRange(key, [Number(s.minimum), Number(s.maximum)], splits, tables),
      defaultHz: Number(s.default),
      tagLeft: tagLefts[i],
      // A chain made elsewhere can hold an upper split closer than an octave. It is shown where it
      // works; moving the lower one keeps it there instead of letting it follow.
      onChange: (v: number) =>
        key === "low_hz" && splits[1] > valueOf(p, "high_hz", 2500)
          ? p.onChange({ ...p.module.params, low_hz: v, high_hz: splits[1] }, key)
          : setParam(p, key, v),
    };
  });

  const amountHandles = (i: number) =>
    EDGES.map((edge) => {
      const [key, otherKey] = edge === "up" ? [BANDS[i].up, BANDS[i].down] : [BANDS[i].down, BANDS[i].up];
      const s = schemaOf(p.def, key);
      const pct = valueOf(p, key, 0);
      const y = toY(limitDb(edge, pct, tables));
      return (
        <AmountHandle
          key={edge}
          edge={edge}
          label={s.title ?? key}
          tip={s.description ?? ""}
          pct={pct}
          otherPct={valueOf(p, otherKey, 0)}
          defaultPct={Number(s.default)}
          fullPx={Math.abs(toY(limitDb(edge, 100, tables)) - MID)}
          left={GUTTER + bands[i].x}
          width={bands[i].width}
          y={edge === "up" ? Math.min(y, MID - MIN_GRIP_PX) : Math.max(y, MID + MIN_GRIP_PX)}
          onChange={(v, other, dragging) =>
            p.onChange({ ...p.module.params, [key]: v, [otherKey]: other }, dragging ? BANDS[i].name : key)
          }
        />
      );
    });

  return (
    <div className="sfx-card-layout sfx-card-row">
      <div className="sfx-card-col">
        <ParamKnob p={p} k="depth_pct" />
        <ParamKnob p={p} k="attack_ms" />
        <ParamKnob p={p} k="release_ms" />
      </div>
      <div
        className={`sfx-mb ${p.module.enabled ? "" : "off"}`}
        style={{ width: GUTTER + W, height: TOP + PLOT_H + AXIS_H }}
      >
        <svg
          className="sfx-mb-graph"
          width={GUTTER + W}
          height={TOP + PLOT_H + AXIS_H}
          viewBox={`${-GUTTER} 0 ${GUTTER + W} ${TOP + PLOT_H + AXIS_H}`}
          aria-hidden="true"
        >
          <rect className="sfx-graph-frame" x="0.5" y={TOP + 0.5} width={W - 1} height={PLOT_H - 1} />
          <text className="sfx-mb-axis" x={-6} y={17} textAnchor="end">
            dB
          </text>
          {DB_TICKS.map((db) => (
            <text key={db} className="sfx-mb-axis" x={-6} y={toY(db) + 4} textAnchor="end">
              {signed(db, 0)}
            </text>
          ))}
          {HZ_TICKS.map(([hz, text]) => (
            <g key={hz}>
              <line className="sfx-mb-grid" x1={toX(hz)} y1={TOP + 1} x2={toX(hz)} y2={TOP + PLOT_H - 1} />
              {tagLefts.every((l) => toX(hz) < l - 10 || toX(hz) > l + TAG_W + 10) && (
                <text className="sfx-mb-axis" x={toX(hz)} y={TOP + PLOT_H + 19} textAnchor="middle">
                  {text}
                </text>
              )}
            </g>
          ))}
          {area && <polygon className="sfx-mb-input" points={area} />}
          {bands.map((b) => (
            <g key={b.name}>
              <rect
                className="sfx-mb-window"
                x={b.x}
                y={b.top}
                width={b.width}
                height={b.bottom - b.top}
              />
              <line className="sfx-mb-zero" x1={b.x} y1={MID} x2={b.x + b.width} y2={MID} />
              {b.range && b.now === null && (
                <>
                  <rect
                    className="sfx-mb-range"
                    x={b.x}
                    y={toY(b.range.max)}
                    width={b.width}
                    height={toY(b.range.min) - toY(b.range.max)}
                  />
                  <path
                    className="sfx-mb-range-edge"
                    d={`M${b.x} ${toY(b.range.max)}h${b.width}M${b.x} ${toY(b.range.min)}h${b.width}`}
                  />
                </>
              )}
              {b.now !== null && (
                <>
                  <rect
                    className="sfx-mb-gain"
                    x={b.x}
                    y={Math.min(MID, toY(b.now))}
                    width={b.width}
                    height={Math.abs(toY(b.now) - MID)}
                  />
                  <line
                    className="sfx-mb-now"
                    x1={b.x}
                    y1={toY(b.now)}
                    x2={b.x + b.width}
                    y2={toY(b.now)}
                  />
                </>
              )}
            </g>
          ))}
        </svg>
        {bands.map((b, i) => (
          <div key={b.name} className="sfx-mb-label" style={{ left: GUTTER + i * LABEL_W, width: LABEL_W }}>
            <Tip
              text={[BANDS[i].up, BANDS[i].down].map((k) => schemaOf(p.def, k).description ?? "").join(" ")}
              label={b.name}
              className="sfx-mb-name"
            >
              {b.name}
            </Tip>
            {b.now !== null && <span className="sfx-mb-db ds-tnum">{signed(b.now, 1)} dB</span>}
          </div>
        ))}
        {/* Tab goes through the picture left to right: Low, a split, Mid, a split, High. */}
        {amountHandles(0)}
        <SplitHandle {...splitProps[0]} />
        {amountHandles(1)}
        <SplitHandle {...splitProps[1]} />
        {amountHandles(2)}
        {!trace && p.live?.hint && <p className="sfx-card-hint sfx-mb-hint">{p.live.hint}</p>}
      </div>
    </div>
  );
};
