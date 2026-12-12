import React from "react";
import { DsRange } from "../../components/DsRange";
import { VariationSpec } from "../audio/fxClient";
import { LabelWithTip } from "./LabelWithTip";

interface VariationControlsProps {
  varSpec: VariationSpec;
  defaults: VariationSpec;
  onChange: (patch: Partial<VariationSpec>) => void;
  onReset: () => void;
}

type NumKey = {
  [K in keyof VariationSpec]: VariationSpec[K] extends number ? K : never;
}[keyof VariationSpec];

interface SliderDef {
  key: NumKey;
  label: string;
  tip: string;
  max: number;
  step: number;
  scale?: "linear" | "quad";
  format: (v: number) => string;
}

/** Travel of the slider positions on a "quad" row. */
const SLIDER_STEPS = 1000;

const spread = (unit: string, digits: number) => (v: number) =>
  v === 0 ? "Off" : `±${v.toFixed(digits)} ${unit}`;

const SPREAD: SliderDef[] = [
  {
    key: "pitch_cents",
    label: "Pitch",
    tip: "How far apart the takes' pitches are, in cents (100 is a semitone). Differences below about 10 cents are hard to hear.",
    max: 1200,
    step: 5,
    scale: "quad",
    format: spread("cents", 0),
  },
  {
    key: "movement_cents",
    label: "Movement",
    tip: "A slow pitch bend over the body of each take, after the hit. Suits whooshes and textures more than impacts.",
    max: 300,
    step: 5,
    scale: "quad",
    format: spread("cents", 0),
  },
  {
    key: "level_db",
    label: "Level",
    tip: "How far apart the takes' levels are. Differences below about 1 dB are hard to hear.",
    max: 6,
    step: 0.1,
    format: spread("dB", 1),
  },
  {
    key: "tone_db",
    label: "Tone",
    tip: "How far each take tilts brighter or darker. Louder takes lean brighter, as a harder hit does.",
    max: 9,
    step: 0.1,
    format: spread("dB", 1),
  },
];

const HIT_AND_TAIL: SliderDef[] = [
  {
    key: "attack_db",
    label: "Attack",
    tip: "The level of the first 30 ms against the rest, so the hit of each take lands a little harder or softer.",
    max: 9,
    step: 0.1,
    format: spread("dB", 1),
  },
  {
    key: "timing_ms",
    label: "Timing",
    tip: "Moves the body a few ms against the hit, as layers of a real sound never line up exactly.",
    max: 10,
    step: 0.1,
    format: spread("ms", 1),
  },
  {
    key: "tail_pct",
    label: "Tail",
    tip: "Gives each take's tail its own fine structure at the same level and tone, so takes that overlap do not comb against each other.",
    max: 100,
    step: 1,
    format: (v) => (v === 0 ? "Off" : `${Math.round(v)}%`),
  },
];

const STYLES = [
  [
    "natural",
    "Natural",
    "Pitch and length move together, as with a lighter or heavier object",
  ],
  [
    "fixed_length",
    "Fixed length",
    "Every take keeps the source's length; the hit is never stretched",
  ],
] as const;

/** Variations page: the two cards that set how far the takes spread. */
export const VariationControls: React.FC<VariationControlsProps> = ({
  varSpec,
  defaults,
  onChange,
  onReset,
}) => {
  const row = (d: SliderDef) => {
    // "quad" sliders spend more of their travel near zero, where the useful spreads are.
    const quad = d.scale === "quad";
    const pos = quad ? Math.sqrt(varSpec[d.key] / d.max) * SLIDER_STEPS : varSpec[d.key];
    const toValue = (p: number): number => {
      const v = quad ? d.max * (p / SLIDER_STEPS) ** 2 : p;
      return Math.round(v / d.step) * d.step;
    };
    return (
      <div key={d.key} className="sfx-rack-row">
        <LabelWithTip label={d.label} tip={d.tip} />
        <div className="sfx-rack-control-inline">
          <DsRange
            aria-label={d.label}
            aria-valuetext={d.format(varSpec[d.key])}
            min={0}
            max={quad ? SLIDER_STEPS : d.max}
            step={quad ? 1 : d.step}
            value={pos}
            onChange={(e) => onChange({ [d.key]: toValue(Number(e.target.value)) } as Partial<VariationSpec>)}
            onReset={() => onChange({ [d.key]: defaults[d.key] } as Partial<VariationSpec>)}
          />
          <span className="sfx-val-readout ds-tnum">{d.format(varSpec[d.key])}</span>
        </div>
      </div>
    );
  };
  return (
    <>
      <section className="sfx-rack-card sfx-var-card">
        <div className="sfx-rack-card-head">
          <span className="ds-panel-title">Spread</span>
          <div className="ds-segmented" role="group" aria-label="Pitch style">
            {STYLES.map(([style, label, title]) => (
              <button
                key={style}
                type="button"
                onClick={() => onChange({ pitch_style: style })}
                className={`ds-segmented-item ${varSpec.pitch_style === style ? "active" : ""}`}
                aria-pressed={varSpec.pitch_style === style}
                title={title}
              >
                {label}
              </button>
            ))}
          </div>
        </div>
        <div className="sfx-rack-fields">{SPREAD.map(row)}</div>
      </section>

      <section className="sfx-rack-card sfx-var-card">
        <div className="sfx-rack-card-head">
          <span className="ds-panel-title">Hit &amp; tail</span>
          <button
            type="button"
            onClick={onReset}
            className="ds-btn ds-btn-ghost ds-btn-sm"
            title="Put every variation setting back to its default"
          >
            Reset
          </button>
        </div>
        <div className="sfx-rack-fields">{HIT_AND_TAIL.map(row)}</div>
      </section>
    </>
  );
};
