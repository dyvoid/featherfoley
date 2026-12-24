import React, { useEffect, useRef, useState } from "react";
import { Tip } from "./Tip";

/**
 * The kit's rotary knob (`ds-knob*` in the vendored components.css; change the look there),
 * with the app's help tip. It is a role="slider":
 * Arrow keys step (Shift: a tenth), PageUp/PageDown take ten steps, Home/End go to the ends,
 * like the native sliders (Keyboard Contract S7); keys it does not handle pass on to the
 * Studio (S8). Drag up/down changes the value (Shift: fine), the wheel steps, double-click
 * or Ctrl+click (Cmd+click) resets, and a click on the readout lets you type a value.
 */

export interface DsKnobProps {
  label: string;
  /** Help text, shown on hover or focus of an icon by the label. */
  tip?: string;
  value: number;
  min: number;
  max: number;
  /** Value step for keys and the wheel; log knobs default to 1% of the range in log space. */
  step?: number;
  /** "log" for frequencies and Q; "quad" turns finely near the minimum (fade times). */
  scale?: "linear" | "log" | "quad";
  defaultValue: number;
  onChange: (v: number) => void;
  /** The value as text, e.g. "-3.0 dB". */
  format: (v: number) => string;
  /** Reads a typed value; null rejects it. Default: the number in the text, units ignored. */
  parse?: (text: string) => number | null;
  disabled?: boolean;
}

const SWEEP = 270; // degrees from min to max
const DRAG_PX = 200; // pixels of vertical drag for the whole range

type Curve = "linear" | "log" | "quad";

function toNorm(v: number, min: number, max: number, curve: Curve): number {
  if (curve === "log") {
    return Math.log(v / min) / Math.log(max / min);
  }
  const t = (v - min) / (max - min);
  return curve === "quad" ? Math.sqrt(Math.max(0, t)) : t;
}

function fromNorm(n: number, min: number, max: number, curve: Curve): number {
  const t = Math.max(0, Math.min(1, n));
  if (curve === "log") {
    return min * Math.pow(max / min, t);
  }
  return min + (curve === "quad" ? t * t : t) * (max - min);
}

function arcPath(cx: number, cy: number, r: number, a0: number, a1: number): string {
  const p = (a: number) => {
    const rad = ((a - 90) * Math.PI) / 180;
    return [cx + r * Math.cos(rad), cy + r * Math.sin(rad)];
  };
  const [x0, y0] = p(a0);
  const [x1, y1] = p(a1);
  const large = a1 - a0 > 180 ? 1 : 0;
  return `M ${x0} ${y0} A ${r} ${r} 0 ${large} 1 ${x1} ${y1}`;
}

