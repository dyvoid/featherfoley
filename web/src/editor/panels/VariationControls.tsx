import React from "react";
import { DsKnob } from "../../components/DsKnob";
import { VariationSpec } from "../audio/fxClient";

interface VariationControlsProps {
  varSpec: VariationSpec;
  defaults: VariationSpec;
  onChange: (patch: Partial<VariationSpec>) => void;
  onReset: () => void;
}

type NumKey = {
  [K in keyof VariationSpec]: VariationSpec[K] extends number ? K : never;
}[keyof VariationSpec];

interface KnobDef {
  key: NumKey;
  label: string;
  tip: string;
  max: number;
  step: number;
  scale?: "linear" | "quad";
  format: (v: number) => string;
}

const spread = (unit: string, digits: number) => (v: number) =>
  v === 0 ? "Off" : `±${v.toFixed(digits)} ${unit}`;

const SPREAD: KnobDef[] = [
  {
    key: "pitch_cents",
    label: "Pitch",
    tip: "How far apart the takes' pitches are, in cents (100 is a semitone). Differences below about 10 cents are hard to hear.",
    max: 1200,
    step: 5,
    scale: "quad",
    format: spread("ct", 0),
  },
  {
    key: "movement_cents",
    label: "Movement",
    tip: "A slow pitch bend over the body of each take, after the hit. Suits whooshes and textures more than impacts.",
    max: 300,
    step: 5,
    scale: "quad",
    format: spread("ct", 0),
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

const HIT_AND_TAIL: KnobDef[] = [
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
  const knob = (d: KnobDef) => (
    <div key={d.key} className="sfx-module-cell">
      <DsKnob
        label={d.label}
        tip={d.tip}
        value={varSpec[d.key]}
        min={0}
        max={d.max}
        step={d.step}
        scale={d.scale}
        defaultValue={defaults[d.key]}
        format={d.format}
        onChange={(v) => onChange({ [d.key]: v } as Partial<VariationSpec>)}
      />
    </div>
  );
  return (
    <>
      <section className="sfx-rack-card">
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
        <div className="sfx-module-knob-grid sfx-var-knob-grid">{SPREAD.map(knob)}</div>
      </section>

      <section className="sfx-rack-card">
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
        <div className="sfx-module-knob-grid sfx-var-knob-grid">{HIT_AND_TAIL.map(knob)}</div>
      </section>
    </>
  );
};
