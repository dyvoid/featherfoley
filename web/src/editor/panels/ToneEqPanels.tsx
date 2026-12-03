import React, { useCallback, useEffect, useRef, useState } from "react";
import { ChevronDown, Power } from "lucide-react";
import { DEFAULT_EQ_SPEC, EQ_BAND_IDS, EqBandId, EqSpec } from "../audio/eq";
import { EQ_BAND_NAMES, EQ_BAND_SHORT, EqGraph } from "../EqGraph";
import { EqBandPopover } from "./EqBandPopover";

interface EqPreset {
  name: string;
  spec: EqSpec;
}

const D = DEFAULT_EQ_SPEC;
const PRESETS: readonly EqPreset[] = [
  {
    name: "De-Rumble",
    spec: { ...D, hp: { on: true, freqHz: 110, slope: 24 }, low: { ...D.low, on: true, gainDb: -3 } },
  },
  {
    name: "Warm Ambience",
    spec: {
      ...D,
      hp: { on: true, freqHz: 60, slope: 12 },
      high: { ...D.high, on: true, gainDb: -6 },
      lp: { on: true, freqHz: 2400, slope: 12 },
    },
  },
  {
    name: "Radio Comms",
    spec: {
      ...D,
      hp: { on: true, freqHz: 420, slope: 24 },
      mid: { ...D.mid, freqHz: 1400, gainDb: 6, q: 1.8 },
      lp: { on: true, freqHz: 3400, slope: 24 },
    },
  },
];

interface PresetMenuProps {
  onPick: (spec: EqSpec) => void;
}

const PresetMenu: React.FC<PresetMenuProps> = ({ onPick }) => {
  const [open, setOpen] = useState(false);
  const wrapRef = useRef<HTMLDivElement | null>(null);
  const triggerRef = useRef<HTMLButtonElement | null>(null);

  useEffect(() => {
    if (!open) {
      return;
    }
    wrapRef.current?.querySelector<HTMLElement>("[role='menuitem']")?.focus();
    const onPointerDown = (e: MouseEvent) => {
      if (!wrapRef.current?.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    document.addEventListener("mousedown", onPointerDown);
    return () => document.removeEventListener("mousedown", onPointerDown);
  }, [open]);

  const onMenuKeyDown = (e: React.KeyboardEvent) => {
    const items = Array.from(
      wrapRef.current?.querySelectorAll<HTMLElement>("[role='menuitem']") ?? []
    );
    const at = items.indexOf(document.activeElement as HTMLElement);
    if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation(); // an open menu owns Escape; keep it from the Studio
      setOpen(false);
      triggerRef.current?.focus();
    } else if (e.key === "Tab") {
      setOpen(false);
    } else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      e.stopPropagation();
      const step = e.key === "ArrowDown" ? 1 : -1;
      items[(at + step + items.length) % items.length]?.focus();
    } else if (e.key === "Home" || e.key === "End") {
      e.preventDefault();
      e.stopPropagation();
      items[e.key === "Home" ? 0 : items.length - 1]?.focus();
    }
  };

  return (
    <div ref={wrapRef} className="sfx-eq-menu-wrap">
      <button
        ref={triggerRef}
        type="button"
        className="ds-btn ds-btn-ghost ds-btn-sm"
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
      >
        Presets
        <ChevronDown size={12} />
      </button>
      {open && (
        <div className="ds-menu sfx-eq-menu" role="menu" aria-label="EQ presets" onKeyDown={onMenuKeyDown}>
          {PRESETS.map((p) => (
            <button
              key={p.name}
              type="button"
              role="menuitem"
              className="ds-menu-item"
              onClick={() => {
                onPick(p.spec);
                setOpen(false);
              }}
            >
              {p.name}
            </button>
          ))}
        </div>
      )}
    </div>
  );
};

interface EqCardHeadProps {
  setEq: React.Dispatch<React.SetStateAction<EqSpec>>;
  isPlaying: boolean;
}

