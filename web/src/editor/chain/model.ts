/**
 * The edit page as a chain (ADR 0011): the trim, an ordered list of modules and the output
 * fader. This is the undoable document; which module is selected or collapsed is view state
 * and lives in the Studio.
 */

import type { FxChainSpec, MonoMode } from "../audio/fxClient";
import { defaultParams, type ModuleDef } from "./registry";

export interface ChainModule {
  id: string;
  type: string;
  version: number;
  enabled: boolean;
  params: Record<string, unknown>;
}

export interface ChainDoc {
  /** Trim from the file's start and end (ms); the markers on the waveform. */
  trim: { startMs: number; endMs: number };
  modules: ChainModule[];
  /** The Output card's fader, after every module. */
  outputGainDb: number;
  /** The Output card's channel switch: keep the channels, or fold them to mono after the fader. */
  mono: MonoMode;
  /**
   * The chain's own switch: every module bypassed at once, each keeping its own switch for when
   * the chain is back on. The trim and the Output fader still apply. It is part of the edit, so
   * what plays is what is saved (see `playedChain`).
   */
  bypassed: boolean;
}

export const EMPTY_CHAIN: ChainDoc = {
  trim: { startMs: 0, endMs: 0 },
  modules: [],
  outputGainDb: 0,
  mono: "off",
  bypassed: false,
};


export type ChainAction =
  | { kind: "add"; def: ModuleDef; after: string | null; id: string }
  | { kind: "remove"; id: string }
  | { kind: "move"; id: string; to: number }
  | { kind: "enable"; id: string; enabled: boolean }
  | { kind: "bypass"; bypassed: boolean }
  | { kind: "params"; id: string; params: Record<string, unknown> }
  | { kind: "outputGain"; db: number }
  | { kind: "mono"; mode: MonoMode }
  | { kind: "trim"; startMs: number; endMs: number }
  | { kind: "load"; chain: ChainFile };

/** A saved chain (ADR 0043), as the backend checks and completes it: the document without the
 * trim, which belongs to the sound. */
export interface ChainFile {
  version: 1;
  modules: ChainModule[];
  output_gain_db: number;
  mono: MonoMode;
}

/** The document as a chain file. Each module keeps its own switch, also while the whole chain is
 * bypassed: that switch is not part of the file. */
export function toChainFile(doc: ChainDoc): ChainFile {
  return { version: 1, modules: doc.modules, output_gain_db: doc.outputGainDb, mono: doc.mono };
}

/** A fresh id for a module of `type` that no module in `doc` has. */
export function newModuleId(doc: ChainDoc, type: string): string {
  for (let n = 1; ; n++) {
    const id = `${type}-${n}`;
    if (!doc.modules.some((m) => m.id === id)) {
      return id;
    }
  }
}

export function applyChainAction(doc: ChainDoc, a: ChainAction): ChainDoc {
  const mods = doc.modules;
  const at = (id: string) => mods.findIndex((m) => m.id === id);
  switch (a.kind) {
    case "add": {
      const m: ChainModule = {
        id: a.id,
        type: a.def.type,
        version: a.def.version,
        enabled: true,
        params: defaultParams(a.def),
      };
      const i = a.after === null ? -1 : at(a.after);
      const next = mods.slice();
      next.splice(i < 0 ? next.length : i + 1, 0, m);
      return { ...doc, modules: next };
    }
    case "remove":
      return at(a.id) < 0 ? doc : { ...doc, modules: mods.filter((m) => m.id !== a.id) };
    case "move": {
      const i = at(a.id);
      const to = Math.max(0, Math.min(mods.length - 1, a.to));
      if (i < 0 || i === to) {
        return doc;
      }
      const next = mods.slice();
      const [m] = next.splice(i, 1);
      next.splice(to, 0, m);
      return { ...doc, modules: next };
    }
    case "enable":
      return {
        ...doc,
        modules: mods.map((m) => (m.id === a.id && m.enabled !== a.enabled ? { ...m, enabled: a.enabled } : m)),
      };
    case "bypass":
      return a.bypassed === doc.bypassed ? doc : { ...doc, bypassed: a.bypassed };
    case "params":
      return {
        ...doc,
        modules: mods.map((m) => (m.id === a.id ? { ...m, params: a.params } : m)),
      };
    case "outputGain":
      // The fader keeps it within the backend's range (outputScale.ts).
      return a.db === doc.outputGainDb ? doc : { ...doc, outputGainDb: a.db };
    case "mono":
      return a.mode === doc.mono ? doc : { ...doc, mono: a.mode };
    case "trim":
      return a.startMs === doc.trim.startMs && a.endMs === doc.trim.endMs
        ? doc
        : { ...doc, trim: { startMs: a.startMs, endMs: a.endMs } };
    case "load": {
      // Fresh ids: none of the replaced modules' view state (collapsed, last render) carries over.
      const taken: ChainModule[] = [...mods];
      const modules = a.chain.modules.map((m) => {
        const next = { ...m, id: newModuleId({ ...doc, modules: taken }, m.type) };
        taken.push(next);
        return next;
      });
      return {
        ...doc,
        modules,
        outputGainDb: a.chain.output_gain_db,
        mono: a.chain.mono,
        bypassed: false,
      };
    }
  }
}

