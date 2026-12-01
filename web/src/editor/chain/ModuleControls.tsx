import React from "react";
import { DsKnob } from "../../components/DsKnob";
import { formatParam } from "./describe";
import type { ChainModule } from "./model";
import { resolveSchema, type ModuleDef, type ParamSchema } from "./registry";

/**
 * A module's controls, generated from its parameter schema: numbers are knobs, booleans
 * switches, choices segmented groups. Nested objects (the EQ's bands) need a hand-built card.
 */

interface ModuleControlsProps {
  def: ModuleDef;
  module: ChainModule;
  /** Replace the parameters; `key` names the control, so one drag is one undo step. */
  onChange: (params: Record<string, unknown>, key: string) => void;
}

const titleOf = (key: string, s: ParamSchema) => s.title ?? key;

export const ModuleControls: React.FC<ModuleControlsProps> = ({ def, module, onChange }) => {
  const entries = Object.entries(def.params.properties).map(
    ([key, raw]) => [key, resolveSchema(def, raw)] as const
  );
  if (entries.length === 0) {
    return <p className="sfx-module-card-empty">No settings: its switch turns it on or off.</p>;
  }
  const set = (key: string, v: unknown) => onChange({ ...module.params, [key]: v }, key);
  const isKnob = (s: ParamSchema) => (s.type === "number" || s.type === "integer") && !s.enum;
  const knobs = entries.filter(([, s]) => isKnob(s));
  const others = entries.filter(([, s]) => !isKnob(s));
  return (
    <div className="sfx-module-controls">
      {knobs.length > 0 && (
        <div className="sfx-module-knobs">
          {knobs.map(([key, s]) => {
            const min = Number(s.minimum ?? 0);
            const max = Number(s.maximum ?? 1);
            const value = Number(module.params[key] ?? s.default ?? min);
            return (
              <DsKnob
                key={key}
                label={titleOf(key, s)}
                value={value}
                min={min}
                max={max}
                step={s.step}
                scale={s.scale}
                defaultValue={Number(s.default ?? min)}
                format={(v) => formatParam(s, v)}
                onChange={(v) => set(key, v)}
              />
            );
          })}
        </div>
      )}
      {others.map(([key, s]) => {
        const label = titleOf(key, s);
        if (s.type === "boolean") {
          const on = Boolean(module.params[key] ?? s.default);
          return (
            <button
              key={key}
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
          );
        }
        if (s.enum) {
          const current = module.params[key] ?? s.default;
          return (
            <div key={key} className="sfx-module-choice">
              <span className="sfx-module-choice-label">{label}</span>
              <div className="ds-segmented" role="group" aria-label={label}>
                {s.enum.map((opt) => (
                  <button
                    key={String(opt)}
                    type="button"
                    aria-pressed={current === opt}
                    className={`ds-segmented-item ${current === opt ? "active" : ""}`}
                    onClick={() => set(key, opt)}
                  >
                    {String(opt)}
                  </button>
                ))}
              </div>
            </div>
          );
        }
        return null;
      })}
    </div>
  );
};