export const DsKnob: React.FC<DsKnobProps> = ({
  label,
  tip,
  value,
  min,
  max,
  step,
  scale = "linear",
  defaultValue,
  onChange,
  format,
  parse,
  disabled = false,
}) => {
  const log = scale === "log" && min > 0;
  const curve: Curve = log ? "log" : scale === "quad" ? "quad" : "linear";
  const drag = useRef<{ y: number; n: number; id: number } | null>(null);
  const [typing, setTyping] = useState<string | null>(null);
  const cancelled = useRef(false);

  const clampStep = (v: number, fine = false): number => {
    const c = Math.max(min, Math.min(max, v));
    if (!log && step) {
      const qStep = fine ? step / 10 : step;
      const q = Math.round((c - min) / qStep) * qStep + min;
      return Math.max(min, Math.min(max, Number(q.toFixed(8))));
    }
    return log ? Number(c.toPrecision(fine ? 5 : 4)) : c;
  };
  const set = (v: number, fine = false) => {
    const next = clampStep(v, fine);
    if (next !== value) {
      onChange(next);
    }
  };
  /** One key or wheel step, in value terms for linear knobs and in log space for log ones. */
  const nudge = (steps: number) => {
    const fine = !Number.isInteger(steps);
    if (log) {
      const n = toNorm(value, min, max, curve) + steps * 0.01;
      set(fromNorm(n, min, max, curve), fine);
    } else {
      set(value + steps * (step ?? (max - min) / 100), fine);
    }
  };

  // The wheel steps the knob. A native listener: React's wheel handlers are passive, so they
  // could not keep the chain row (or the page) from scrolling as well.
  const dialRef = useRef<HTMLDivElement>(null);
  const nudgeRef = useRef(nudge);
  nudgeRef.current = nudge;
  useEffect(() => {
    const el = dialRef.current;
    if (!el || disabled) {
      return;
    }
    const onWheel = (e: WheelEvent) => {
      if (e.deltaY === 0) {
        return;
      }
      e.preventDefault();
      e.stopPropagation();
      nudgeRef.current((e.deltaY < 0 ? 1 : -1) * (e.shiftKey ? 0.1 : 1));
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
  }, [disabled]);

  const n = Math.max(0, Math.min(1, toNorm(value, min, max, curve)));
  const a0 = -SWEEP / 2;
  const a = a0 + n * SWEEP;
  // Bipolar ranges (e.g. -24..+24 dB) draw their arc from the centre.
  const zero = min < 0 && max > 0 ? a0 + toNorm(0, min, max, curve) * SWEEP : a0;
  const [arcFrom, arcTo] = a >= zero ? [zero, a] : [a, zero];

  const commitTyped = () => {
    if (cancelled.current) {
      cancelled.current = false;
      return;
    }
    if (typing !== null) {
      const v = parse
        ? parse(typing)
        : Number(typing.replace(",", ".").replace(/[^\d.+\-eE]/g, ""));
      if (v !== null && Number.isFinite(v) && typing.trim() !== "") {
        set(v);
      }
    }
    setTyping(null);
  };

  return (
    <div className={`ds-knob ${disabled ? "disabled" : ""}`}>
      <div
        ref={dialRef}
        role="slider"
        tabIndex={disabled ? -1 : 0}
        aria-label={label}
        aria-valuemin={min}
        aria-valuemax={max}
        aria-valuenow={value}
        aria-valuetext={format(value)}
        aria-disabled={disabled || undefined}
        className="ds-knob-dial"
        title={`${label}: ${format(value)} (drag, wheel or arrows; Shift: fine; double-click or Ctrl+click: reset)`}
        onKeyDown={(e) => {
          if (disabled || e.ctrlKey || e.metaKey || e.altKey) {
            return;
          }
          const fine = e.shiftKey ? 0.1 : 1;
          let handled = true;
          switch (e.key) {
            case "ArrowUp":
            case "ArrowRight":
              nudge(fine);
              break;
            case "ArrowDown":
            case "ArrowLeft":
              nudge(-fine);
              break;
            case "PageUp":
              nudge(10);
              break;
            case "PageDown":
              nudge(-10);
              break;
            case "Home":
              set(min);
              break;
            case "End":
              set(max);
              break;
            default:
              handled = false;
          }
          if (handled) {
            e.preventDefault();
            e.stopPropagation(); // not a marker nudge or a restart (S7)
          }
        }}
        onPointerDown={(e) => {
          if (disabled || e.button !== 0) {
            return;
          }
          if (e.ctrlKey || e.metaKey) {
            e.preventDefault(); // Ctrl+click (Cmd+click) resets, as in a DAW
            set(defaultValue);
            return;
          }
          e.currentTarget.setPointerCapture(e.pointerId);
          e.currentTarget.focus({ preventScroll: true });
          drag.current = { y: e.clientY, n, id: e.pointerId };
        }}
        onPointerMove={(e) => {
          const d = drag.current;
          if (!d || d.id !== e.pointerId) {
            return;
          }
          const k = e.shiftKey ? 0.1 : 1;
          const next = d.n + ((d.y - e.clientY) / DRAG_PX) * k;
          // Re-anchor so Shift can be pressed mid-drag without a jump.
          drag.current = { ...d, y: e.clientY, n: Math.max(0, Math.min(1, next)) };
          set(fromNorm(next, min, max, curve), e.shiftKey);
        }}
        onPointerUp={(e) => {
          if (drag.current?.id === e.pointerId) {
            drag.current = null;
          }
        }}
        onPointerCancel={() => {
          drag.current = null;
        }}
        onDoubleClick={() => !disabled && set(defaultValue)}
      >
        <svg viewBox="0 0 48 48" aria-hidden="true">
          <path className="ds-knob-track" d={arcPath(24, 24, 18, a0, a0 + SWEEP)} />
          {arcTo - arcFrom > 0.5 && <path className="ds-knob-value" d={arcPath(24, 24, 18, arcFrom, arcTo)} />}
          <circle className="ds-knob-cap" cx="24" cy="24" r="12.5" />
          <line
            className="ds-knob-pointer"
            x1="24"
            y1="24"
            x2={24 + 10 * Math.cos(((a - 90) * Math.PI) / 180)}
            y2={24 + 10 * Math.sin(((a - 90) * Math.PI) / 180)}
          />
        </svg>
      </div>
      <span className="ds-knob-label-row">
        <span className="ds-knob-label">{label}</span>
        {tip && <Tip text={tip} label={label} />}
      </span>
      {typing === null ? (
        <button
          type="button"
          className="ds-knob-value-text ds-tnum"
          disabled={disabled}
          aria-label={`${label} value, type to set`}
          onClick={() => {
            cancelled.current = false;
            setTyping(String(Number(value.toPrecision(6))));
          }}
        >
          {format(value)}
        </button>
      ) : (
        <input
          className="ds-knob-input ds-tnum"
          aria-label={`${label} value`}
          autoFocus
          value={typing}
          size={7}
          onChange={(e) => setTyping(e.target.value)}
          onFocus={(e) => e.currentTarget.select()}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              e.preventDefault();
              commitTyped();
              cancelled.current = true;
              queueMicrotask(() => dialRef.current?.focus({ preventScroll: true }));
            } else if (e.key === "Escape") {
              e.preventDefault();
              e.stopPropagation();
              cancelled.current = true;
              setTyping(null);
              queueMicrotask(() => dialRef.current?.focus({ preventScroll: true }));
            }
          }}
          onBlur={commitTyped}
        />
      )}
    </div>
  );
};
