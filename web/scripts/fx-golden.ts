/**
 * Records what the client DSP chain (src/editor/audio/dspChain.ts) renders for a set of inputs
 * and settings, so the backend port (backend/fx/) can be tested against it (ADR 0011). The
 * client chain is removed in FX2; these fixtures are the reference after that, so this script
 * goes with it.
 *
 * Run from web/:
 *   npx esbuild scripts/fx-golden.ts --bundle --platform=node --outfile=/tmp/fx-golden.cjs \
 *     && node /tmp/fx-golden.cjs ../tests/fixtures/fx
 *
 * Writes <case>.f32 (planar little-endian float32, channel after channel), the inputs the same
 * way, and manifest.json describing each case.
 */

import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import {
  applyDspChain,
  DEFAULT_EQ_SPEC,
  DEFAULT_SHAPER_SPEC,
  EqSpec,
  ShaperSpec,
} from "../src/editor/audio/dspChain";

interface Input {
  name: string;
  sampleRate: number;
  channels: Float32Array[];
}

/** A deterministic test signal: tones, noise, DC, a loud sustained burst and sparse spikes. */
function makeInput(name: string, sampleRate: number, nCh: number, seconds: number): Input {
  const n = Math.round(sampleRate * seconds);
  let seed = 12345;
  const rand = (): number => {
    seed = (seed * 1103515245 + 12345) % 2147483648;
    return seed / 2147483648 - 0.5;
  };
  const channels: Float32Array[] = [];
  for (let c = 0; c < nCh; c++) {
    const ch = new Float32Array(n);
    for (let i = 0; i < n; i++) {
      const t = i / sampleRate;
      let v =
        0.25 * Math.sin(2 * Math.PI * (110 + 20 * c) * t) +
        0.1 * Math.sin(2 * Math.PI * 3150 * t) +
        0.08 * rand() +
        (c === 0 ? 0.04 : -0.02);
      // A loud sustained burst in the middle third, so the clipper's stretches are long.
      if (i > n / 3 && i < (2 * n) / 3) {
        v += 0.45 * Math.sin(2 * Math.PI * 440 * t);
      }
      ch[i] = v;
    }
    // Sparse spikes: short transients well above the body.
    for (const at of [0.1, 0.27, 0.8]) {
      const i0 = Math.floor(at * n);
      for (let k = 0; k < 6; k++) {
        ch[i0 + k] += (k % 2 === 0 ? 0.5 : -0.4) * (1 - k / 6);
      }
    }
    channels.push(ch);
  }
  return { name, sampleRate, channels };
}

interface Case {
  name: string;
  input: string;
  shaper: Partial<ShaperSpec>;
  eq?: Partial<EqSpec>;
}

const EQ_OFF: Partial<EqSpec> = { on: false };

