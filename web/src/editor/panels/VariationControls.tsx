import React from "react";
import { DsRange } from "../../components/DsRange";
import { VariationSpec } from "../audio/fxClient";
import { LabelWithTip } from "./LabelWithTip";

interface VariationControlsProps {
  varSpec: VariationSpec;
  onChange: (patch: Partial<VariationSpec>) => void;
  onReset: () => void;
}

interface CheckProps {
  checked: boolean;
  label: string;
  onToggle: () => void;
}

const Check: React.FC<CheckProps> = ({ checked, label, onToggle }) => (
  <label
    role="checkbox"
    aria-checked={checked}
    tabIndex={0}
    className="ds-check"
    onKeyDown={(e) => {
      if (e.key === " " || e.key === "Enter") {
        e.preventDefault();
        if (!e.repeat) {
          e.currentTarget.click();
        }
      }
    }}
    onClick={onToggle}
  >
    <div className={`ds-checkbox ${checked ? "on" : ""}`}>
      {checked && <div className="ds-checkbox-inner" />}
    </div>
    <span className="ds-check-label" style={{ fontSize: "var(--font-size-xs)" }}>
      {label}
    </span>
  </label>
);

interface PercentRowProps {
  label: string;
  tip: string;
  value: number;
  max: number;
  readout: string;
  onChange: (v: number) => void;
  min?: number;
}

const SliderRow: React.FC<PercentRowProps> = ({
  label,
  tip,
  value,
  max,
  readout,
  onChange,
  min = 0,
}) => (
  <div className="sfx-rack-row">
    <LabelWithTip label={label} tip={tip} />
    <div className="sfx-rack-control-inline">
      <DsRange
        aria-label={label}
        min={min}
        max={max}
        step={1}
        value={value}
        onChange={(e) => onChange(Number(e.target.value))}
      />
      <span className="sfx-val-readout ds-tnum">{readout}</span>
    </div>
  </div>
);

/** Variations page: the two cards that shape how takes differ. */
export const VariationControls: React.FC<VariationControlsProps> = ({
  varSpec,
  onChange,
  onReset,
}) => {
  const set =
    <K extends keyof VariationSpec>(key: K) =>
    (v: VariationSpec[K]) =>
      onChange({ [key]: v } as Partial<VariationSpec>);
  return (
    <>
      {/* Pitch, Drift & Volume */}
      <section className="sfx-rack-card">
        <div className="sfx-rack-card-head">
          <span className="ds-panel-title">Pitch &amp; Movement</span>
          <div className="ds-segmented" role="group" aria-label="Variation mode">
            {(
              [
                ["foley", "Foley"],
                ["melodic", "Melodic"],
              ] as const
            ).map(([m, label]) => (
              <button
                key={m}
                type="button"
                onClick={() => set("mode")(m)}
                className={`ds-segmented-item ${varSpec.mode === m ? "active" : ""}`}
                title={
                  m === "foley"
                    ? "Foley mode: continuous pitch shifts and organic internal movement"
                    : "Melodic mode: keeps takes in key at low settings, or snaps to musical scale steps at high settings"
                }
              >
                {label}
              </button>
            ))}
          </div>
        </div>

        <div className="sfx-rack-fields">
          <SliderRow
            label="Pitch shift"
            tip="Shifts the overall pitch of each take up or down (evenly spread across your takes so no two sound identical). Great for footsteps, impacts, and weapons."
            value={varSpec.pitch_shift}
            max={100}
            readout={`${varSpec.pitch_shift}%`}
            onChange={set("pitch_shift")}
          />
          <SliderRow
            label="Pitch drift"
            tip="Bends pitch and speed dynamically over time along a smooth curve (amber line) without changing the total length of the sound. Ideal for whooshes, creaks, vocals, and textures."
            value={varSpec.drift_amount}
            max={100}
            readout={`${varSpec.drift_amount}%`}
            onChange={set("drift_amount")}
          />
          <SliderRow
            label="Volume swell"
            tip="Varies the loudness contour over time (teal line) as well as the overall hit strength of each take."
            value={varSpec.volume_amount}
            max={100}
            readout={`${varSpec.volume_amount}%`}
            onChange={set("volume_amount")}
          />
          <SliderRow
            label="Curve complexity"
            tip="Number of random inflection points along the Pitch drift and Volume swell curves (2 = slow gentle bend, 16 = fast wobbly movement)."
            value={varSpec.control_points}
            min={2}
            max={16}
            readout={`${varSpec.control_points} pts`}
            onChange={set("control_points")}
          />
          <div className="sfx-rack-row">
            <Check
              checked={varSpec.link_pitch_and_volume}
              label="Link pitch & volume movement"
              onToggle={() => set("link_pitch_and_volume")(!varSpec.link_pitch_and_volume)}
            />
          </div>
        </div>
      </section>

      {/* Tone, Protection & Character */}
      <section className="sfx-rack-card">
        <div className="sfx-rack-card-head">
          <span className="ds-panel-title">Tone, Timing &amp; Protection</span>
          <button
            type="button"
            onClick={onReset}
            className="ds-btn ds-btn-ghost ds-btn-sm"
            title="Put every variation setting back to its default"
          >
            Reset
          </button>
        </div>

        <div className="sfx-rack-fields">
          <SliderRow
            label="Tone variation"
            tip="Controls how much EQ color (brightness, warmth, and resonant body) varies per take. Harder hits are naturally brighter; set to 0% for zero EQ change."
            value={varSpec.tone_spread}
            max={100}
            readout={`${varSpec.tone_spread}%`}
            onChange={set("tone_spread")}
          />
          <SliderRow
            label="Attack punch"
            tip="Subtly varies the crispness and snap of the first 30ms of each take so rapid-fire footsteps or weapon hits never sound robotic ('machine-gun effect')."
            value={varSpec.attack_snap}
            max={100}
            readout={`${varSpec.attack_snap}%`}
            onChange={set("attack_snap")}
          />
          <SliderRow
            label="Length variation"
            tip="How much shorter or longer each take may be. The pitch does not change. Set to 0% when variations must stay locked to an exact animation length."
            value={varSpec.length_spread_pct}
            max={25}
            readout={`±${varSpec.length_spread_pct}%`}
            onChange={set("length_spread_pct")}
          />

          <div className="sfx-rack-row">
            <LabelWithTip
              label="Protect start / end"
              tip="Fades the internal Pitch drift and Volume swell in at the start and out at the end so your initial impact stays untouched and your tail/loop end stays anchored."
            />
            <div className="sfx-rack-control-inline">
              <DsRange
                aria-label="Protect start"
                min={0}
                max={50}
                step={1}
                value={varSpec.protect_start_pct}
                onChange={(e) => set("protect_start_pct")(Number(e.target.value))}
                title={`Protect start: ${varSpec.protect_start_pct}%`}
              />
              <DsRange
                aria-label="Protect end"
                min={0}
                max={50}
                step={1}
                value={varSpec.protect_end_pct}
                onChange={(e) => set("protect_end_pct")(Number(e.target.value))}
                title={`Protect end: ${varSpec.protect_end_pct}%`}
              />
              <span className="sfx-val-readout ds-tnum">
                {varSpec.protect_start_pct}% / {varSpec.protect_end_pct}%
              </span>
            </div>
          </div>

          <div className="sfx-rack-row">
            <Check
              checked={varSpec.preserve_formants}
              label="Preserve natural body when pitching (Formants)"
              onToggle={() => set("preserve_formants")(!varSpec.preserve_formants)}
            />
          </div>
        </div>
      </section>
    </>
  );
};