/** The EQ card header's extras, between its title and its on/off switch: the legend and Presets. */
export const EqCardHead: React.FC<EqCardHeadProps> = ({ setEq, isPlaying }) => (
  <div className="sfx-eq-head">
    <span className="sfx-eq-legend sfx-rack-hint">
      <i className="in" />
      In
      <i className="out" />
      Out
      <span>· {isPlaying ? "live" : "clip average"}</span>
    </span>
    <PresetMenu onPick={setEq} />
  </div>
);

const FOCUSABLE =
  "a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex='-1'])";

/** The element Tab reaches after `from`, leaving out everything inside `skip`. */
function nextTabbable(from: HTMLElement, skip: HTMLElement | null): HTMLElement | null {
  const all = Array.from(document.querySelectorAll<HTMLElement>(FOCUSABLE)).filter(
    (el) =>
      (el === from || !skip?.contains(el)) &&
      el.getClientRects().length > 0 &&
      !el.closest("[inert], [hidden]")
  );
  return all[all.indexOf(from) + 1] ?? null;
}

interface ToneEqPanelsProps {
  eq: EqSpec;
  setEq: React.Dispatch<React.SetStateAction<EqSpec>>;
  sampleRate: number;
  /** The EQ's input (the source) and the trimmed region of it. */
  inputChannels: readonly Float32Array[] | null;
  inputStart: number;
  inputEnd: number;
  isPlaying: boolean;
  getInputPosition: () => number | null;
}

/**
 * The EQ card's body: a five-band parametric EQ (HP, Low, Mid, High, LP in series) with live
 * spectra. A strip beside the graph selects bands and switches them on and off; a focused or
 * pressed node (or a band picked in the strip) opens that band's settings in a popover by the
 * node. Escape closes it and focus returns to the node; so do a click or focus elsewhere.
 */
