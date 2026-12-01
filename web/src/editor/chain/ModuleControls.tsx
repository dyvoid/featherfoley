import React from "react";
import { DsKnob } from "../../components/DsKnob";
import { formatParam } from "./describe";
import type { ChainModule } from "./model";
import { resolveSchema, type ModuleDef, type ParamSchema } from "./registry";

/**
 * A module's controls, generated from its parameter schema: numbers are knobs (with preset
 * buttons when the schema offers presets), booleans switches, choices segmented groups. The
 * controls fill columns top to bottom and the card is as wide as its columns, so a one-knob
 * module stays narrow in the sideways-scrolling chain. Nested objects (the EQ's bands) need a
 * hand-built card.
 */

interface ModuleControlsProps {
  def: ModuleDef;
  module: ChainModule;
  /** Replace the parameters; `key` names the control, so one drag is one undo step. */
  onChange: (params: Record<string, unknown>, key: string) => void;
}

const titleOf = (key: string, s: ParamSchema) => s.title ?? key;
const isKnob = (s: ParamSchema) => (s.type === "number" || s.type === "integer") && !s.enum;

export const ModuleControls: React.FC<ModuleControlsProps> = ({ def, module, onChange }) => {
  const entries = Object.entries(def.params.properties).map(
    ([key, raw]) => [key, resolveSchema(def, raw)] as const
  );
  if (entries.length === 0) {
    return <p className="sfx-module-card-empty">No settings: its switch turns it on or off.</p>;
  }
  const set = (key: string, v: unknown) => onChange({ ...module.params, [key]: v }, key);
  // Grouped by kind: knobs (with their presets) fill columns of three; switches stack in one
  // column; each choice is a column of its own.
  const knobCells: React.ReactNode[] = [];
  const switches: React.ReactNode[] = [];
  const choices: React.ReactNode[] = [];
  const cells = knobCells;
  for (const [key, s] of entries) {
    const label = titleOf(key, s);
    if (isKnob(s)) {
      const min = Number(s.minimum ?? 0);
      const max = Number(s.maximum ?? 1);
      const value = Number(module.params[key] ?? s.default ?? min);
      cells.push(
        <div key={key} className="sfx-module-cell">
          <DsKnob
            label={label}
            value={value}
            min={min}
            max={max}
            step={s.step}
            scale={s.scale}
            defaultValue={Number(s.default ?? min)}
            format={(v) => formatParam(s, v)}
            onChange={(v) => set(key, v)}
          />
        </div>
      );
      if (s.presets?.length) {
        cells.push(
          <div key={`${key}-presets`} className="sfx-module-cell">
            <div className="ds-segmented sfx-module-presets" role="group" aria-label={`${label} presets`}>
              {s.presets.map((p) => (
                <button
                  key={p}
                  type="button"
                  aria-pressed={value === p}
                  className={`ds-segmented-item ${value === p ? "active" : ""}`}
                  onClick={() => set(key, p)}
                >
                  {formatParam(s, p)}
                </button>
              ))}
            </div>
          </div>
        );
      }
    } else if (s.type === "boolean") {
      const on = Boolean(module.params[key] ?? s.default);
      switches.push(
        <div key={key}>
          <button
            type="button"
            role="switch"
            aria-checked={on}
            className="ds-switch-item sfx-module-switch"
            onClick={() => set(key, !on)}
          >
            <span className={`ds-switch-track ${on ? "on" : ""}`}>
              <span className="ds-switch-thumb" />
            </span>
            <span className="ds-switch-label">{label}</span>
          </button>
        </div>
      );
    } else if (s.enum) {
      const current = module.params[key] ?? s.default;
      choices.push(
        <div key={key} className="sfx-module-cell sfx-module-choice">
          <span className="sfx-module-choice-label">{label}</span>
          <div className="ds-segmented sfx-module-options" role="group" aria-label={label}>
            {s.enum.map((opt) => (
              <button
                key={String(opt)}
                type="button"
                aria-pressed={current === opt}
                className={`ds-segmented-item ${current === opt ? "active" : ""}`}
                onClick={() => set(key, opt)}
              >
                {s.labels?.[String(opt)] ?? String(opt)}
              </button>
            ))}
          </div>
        </div>
      );
    }
  }
  return (
    <div className="sfx-module-controls">
      {knobCells.length > 0 && <div className="sfx-module-knob-grid">{knobCells}</div>}
      {switches.length > 0 && <div className="sfx-module-switches">{switches}</div>}
      {choices}
    </div>
  );
};