const CASES: Case[] = [
  { name: "gain_up", input: "stereo48", shaper: { gainDb: 6 } },
  { name: "gain_down", input: "stereo48", shaper: { gainDb: -12.5 } },
  { name: "normalize_m1", input: "stereo48", shaper: { normalizePeakDbfs: -1 } },
  { name: "normalize_m6", input: "stereo48", shaper: { normalizePeakDbfs: -6 } },
  { name: "clip_6db_soft", input: "stereo48", shaper: { clipReductionDb: 6, clipKnee: 0.5 } },
  { name: "clip_3db_hard", input: "stereo48", shaper: { clipReductionDb: 3, clipKnee: 0 } },
  { name: "clip_12db_softest", input: "stereo48", shaper: { clipReductionDb: 12, clipKnee: 1 } },
  {
    name: "clip_6db_draft",
    input: "stereo48",
    shaper: { clipReductionDb: 6, clipKnee: 0.5, clipOversample: false },
  },
  { name: "clip_mono44", input: "mono44", shaper: { clipReductionDb: 4, clipKnee: 0.3 } },
  ...(["linear", "equal-power", "cosine"] as const).map((curve) => ({
    name: `fades_${curve.replace("-", "_")}`,
    input: "stereo48",
    shaper: { fadeInMs: 20, fadeOutMs: 55, fadeCurve: curve },
  })),
  { name: "reverse", input: "stereo48", shaper: { reverse: true } },
  { name: "dc_remove", input: "stereo48", shaper: { dcOffsetRemove: true } },
  { name: "trim", input: "stereo48", shaper: { trimStartMs: 13, trimEndMs: 21 } },
  {
    name: "eq_cuts_48",
    input: "stereo48",
    shaper: {},
    eq: {
      hp: { on: true, freqHz: 80, slope: 48 },
      lp: { on: true, freqHz: 12000, slope: 48 },
    },
  },
  {
    name: "eq_cuts_12_24",
    input: "stereo48",
    shaper: {},
    eq: {
      hp: { on: true, freqHz: 200, slope: 12 },
      lp: { on: true, freqHz: 8000, slope: 24 },
    },
  },
  {
    name: "eq_cut_36",
    input: "stereo48",
    shaper: {},
    eq: { hp: { on: true, freqHz: 150, slope: 36 } },
  },
  {
    name: "eq_tone_shelves",
    input: "stereo48",
    shaper: {},
    eq: {
      low: { on: true, freqHz: 120, gainDb: 6, q: Math.SQRT1_2, type: "shelf" },
      mid: { on: true, freqHz: 1200, gainDb: -8, q: 3, type: "bell" },
      high: { on: true, freqHz: 4500, gainDb: 4, q: 1.4, type: "shelf" },
    },
  },
  {
    name: "eq_tone_bells",
    input: "stereo48",
    shaper: {},
    eq: {
      low: { on: true, freqHz: 90, gainDb: 5, q: 0.8, type: "bell" },
      high: { on: true, freqHz: 7000, gainDb: -5, q: 6, type: "bell" },
    },
  },
  {
    name: "eq_mono44",
    input: "mono44",
    shaper: {},
    eq: {
      hp: { on: true, freqHz: 60, slope: 24 },
      mid: { on: true, freqHz: 2500, gainDb: 7, q: 2, type: "bell" },
      lp: { on: true, freqHz: 15000, slope: 12 },
    },
  },
  {
    name: "full_normalize",
    input: "stereo48",
    shaper: {
      trimStartMs: 10,
      trimEndMs: 20,
      dcOffsetRemove: true,
      reverse: true,
      clipReductionDb: 5,
      clipKnee: 0.6,
      normalizePeakDbfs: -1,
      fadeInMs: 8,
      fadeOutMs: 30,
      fadeCurve: "equal-power",
    },
    eq: {
      hp: { on: true, freqHz: 90, slope: 24 },
      mid: { on: true, freqHz: 900, gainDb: 4, q: 1.5, type: "bell" },
    },
  },
  {
    name: "full_gain",
    input: "stereo48",
    shaper: {
      trimStartMs: 5,
      dcOffsetRemove: true,
      clipReductionDb: 2,
      clipKnee: 0.2,
      gainDb: 3.5,
      fadeOutMs: 40,
      fadeCurve: "linear",
    },
    eq: {
      high: { on: true, freqHz: 6000, gainDb: -3, q: Math.SQRT1_2, type: "shelf" },
      lp: { on: true, freqHz: 14000, slope: 36 },
    },
  },
];

function writePlanar(path: string, channels: readonly Float32Array[]): void {
  const n = channels[0]?.length ?? 0;
  const all = new Float32Array(n * channels.length);
  channels.forEach((ch, c) => all.set(ch, c * n));
  writeFileSync(path, Buffer.from(all.buffer));
}

function main(): void {
  const outDir = process.argv[2];
  if (!outDir) {
    throw new Error("usage: node fx-golden.cjs <out-dir>");
  }
  mkdirSync(outDir, { recursive: true });
  const inputs = [makeInput("stereo48", 48000, 2, 0.25), makeInput("mono44", 44100, 1, 0.25)];
  const manifest: Record<string, unknown> = {
    note: "Client DSP chain output, recorded by web/scripts/fx-golden.ts (ADR 0011).",
    inputs: {},
    cases: [],
  };
  for (const input of inputs) {
    writePlanar(join(outDir, `input_${input.name}.f32`), input.channels);
    (manifest.inputs as Record<string, unknown>)[input.name] = {
      file: `input_${input.name}.f32`,
      sampleRate: input.sampleRate,
      channels: input.channels.length,
      frames: input.channels[0].length,
    };
  }
  for (const c of CASES) {
    const input = inputs.find((i) => i.name === c.input);
    if (!input) {
      throw new Error(`unknown input ${c.input}`);
    }
    const shaper: ShaperSpec = { ...DEFAULT_SHAPER_SPEC, ...c.shaper };
    const eq: EqSpec = { ...DEFAULT_EQ_SPEC, ...(c.eq ?? EQ_OFF) };
    const out = applyDspChain(input.channels, input.sampleRate, shaper, eq);
    writePlanar(join(outDir, `${c.name}.f32`), out);
    (manifest.cases as unknown[]).push({
      name: c.name,
      input: c.input,
      file: `${c.name}.f32`,
      frames: out[0].length,
      shaper,
      eq,
    });
  }
  writeFileSync(join(outDir, "manifest.json"), JSON.stringify(manifest, null, 2) + "\n");
  console.log(`wrote ${CASES.length} cases to ${outDir}`);
}

main();
