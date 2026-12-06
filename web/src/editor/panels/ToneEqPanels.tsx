import React, { useCallback, useEffect, useRef, useState } from "react";
import { Power } from "lucide-react";
import { EQ_BAND_IDS, EqBandId, EqSpec } from "../audio/eq";
import { EQ_BAND_NAMES, EQ_BAND_SHORT, EqGraph } from "../EqGraph";
import { EqBandPopover } from "./EqBandPopover";

interface EqCardHeadProps {
  isPlaying: boolean;
}

/** The EQ card header's extra, between its title and its Presets: the spectrum legend. */
export const EqCardHead: React.FC<EqCardHeadProps> = ({ isPlaying }) => (
  <div className="sfx-eq-head">
    <span className="sfx-eq-legend sfx-rack-hint">
      <i className="in" />
      In
      <i className="out" />
      Out
      <span>· {isPlaying ? "live" : "clip average"}</span>
    </span>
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
    () => rootRef.current?.closest<HTMLElement>(".sfx-module-card-main") ?? null,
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
