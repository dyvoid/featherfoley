import React, { useEffect, useLayoutEffect, useState } from "react";
import { createPortal } from "react-dom";
import { Power } from "lucide-react";
import { DsKnob } from "../../components/DsKnob";
import {
  clampCutBand,
  clampToneBand,
  DEFAULT_EQ_SPEC,
  eqEffectiveHz,
  eqMaxHz,
  EQ_MAX_GAIN_DB,
  EQ_MIN_HZ,
  EQ_SLOPES,
  EqBandId,
  EqSpec,
  EqToneBand,
  eqQRange,
  isCutBand,
} from "../audio/eq";
import { EQ_BAND_NAMES, formatDb, formatHz } from "../EqGraph";

/** A typed frequency: "1.2k", "1200", "1,200", "1200 Hz", "1,2 kHz". */
export function parseHz(text: string): number | null {
  let t = text.trim().toLowerCase();
  // A comma before exactly three digits and no "k" groups thousands; otherwise it is a decimal point.
  t = /^\d{1,3}(,\d{3})+(\D|$)/.test(t) && !t.includes("k") ? t.replace(/,/g, "") : t.replace(",", ".");
  const n = parseFloat(t);
  if (!Number.isFinite(n)) {
    return null;
  }
  return /\d\s*k/.test(t) ? n * 1000 : n;
}

/** Space between the popover and its node, and to the window edge (px). */
const NODE_GAP = 6;
const EDGE_MARGIN = 8;

interface Placement {
  left: number;
  top: number;
  hidden: boolean;
}

/**
 * Where the popover goes, in viewport pixels: above its node when that fits inside the part of
 * the graph in view, else below, else on whichever side of the node has more room in the window. It never covers
 * its own node. Horizontally it centres on the node and stays inside the graph. Hidden while
 * the node is scrolled out of the card.
 */
function place(node: DOMRect, graph: DOMRect, clip: DOMRect, w: number, h: number): Placement {
  const cx = node.left + node.width / 2;
  const cy = node.top + node.height / 2;
  const hidden = cx < clip.left || cx > clip.right || cy < clip.top || cy > clip.bottom;
  const above = node.top - NODE_GAP - h;
  const below = node.bottom + NODE_GAP;
  // The part of the graph in view: the card body may have scrolled some of it away.
  const viewTop = Math.max(graph.top, clip.top);
  const viewBottom = Math.min(graph.bottom, clip.bottom);
  let top: number;
  if (above >= viewTop) {
    top = above;
  } else if (below + h <= viewBottom) {
    top = below;
  } else {
    top = node.top > window.innerHeight - node.bottom ? above : below;
  }
  top = Math.min(Math.max(top, EDGE_MARGIN), window.innerHeight - h - EDGE_MARGIN);
  let left = Math.min(Math.max(cx - w / 2, graph.left), graph.right - w);
  left = Math.min(Math.max(left, EDGE_MARGIN), window.innerWidth - w - EDGE_MARGIN);
  return { left, top, hidden };
}

interface EqBandPopoverProps {
  eq: EqSpec;
  id: EqBandId;
  setEq: React.Dispatch<React.SetStateAction<EqSpec>>;
  sampleRate: number;
  /** The band's node in the graph, the graph box, and the scrolling card body around it. */
  getNode: () => HTMLElement | null;
  getGraph: () => HTMLElement | null;
  getClip: () => HTMLElement | null;
  popRef: React.RefObject<HTMLDivElement>;
  /** The node is no longer on screen (the Library tab or the module picker took its place). */
  onGone: () => void;
}

/**
 * One band's settings beside its node: type (or slope), on/off and knobs for frequency, gain
 * and Q. Drawn in the page body at a fixed position, so the card's scrolling cannot clip it,
 * and it follows the node as it moves. Keyboard handling (Tab in and out, Escape) is the EQ
 * card's, in ToneEqPanels.
 */