/**
 * The chain as it plays and is saved: with the chain bypassed, every module is off. The edited
 * document keeps each module's own switch; everything that renders, measures or saves the sound
 * reads this instead.
 */
export function playedChain(doc: ChainDoc): ChainDoc {
  return doc.bypassed && doc.modules.some((m) => m.enabled)
    ? { ...doc, modules: doc.modules.map((m) => (m.enabled ? { ...m, enabled: false } : m)) }
    : doc;
}

/** Trimmed region [start, end) in source frames, as the markers show it. */
export function trimRegion(
  trim: ChainDoc["trim"],
  sampleRate: number,
  frames: number
): [number, number] {
  if (frames <= 4) {
    return [0, frames];
  }
  const start = Math.min(Math.max(0, Math.round((trim.startMs / 1000) * sampleRate)), frames - 4);
  const end = Math.max(
    start + 4,
    frames - Math.max(0, Math.round((trim.endMs / 1000) * sampleRate))
  );
  return [start, end];
}

/** The document as a backend chain over a source of `frames` frames. */
export function toFxChain(doc: ChainDoc, sampleRate: number, frames: number): FxChainSpec {
  const region = trimRegion(doc.trim, sampleRate, frames);
  return {
    version: 1,
    region: region[0] === 0 && region[1] === frames ? null : region,
    modules: doc.modules.map((m) => ({
      id: m.id,
      type: m.type,
      version: m.version,
      enabled: m.enabled,
      params: m.params,
    })),
    output_gain_db: doc.outputGainDb,
    ...(doc.mono === "off" ? {} : { mono: doc.mono }),
  };
}

/** Nothing would change the sound: no enabled module, the fader at 0 dB and the channels kept. */
export function rendersNothing(doc: ChainDoc): boolean {
  return Math.abs(doc.outputGainDb) < 1e-9 && doc.mono === "off" && !doc.modules.some((m) => m.enabled);
}

// ----- Undo history -----

export interface ChainHistory {
  past: ChainDoc[];
  present: ChainDoc;
  future: ChainDoc[];
  /** Edits with the same key within COALESCE_MS of each other are one undo step. */
  lastKey: string | null;
  lastAt: number;
}

export const COALESCE_MS = 600;
const MAX_UNDO = 200;

export function initialHistory(doc: ChainDoc = EMPTY_CHAIN): ChainHistory {
  return { past: [], present: doc, future: [], lastKey: null, lastAt: 0 };
}

export type HistoryAction =
  | { kind: "do"; action: ChainAction; key?: string; now: number }
  | { kind: "undo" }
  | { kind: "redo" }
  | { kind: "reset"; doc: ChainDoc };

export function historyReducer(h: ChainHistory, a: HistoryAction): ChainHistory {
  switch (a.kind) {
    case "do": {
      const next = applyChainAction(h.present, a.action);
      if (next === h.present) {
        return h;
      }
      if (a.key && a.key === h.lastKey && a.now - h.lastAt < COALESCE_MS) {
        return { ...h, present: next, future: [], lastAt: a.now };
      }
      return {
        past: [...h.past, h.present].slice(-MAX_UNDO),
        present: next,
        future: [],
        lastKey: a.key ?? null,
        lastAt: a.now,
      };
    }
    case "undo": {
      const prev = h.past[h.past.length - 1];
      if (!prev) {
        return h;
      }
      return {
        past: h.past.slice(0, -1),
        present: prev,
        future: [h.present, ...h.future],
        lastKey: null,
        lastAt: 0,
      };
    }
    case "redo": {
      const [next, ...rest] = h.future;
      if (!next) {
        return h;
      }
      return {
        past: [...h.past, h.present],
        present: next,
        future: rest,
        lastKey: null,
        lastAt: 0,
      };
    }
    case "reset":
      return initialHistory(a.doc);
  }
}
