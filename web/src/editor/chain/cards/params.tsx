/**
 * Building blocks for module cards: each control takes its range, default, unit, title and
 * tooltip from the module's parameter schema (the backend is the one source of those), and
 * the card decides the layout. Also the level readout every card can show.
 */

import React from "react";
import { DsKnob } from "../../../components/DsKnob";
import { Tip } from "../../../components/Tip";
import type { FxModuleInfo } from "../../audio/fxClient";
import { formatParam } from "../describe";
import type { ChainModule } from "../model";
import { resolveSchema, type ModuleDef, type ParamSchema } from "../registry";

export interface CardProps {
  def: ModuleDef;
  module: ChainModule;
  /** Replace the parameters; `key` names the control, so one drag is one undo step. */
  onChange: (params: Record<string, unknown>, key: string) => void;
  /** What the module reported in the last render (levels in and out, and its own values). */
  info: FxModuleInfo | undefined;
  /** Channels of the sound and the length (s) of what reaches the module. */
  channels: number;
  inputSeconds: number;
}

export function schemaOf(def: ModuleDef, key: string): ParamSchema {
  const raw = def.params.properties[key];
  return raw ? resolveSchema(def, raw) : {};
}

export function valueOf<T>(p: CardProps, key: string, fallback: T): T {
  const v = p.module.params[key] ?? schemaOf(p.def, key).default;
  return (v === undefined ? fallback : v) as T;
}

/** Whether a control is shown: its `shown_when` conditions all hold (always, without any). */
export function isShown(p: CardProps, s: ParamSchema): boolean {
  return Object.entries(s.shown_when ?? {}).every(([key, want]) => valueOf(p, key, undefined) === want);
}

/** The module's parameters with the schema's defaults filled in (an older chain may lack one). */
export function paramsWithDefaults(p: CardProps): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const k of Object.keys(p.def.params.properties)) {
    out[k] = p.module.params[k] ?? schemaOf(p.def, k).default;
  }
  return out;
}

export function setParam(p: CardProps, key: string, v: unknown): void {
  p.onChange({ ...p.module.params, [key]: v }, key);
}

export const dbfs = (lin: number | undefined): string =>
  lin === undefined ? "–" : lin > 1e-6 ? `${(20 * Math.log10(lin)).toFixed(1)}` : "-∞";

export const ParamKnob: React.FC<{ p: CardProps; k: string }> = ({ p, k }) => {
  const s = schemaOf(p.def, k);
  const min = Number(s.minimum ?? 0);
  const max = Number(s.maximum ?? 1);
  return (
    <DsKnob
      label={s.title ?? k}
      tip={s.description}
      value={Number(valueOf(p, k, min))}
      min={min}
      max={max}
      step={s.step}
      scale={s.scale}
      defaultValue={Number(s.default ?? min)}
      format={(v) => formatParam(s, v)}
      onChange={(v) => setParam(p, k, v)}
    />
  );
};

export const ParamQuickValues: React.FC<{ p: CardProps; k: string }> = ({ p, k }) => {
  const s = schemaOf(p.def, k);
  const value = Number(valueOf(p, k, 0));
  if (!s.quick_values?.length) {
    return null;
  }
  return (
    <div className="ds-segmented sfx-module-quick-values" role="group" aria-label={`${s.title ?? k} presets`}>
      {s.quick_values.map((v) => (
        <button
          key={v}
          type="button"
          aria-pressed={value === v}
          className={`ds-segmented-item ${value === v ? "active" : ""}`}
          onClick={() => setParam(p, k, v)}
        >
          {formatParam(s, v)}
        </button>
      ))}
    </div>
  );
};

export const ParamSwitch: React.FC<{ p: CardProps; k: string; disabled?: boolean }> = ({
  p,
  k,
  disabled = false,
}) => {
  const s = schemaOf(p.def, k);
  const on = Boolean(valueOf(p, k, false));
  const label = s.title ?? k;
  return (
    <span className="sfx-param-switch-row">
      <button
        type="button"
        role="switch"
        aria-checked={on}
        aria-label={label}
        disabled={disabled}
        className="ds-switch-item sfx-module-switch"
        onClick={() => setParam(p, k, !on)}
      >
        <span className={`ds-switch-track ${on ? "on" : ""}`}>
          <span className="ds-switch-thumb" />
        </span>
        <span className="ds-switch-label">{label}</span>
      </button>
      {s.description && <Tip text={s.description} label={label} />}
    </span>
  );
};

export const ParamChoice: React.FC<{
  p: CardProps;
  k: string;
  /** A small picture drawn before each option's name. */
  icon?: (option: string) => React.ReactNode;
}> = ({ p, k, icon }) => {
  const s = schemaOf(p.def, k);
  const current = valueOf<unknown>(p, k, s.enum?.[0]);
  const label = s.title ?? k;
  return (
    <div className="sfx-module-choice">
      <span className="sfx-module-choice-label">
        {label}
        {s.description && <Tip text={s.description} label={label} />}
      </span>
      <div className="ds-segmented sfx-module-options" role="group" aria-label={label}>
        {(s.enum ?? []).map((opt) => (
          <button
            key={String(opt)}
            type="button"
            aria-pressed={current === opt}
            className={`ds-segmented-item ${current === opt ? "active" : ""}`}
            onClick={() => setParam(p, k, opt)}
          >
            {icon?.(String(opt))}
            {s.labels?.[String(opt)] ?? String(opt)}
          </button>
        ))}
      </div>
    </div>
  );
};

/** Peak going into and coming out of the module, from the last render. */
export const LevelInfo: React.FC<{ info: FxModuleInfo | undefined }> = ({ info }) => (
  <div className="sfx-level-info ds-tnum" title="Peak of the sound going into and coming out of this module (dBFS)">
    <span>
      In <b>{dbfs(info?.in_peak)}</b>
    </span>
    <span aria-hidden="true">→</span>
    <span>
      Out <b>{dbfs(info?.out_peak)}</b>
    </span>
    <span className="sfx-level-unit">dBFS</span>
  </div>
);
