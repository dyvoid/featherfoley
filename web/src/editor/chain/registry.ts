/**
 * The backend's module registry (GET /api/fx/modules, ADR 0011): each module's type, version,
 * label and a JSON schema of its parameters. Generated cards build their controls from it.
 */

import type { LoopSpec, MonoMode, SplitSpec, VariationSpec } from "../audio/fxClient";
import type { OutputRange } from "./outputScale";

export interface ParamSchema {
  type?: "number" | "integer" | "boolean" | "string" | "object";
  title?: string;
  /** Help text, shown as the control's tooltip. */
  description?: string;
  default?: unknown;
  minimum?: number;
  maximum?: number;
  /** Extras the backend adds: display unit, knob scale and step ("quad": fine near the minimum). */
  unit?: string;
  scale?: "linear" | "log" | "quad";
  step?: number;
  /** Common values offered as buttons beside the control (this one parameter). */
  quick_values?: number[];
  /** Show the control only while these other parameters have these values. */
  shown_when?: Record<string, unknown>;
  enum?: (string | number)[];
  /** Display names for enum values. */
  labels?: Record<string, string>;
  $ref?: string;
  properties?: Record<string, ParamSchema>;
}

export interface ModulePreset {
  name: string;
  params: Record<string, unknown>;
}

export interface ModuleDef {
  type: string;
  version: number;
  label: string;
  description: string;
  /** Where the module picker files it; one of the registry's `categories`. */
  category: string;
  changes_length: boolean;
  /** Named settings for the card's Presets menu, every parameter filled in (ADR 0022). */
  presets: ModulePreset[];
  /** The Studio can play this module's delta: its input minus its output. */
  delta: boolean;
  /** A dynamics module: the backend measures its gain-reduction trace (POST /api/fx/trace). */
  trace: boolean;
  /** Static data its live indicators read (ADR 0029 decision 5), e.g. the de-esser's table. */
  tables: Record<string, unknown>;
  /** A Mix control blends the processed sound with the dry one (`mix_pct`, ADR 0031) and an
   * output gain follows it (`output_gain_db`, ADR 0045). The card's edge strip shows both with
   * the level change, never among the card's own controls. */
  mix: boolean;
  params: {
    title?: string;
    properties: Record<string, ParamSchema>;
    $defs?: Record<string, ParamSchema>;
  };
}

export interface Registry {
  modules: ModuleDef[];
  /** The module picker's categories in display order. */
  categories: string[];
  /** The Variations page's default settings. */
  variation_defaults: VariationSpec;
  /** The Split page's settings: each one's default and range. */
  split: Record<Exclude<keyof SplitSpec, "fade">, { default: number; min: number; max: number }> & {
    fade: { default: boolean };
  };
  /** The Loop page's default crossfade. */
  loop: LoopSpec;
  /** The Output fader's range (dB): its top, and the floor that means silence. */
  output_gain: OutputRange;
  /** The Output's channel switch: each mode with its label and help. */
  mono_modes: MonoModeOption[];
}

export interface MonoModeOption {
  value: MonoMode;
  label: string;
  description: string;
}

let pending: Promise<Registry> | null = null;

/** The registry, fetched once per page load (a failed fetch is retried on the next call). */
export function fetchRegistry(): Promise<Registry> {
  if (!pending) {
    pending = fetch("/api/fx/modules")
      .then(async (r) => {
        if (!r.ok) {
          throw new Error(`Effects failed to load (${r.status})`);
        }
        return (await r.json()) as Registry;
      })
      .catch((err: unknown) => {
        pending = null;
        throw err;
      });
  }
  return pending;
}

/** A $ref'd sub-schema resolved against the module's $defs. */
export function resolveSchema(def: ModuleDef, s: ParamSchema): ParamSchema {
  if (s.$ref) {
    const name = s.$ref.replace("#/$defs/", "");
    return { ...(def.params.$defs?.[name] ?? {}), ...s, $ref: undefined };
  }
  return s;
}

/** Default parameters of a new module, from the schema's defaults. */
export function defaultParams(def: ModuleDef): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const [key, s] of Object.entries(def.params.properties)) {
    if (s.default !== undefined) {
      out[key] = structuredClone(s.default);
    }
  }
  return out;
}