export const ToneEqPanels: React.FC<ToneEqPanelsProps> = ({
  eq,
  setEq,
  sampleRate,
  inputChannels,
  inputStart,
  inputEnd,
  isPlaying,
  getInputPosition,
}) => {
  // The band whose popover is open; null when none is.
  const [open, setOpen] = useState<EqBandId | null>(null);
  const rootRef = useRef<HTMLDivElement | null>(null);
  const popRef = useRef<HTMLDivElement>(null);
  // Set while focus goes back to a node on Escape, so that focus does not reopen the popover.
  const quietFocus = useRef(false);
  const onNodeSelect = useCallback((id: EqBandId) => {
    if (quietFocus.current) {
      quietFocus.current = false;
      return;
    }
    setOpen(id);
  }, []);

  const nodeOf = useCallback(
    (id: EqBandId) => rootRef.current?.querySelector<HTMLElement>(`[data-band="${id}"]`) ?? null,
    []
  );
  const getGraph = useCallback(
    () => rootRef.current?.querySelector<HTMLElement>(".sfx-eq-graph") ?? null,
    []
  );
  const getClip = useCallback(
    () => rootRef.current?.closest<HTMLElement>(".sfx-module-card-body") ?? null,
    []
  );

  // A press or focus anywhere but the popover, a node or the band strip closes it.
  useEffect(() => {
    if (!open) {
      return;
    }
    const inside = (t: EventTarget | null) =>
      t instanceof Node &&
      (Boolean(popRef.current?.contains(t)) ||
        (t instanceof Element &&
          Boolean(rootRef.current?.contains(t)) &&
          Boolean(t.closest("[data-band], .sfx-eq-strip"))));
    const onPointerDown = (e: PointerEvent) => {
      if (!inside(e.target)) {
        setOpen(null);
      }
    };
    const onFocusIn = (e: FocusEvent) => {
      if (!inside(e.target)) {
        setOpen(null);
      }
    };
    // Escape with nothing focused (a typed knob value just committed) still closes it.
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && (!document.activeElement || document.activeElement === document.body)) {
        e.preventDefault();
        e.stopPropagation();
        setOpen(null);
      }
    };
    document.addEventListener("pointerdown", onPointerDown, true);
    document.addEventListener("focusin", onFocusIn);
    window.addEventListener("keydown", onKey, true);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown, true);
      document.removeEventListener("focusin", onFocusIn);
      window.removeEventListener("keydown", onKey, true);
    };
  }, [open]);

  // Keys for the node, the strip and the popover (its events reach here through the portal).
  const onKeyDown = (e: React.KeyboardEvent) => {
    if (!open) {
      return;
    }
    const target = e.target as HTMLElement;
    const pop = popRef.current;
    const inPop = Boolean(pop?.contains(target));
    const node = nodeOf(open);
    if (e.key === "Escape") {
      // Closes the popover before anything else acts on Escape; from inside it, back to the node.
      e.preventDefault();
      e.stopPropagation();
      setOpen(null);
      if (inPop && node) {
        quietFocus.current = true;
        node.focus();
        quietFocus.current = false;
      }
      return;
    }
    if (e.key !== "Tab" || e.ctrlKey || e.metaKey || e.altKey || !pop || !node) {
      return;
    }
    const items = Array.from(pop.querySelectorAll<HTMLElement>(FOCUSABLE));
    // From the node, or from the strip name that opened it.
    const opener =
      target === node ||
      (target.classList.contains("sfx-eq-band-name") && target.getAttribute("aria-pressed") === "true");
    if (opener && !e.shiftKey && items.length > 0 && getComputedStyle(pop).visibility !== "hidden") {
      // The popover follows its node in Tab order, though it is drawn in the page body.
      e.preventDefault();
      items[0].focus();
    } else if (inPop && e.shiftKey && target === items[0]) {
      e.preventDefault();
      quietFocus.current = true;
      node.focus();
      quietFocus.current = false;
    } else if (inPop && !e.shiftKey && target === items[items.length - 1]) {
      e.preventDefault();
      setOpen(null);
      nextTabbable(node, pop)?.focus();
    }
  };

  return (
    <div ref={rootRef} className="sfx-eq-module" onKeyDown={onKeyDown}>
      <div className="sfx-eq-strip" role="group" aria-label="EQ bands">
        {EQ_BAND_IDS.map((id) => {
          const on = eq[id].on;
          return (
            <div
              key={id}
              className={`sfx-eq-band ${open === id ? "active" : ""} ${on ? "" : "off"}`}
            >
              <button
                type="button"
                className="sfx-eq-band-name"
                aria-pressed={open === id}
                aria-label={`Select ${EQ_BAND_NAMES[id]} band`}
                title={EQ_BAND_NAMES[id]}
                onClick={() => setOpen((o) => (o === id ? null : id))}
              >
                {EQ_BAND_SHORT[id]}
              </button>
              <button
                type="button"
                role="switch"
                aria-checked={on}
                aria-label={`${EQ_BAND_NAMES[id]} band on`}
                className="sfx-eq-power"
                onClick={() => setEq((s) => ({ ...s, [id]: { ...s[id], on: !s[id].on } }))}
              >
                <Power size={12} />
              </button>
            </div>
          );
        })}
      </div>
      <EqGraph
        eq={eq}
        setEq={setEq}
        selected={open}
        onSelect={onNodeSelect}
        sampleRate={sampleRate}
        inputChannels={inputChannels}
        inputStart={inputStart}
        inputEnd={inputEnd}
        isPlaying={isPlaying}
        getInputPosition={getInputPosition}
      />
      {open && (
        <EqBandPopover
          eq={eq}
          id={open}
          setEq={setEq}
          sampleRate={sampleRate}
          getNode={() => nodeOf(open)}
          getGraph={getGraph}
          getClip={getClip}
          onGone={() => setOpen(null)}
          popRef={popRef}
        />
      )}
    </div>
  );
};