export const EqBandPopover: React.FC<EqBandPopoverProps> = ({
  eq,
  id,
  setEq,
  sampleRate,
  getNode,
  getGraph,
  getClip,
  popRef,
  onGone,
}) => {
  const [pos, setPos] = useState<Placement | null>(null);
  const [tick, setTick] = useState(0);

  // Follow scrolling and resizing anywhere above the card.
  useEffect(() => {
    let raf = 0;
    const later = () => {
      window.cancelAnimationFrame(raf);
      raf = window.requestAnimationFrame(() => setTick((t) => t + 1));
    };
    window.addEventListener("scroll", later, true);
    window.addEventListener("resize", later);
    const graph = getGraph();
    const ro = new ResizeObserver(later);
    if (graph) {
      ro.observe(graph);
    }
    return () => {
      window.cancelAnimationFrame(raf);
      window.removeEventListener("scroll", later, true);
      window.removeEventListener("resize", later);
      ro.disconnect();
    };
  }, [getGraph]);

  // Re-place after every render: the node moves with every change to the band.
  useLayoutEffect(() => {
    const node = getNode();
    const graph = getGraph();
    const pop = popRef.current;
    if (!node || !graph || !pop) {
      return;
    }
    const clip = getClip()?.getBoundingClientRect() ?? graph.getBoundingClientRect();
    // A hidden card (the picker in its place, the Library tab in front) has no boxes.
    if (node.getClientRects().length === 0) {
      onGone();
      return;
    }
    const placed = place(
      node.getBoundingClientRect(),
      graph.getBoundingClientRect(),
      clip,
      pop.offsetWidth,
      pop.offsetHeight
    );
    const next = placed;
    setPos((p) =>
      p && p.left === next.left && p.top === next.top && p.hidden === next.hidden ? p : next
    );
  });
  void tick;

  const name = EQ_BAND_NAMES[id];
  const band = eq[id];
  const hz = eqEffectiveHz(eq, id, sampleRate);
  const maxHz = eqMaxHz(id, sampleRate);
  const setFreq = (f: number) =>
    setEq((s) =>
      isCutBand(id)
        ? { ...s, [id]: clampCutBand({ ...s[id], freqHz: f }, maxHz) }
        : { ...s, [id]: clampToneBand({ ...s[id], freqHz: f }, maxHz) }
    );
  const freqKnob = (
    <DsKnob
      label={isCutBand(id) ? "Cutoff" : "Freq"}
      value={hz}
      min={EQ_MIN_HZ}
      max={maxHz}
      scale="log"
      defaultValue={Math.min(DEFAULT_EQ_SPEC[id].freqHz, maxHz)}
      onChange={setFreq}
      format={formatHz}
      parse={parseHz}
    />
  );

  let choice: React.ReactNode = null;
  let knobs: React.ReactNode;
  if (isCutBand(id)) {
    const cut = eq[id];
    choice = (
      <div className="ds-segmented sfx-eq-pop-seg" role="group" aria-label={`${name} slope`}>
        {EQ_SLOPES.map((slope) => (
          <button
            key={slope}
            type="button"
            aria-pressed={cut.slope === slope}
            className={`ds-segmented-item ${cut.slope === slope ? "active" : ""}`}
            onClick={() => setEq((s) => ({ ...s, [id]: { ...s[id], slope } }))}
          >
            {slope}
          </button>
        ))}
        <span className="sfx-eq-pop-unit">dB/oct</span>
      </div>
    );
    knobs = freqKnob;
  } else {
    const tone = eq[id];
    const [qMin, qMax] = eqQRange(tone);
    const setTone = (patch: Partial<EqToneBand>) =>
      setEq((s) => ({ ...s, [id]: clampToneBand({ ...(s[id] as EqToneBand), ...patch }) }));
    if (id !== "mid") {
      choice = (
        <div className="ds-segmented sfx-eq-pop-seg" role="group" aria-label={`${name} filter type`}>
          {(["bell", "shelf"] as const).map((type) => (
            <button
              key={type}
              type="button"
              aria-pressed={tone.type === type}
              className={`ds-segmented-item ${tone.type === type ? "active" : ""}`}
              onClick={() => setTone({ type })}
            >
              {type === "bell" ? "Bell" : "Shelf"}
            </button>
          ))}
        </div>
      );
    }
    knobs = (
      <>
        {freqKnob}
        <DsKnob
          label="Gain"
          value={tone.gainDb}
          min={-EQ_MAX_GAIN_DB}
          max={EQ_MAX_GAIN_DB}
          step={0.1}
          defaultValue={0}
          onChange={(gainDb) => setTone({ gainDb })}
          format={formatDb}
        />
        <DsKnob
          label="Q"
          value={tone.q}
          min={qMin}
          max={qMax}
          scale="log"
          defaultValue={(DEFAULT_EQ_SPEC[id] as EqToneBand).q}
          onChange={(q) => setTone({ q })}
          format={(q) => q.toFixed(2)}
        />
      </>
    );
  }

  return createPortal(
    <div
      ref={popRef}
      role="dialog"
      aria-label={`${name} band`}
      className={`sfx-eq-pop ${band.on ? "" : "off"}`}
      // A press on its background keeps focus where it is (Escape and Tab stay with the card).
      onMouseDown={(e) => {
        if (!(e.target as Element).closest("button, input, [tabindex]")) {
          e.preventDefault();
        }
      }}
      style={
        pos && !pos.hidden ? { left: pos.left, top: pos.top } : { left: 0, top: 0, visibility: "hidden" }
      }
    >
      <div className="sfx-eq-pop-head">
        <span className="sfx-eq-pop-name">{name}</span>
        {choice}
        <button
          type="button"
          role="switch"
          aria-checked={band.on}
          aria-label="Band on"
          title={band.on ? "Turn the band off" : "Turn the band on"}
          className="sfx-eq-power sfx-eq-pop-power"
          onClick={() => setEq((s) => ({ ...s, [id]: { ...s[id], on: !s[id].on } }))}
        >
          <Power size={12} />
        </button>
      </div>
      <div className="sfx-eq-pop-knobs">{knobs}</div>
    </div>,
    document.body
  );
};
