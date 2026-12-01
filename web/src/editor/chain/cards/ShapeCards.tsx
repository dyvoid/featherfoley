/** Cards of the shaping modules: Fades with curve previews, Reverse, and Utility. */

import React from "react";
import { fadeInGain, fadeOutGain, type FadeCurve } from "../../audio/loopdsp";
import {
  ParamChoice,
  ParamKnob,
  ParamSwitch,
  valueOf,
  type CardProps,
} from "./params";

/** A fade-in's shape, small, for the curve choice. */
const CurveIcon: React.FC<{ curve: string }> = ({ curve }) => {
  const pts: string[] = [];
  for (let i = 0; i <= 16; i++) {
    const t = i / 16;
    pts.push(`${(t * 20).toFixed(1)},${(14 - fadeInGain(curve as FadeCurve, t) * 12).toFixed(1)}`);
  }
  return (
    <svg className="sfx-curve-icon" viewBox="0 0 20 15" aria-hidden="true">
      <polyline points={pts.join(" ")} />
    </svg>
  );
};

/** The level over the whole sound with these fades: where they start, end and overlap. */
const FadeEnvelope: React.FC<{ inMs: number; outMs: number; curve: FadeCurve; seconds: number }> = ({
  inMs,
  outMs,
  curve,
  seconds,
}) => {
  const W = 176;
  const H = 40;
  const total = Math.max(0.001, seconds);
  const fi = Math.min(1, inMs / 1000 / total);
  const fo = Math.min(1, outMs / 1000 / total);
  const pts: string[] = [];
  for (let i = 0; i <= 88; i++) {
    const x = i / 88;
    let g = 1;
    if (fi > 0 && x < fi) g *= fadeInGain(curve, x / fi);
    if (fo > 0 && x > 1 - fo) g *= fadeOutGain(curve, (x - (1 - fo)) / fo);
    pts.push(`${(x * W).toFixed(1)},${(H - 2 - g * (H - 4)).toFixed(1)}`);
  }
  return (
    <figure className="sfx-fade-envelope">
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Level over the sound with these fades">
        <rect className="sfx-graph-frame" x="0.5" y="0.5" width={W - 1} height={H - 1} />
        <polyline className="sfx-graph-curve" points={pts.join(" ")} />
      </svg>
      <figcaption className="ds-tnum">
        <span>0 s</span>
        <span>{total.toFixed(2)} s</span>
      </figcaption>
    </figure>
  );
};

export const FadesCard: React.FC<CardProps> = (p) => {
  const curve = valueOf<FadeCurve>(p, "curve", "cosine");
  return (
    <div className="sfx-card-layout">
      <div className="sfx-card-row">
        <div className="sfx-card-col">
          <ParamKnob p={p} k="fade_in_ms" />
          <ParamKnob p={p} k="fade_out_ms" />
        </div>
        <ParamChoice p={p} k="curve" icon={(c) => <CurveIcon curve={c} />} />
      </div>
      <FadeEnvelope
        inMs={Number(valueOf(p, "fade_in_ms", 0))}
        outMs={Number(valueOf(p, "fade_out_ms", 0))}
        curve={curve}
        seconds={p.inputSeconds}
      />
    </div>
  );
};

export const ReverseCard: React.FC<CardProps> = (p) => (
  <div className="sfx-card-layout sfx-card-text">
    <p>{p.def.description}</p>
    <p className="sfx-card-hint">
      Order matters: Reverse, then a reverb, then Reverse again gives a swell into the sound.
    </p>
  </div>
);

/** Correlation from -1 (out of phase) to +1 (mono), going in (faint) and coming out. */
const CorrelationMeter: React.FC<{ before?: number; after?: number }> = ({ before, after }) => {
  const at = (c: number) => `${((Math.max(-1, Math.min(1, c)) + 1) / 2) * 100}%`;
  const sign = (c: number) => `${c >= 0 ? "+" : ""}${c.toFixed(2)}`;
  return (
    <div className="sfx-correlation">
      <div
        className="sfx-correlation-bar"
        role="img"
        aria-label={
          after === undefined
            ? "Correlation not measured yet"
            : `Correlation ${before !== undefined ? `${sign(before)} in, ` : ""}${sign(after)} out`
        }
      >
        <span className="sfx-correlation-zero" />
        {before !== undefined && <span className="sfx-correlation-mark in" style={{ left: at(before) }} />}
        {after !== undefined && <span className="sfx-correlation-mark out" style={{ left: at(after) }} />}
      </div>
      <div className="sfx-correlation-scale ds-tnum">
        <span>-1</span>
        <span>0</span>
        <span>+1</span>
      </div>
      <div className="sfx-card-note ds-tnum">
        Correlation {before !== undefined ? `${sign(before)} → ` : ""}
        {after !== undefined ? sign(after) : "–"}
      </div>
    </div>
  );
};

export const UtilityCard: React.FC<CardProps> = (p) => {
  const mono = p.channels < 2;
  const sideMid = p.info?.side_mid_out;
  return (
    <div className="sfx-card-layout sfx-card-row">
      <div className="sfx-card-col">
        <span className="sfx-card-section">Offset &amp; polarity</span>
        <ParamSwitch p={p} k="dc_remove" />
        <ParamSwitch p={p} k="invert_left" />
        <ParamSwitch p={p} k="invert_right" disabled={mono} />
      </div>
      <div className="sfx-card-col">
        <span className="sfx-card-section">Stereo</span>
        {mono ? (
          <p className="sfx-card-hint">Mono sound: width and swap need two channels.</p>
        ) : (
          <>
            <ParamSwitch p={p} k="swap" />
            <ParamKnob p={p} k="width_pct" />
            <CorrelationMeter before={p.info?.correlation_in} after={p.info?.correlation_out} />
            {sideMid !== undefined && (
              <div className="sfx-card-note ds-tnum">Side / mid {sideMid.toFixed(2)}</div>
            )}
          </>
        )}
      </div>
    </div>
  );
};
