/**
 * The EQ module's parameters (backend names) and the EQ graph's EqSpec. The graph's global
 * "EQ on" switch is the module's own enabled flag.
 */

import { DEFAULT_EQ_SPEC, EqCutBand, EqSpec, EqToneBand } from "../audio/eq";

type Params = Record<string, unknown>;

function cutFrom(p: unknown, d: EqCutBand): EqCutBand {
  const b = (p ?? {}) as Params;
  return {
    on: (b.on as boolean | undefined) ?? d.on,
    freqHz: (b.freq_hz as number | undefined) ?? d.freqHz,
    slope: (b.slope as EqCutBand["slope"] | undefined) ?? d.slope,
  };
}

function toneFrom(p: unknown, d: EqToneBand): EqToneBand {
  const b = (p ?? {}) as Params;
  return {
    on: (b.on as boolean | undefined) ?? d.on,
    freqHz: (b.freq_hz as number | undefined) ?? d.freqHz,
    gainDb: (b.gain_db as number | undefined) ?? d.gainDb,
    q: (b.q as number | undefined) ?? d.q,
    type: (b.type as EqToneBand["type"] | undefined) ?? d.type,
  };
}

export function eqSpecFromParams(params: Params, enabled: boolean): EqSpec {
  const d = DEFAULT_EQ_SPEC;
  return {
    on: enabled,
    hp: cutFrom(params.hp, d.hp),
    low: toneFrom(params.low, d.low),
    mid: { ...toneFrom(params.mid, d.mid), type: "bell" },
    high: toneFrom(params.high, d.high),
    lp: cutFrom(params.lp, d.lp),
  };
}

const cut = (b: EqCutBand): Params => ({ on: b.on, freq_hz: b.freqHz, slope: b.slope });
const tone = (b: EqToneBand, typed: boolean): Params => ({
  on: b.on,
  freq_hz: b.freqHz,
  gain_db: b.gainDb,
  q: b.q,
  ...(typed ? { type: b.type } : {}),
});

export function eqParamsFromSpec(spec: EqSpec): Params {
  return {
    hp: cut(spec.hp),
    low: tone(spec.low, true),
    mid: tone(spec.mid, false),
    high: tone(spec.high, true),
    lp: cut(spec.lp),
  };
}
