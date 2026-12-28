// Mock of the backend effects chain (/api/fx/*, ADR 0011) for the e2e suite.
//
// The real modules are tested in tests/test_fx.py; this renders close enough for the UI
// tests: exact gain, normalize, reverse, DC and fades, the browser's EQ filter design applied here, the
// soft clip curve without oversampling, the Compressor's and Limiter's fixed gain alone, and the
// other dynamics and Pitch as a pass-through. Bodies are float32 (the
// page runs on localhost).
import type { Route } from "@playwright/test";
import { spawn, spawnSync, type ChildProcessWithoutNullStreams } from "node:child_process";
import { mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { createInterface } from "node:readline";
import { DEFAULT_EQ_SPEC, eqStages, type EqSpec } from "../src/editor/audio/eq";
import { compressorSettings, staticGainDb } from "../src/editor/chain/compressor";
import { gateSettings, gateStaticGainDb } from "../src/editor/chain/gate";
import { limiterSettings, limiterStaticGainDb } from "../src/editor/chain/limiter";
import { clipCurve, clipKneeStart } from "../src/editor/liveParams";
import type { ChainModule } from "../src/editor/chain/model";

// The real registry, kept current by tests/test_fx.py (uv run python -m featherfoley.fx.snapshot).
const registry: unknown = JSON.parse(
  readFileSync(new URL("./fxModules.json", import.meta.url), "utf-8")
);

interface Source {
  channels: Float32Array[];
  sampleRate: number;
}

interface ModuleSpec {
  id: string;
  type: string;
  enabled?: boolean;
  params?: Record<string, unknown>;
}

/** 16-bit PCM WAV (mono or more channels) to planar float32. */
export function parseWav(buf: Buffer): Source {
  const channels = buf.readUInt16LE(22);
  const sampleRate = buf.readUInt32LE(24);
  let off = 12;
  while (off + 8 <= buf.length && buf.toString("ascii", off, off + 4) !== "data") {
    off += 8 + buf.readUInt32LE(off + 4);
  }
  const dataLen = Math.min(buf.readUInt32LE(off + 4), buf.length - off - 8);
  const frames = Math.floor(dataLen / (2 * channels));
  const out = Array.from({ length: channels }, () => new Float32Array(frames));
  for (let i = 0; i < frames; i++) {
    for (let c = 0; c < channels; c++) {
      out[c][i] = buf.readInt16LE(off + 8 + (i * channels + c) * 2) / 32768;
    }
  }
  return { channels: out, sampleRate };
}

const peakOf = (chs: Float32Array[]) =>
  chs.reduce((m, ch) => ch.reduce((a, v) => Math.max(a, Math.abs(v)), m), 0);
const scaled = (chs: Float32Array[], k: number) => chs.map((ch) => ch.map((v) => v * k));
const num = (p: Record<string, unknown>, k: string, d: number) =>
  typeof p[k] === "number" ? (p[k] as number) : d;

type Band = Record<string, unknown>;
function eqSpecOf(p: Record<string, unknown>): EqSpec {
  const d = DEFAULT_EQ_SPEC;
  const cut = (b: Band | undefined, dd: EqSpec["hp"]) => ({
    on: (b?.on as boolean | undefined) ?? dd.on,
    freqHz: (b?.freq_hz as number | undefined) ?? dd.freqHz,
    slope: (b?.slope as EqSpec["hp"]["slope"] | undefined) ?? dd.slope,
  });
  const tone = (b: Band | undefined, dd: EqSpec["low"]) => ({
    on: (b?.on as boolean | undefined) ?? dd.on,
    freqHz: (b?.freq_hz as number | undefined) ?? dd.freqHz,
    gainDb: (b?.gain_db as number | undefined) ?? dd.gainDb,
    q: (b?.q as number | undefined) ?? dd.q,
    type: (b?.type as EqSpec["low"]["type"] | undefined) ?? dd.type,
  });
  return {
    on: true,
    hp: cut(p.hp as Band, d.hp),
    low: tone(p.low as Band, d.low),
    mid: { ...tone(p.mid as Band, d.mid), type: "bell" },
    high: tone(p.high as Band, d.high),
    lp: cut(p.lp as Band, d.lp),
  };
}

/** The EQ for the mock: the browser's filter design, applied here (test code only). */
function applyEqMock(chs: Float32Array[], sr: number, spec: EqSpec): Float32Array[] {
  const stages = eqStages(spec, sr);
  return chs.map((ch) => {
    const out = new Float32Array(ch);
    for (const { b0, b1, b2, a1, a2 } of stages) {
      let z1 = 0;
      let z2 = 0;
      for (let i = 0; i < out.length; i++) {
        const x = out[i];
        const y = b0 * x + z1;
        z1 = b1 * x - a1 * y + z2;
        z2 = b2 * x - a2 * y;
        out[i] = y;
      }
    }
    return out;
  });
}

function fadeGain(curve: string, t: number, fadeIn: boolean): number {
  const u = fadeIn ? t : 1 - t;
  if (curve === "linear") return u;
  if (curve === "equal-power") return Math.sin((u * Math.PI) / 2);
  return (1 - Math.cos(u * Math.PI)) / 2;
}

function renderModule(
  chs: Float32Array[],
  sr: number,
  m: ModuleSpec,
  info: Record<string, Record<string, number>>
): Float32Array[] {
  const p = m.params ?? {};
  switch (m.type) {
    case "gain": {
      const k = Math.pow(10, num(p, "gain_db", 0) / 20);
      info[m.id] = { scale: k };
      return scaled(chs, k);
    }
    case "normalize": {
      if (p.mode === "loudness") {
        // Close enough for the UI: power summed over channels (as BS.1770 does), without the
        // K-weighting or gating.
        let sum = 0;
        for (const ch of chs) for (const v of ch) sum += v * v;
        const lufs = -0.691 + 10 * Math.log10(sum / Math.max(1, chs[0]?.length ?? 0) || 1e-30);
        const k = lufs > -70 ? Math.pow(10, (num(p, "target_lufs", -16) - lufs) / 20) : 1;
        info[m.id] = { scale: k };
        return scaled(chs, k);
      }
      const peak = peakOf(chs);
      const k = peak > 1e-6 ? Math.pow(10, num(p, "peak_dbfs", -1) / 20) / peak : 1;
      info[m.id] = { scale: k };
      return scaled(chs, k);
    }
    case "reverse":
      return chs.map((ch) => ch.slice().reverse());
    case "utility": {
      let out = chs.map((ch) => ch.slice());
      if (p.dc_remove) {
        out = out.map((ch) => {
          const mean = ch.reduce((a, v) => a + v, 0) / Math.max(1, ch.length);
          return ch.map((v) => v - mean);
        });
      }
      if (p.invert_left && out[0]) out[0] = out[0].map((v) => -v);
      if (out.length >= 2) {
        if (p.invert_right) out[1] = out[1].map((v) => -v);
        if (p.swap) out = [out[1], out[0], ...out.slice(2)];
        const w = num(p, "width_pct", 100) / 100;
        if (Math.abs(w - 1) > 1e-6) {
          const [l, r] = out;
          out[0] = l.map((v, i) => (v + r[i]) / 2 + ((v - r[i]) / 2) * w);
          out[1] = l.map((v, i) => (v + r[i]) / 2 - ((v - r[i]) / 2) * w);
        }
      }
      return out;
    }
    case "eq":
      info[m.id] = { delta_gain_db: 0 };
      return applyEqMock(chs, sr, eqSpecOf(p));
    case "pitch":
      // Not shifted: the real module is tested in tests/test_fx.py; the length is kept, as there.
      return chs.map((ch) => ch.slice());
    case "compressor":
    case "limiter": {
      // Only the fixed gain (makeup, drive), reported for the delta as the backend does (ADR
      // 0034): the real modules are tested in tests/test_fx_filters.py; length kept.
      const mod = { ...m, enabled: true, params: p } as unknown as ChainModule;
      const gainDb = m.type === "compressor" ? compressorSettings(mod).makeupDb : limiterSettings(mod).driveDb;
      info[m.id] = { delta_gain_db: gainDb };
      return scaled(chs, Math.pow(10, gainDb / 20));
    }
    case "gate":
    case "de_esser":
      // Not processed: the real modules are tested in tests/test_fx_filters.py; length kept.
      info[m.id] = { delta_gain_db: 0 };
      return chs.map((ch) => ch.slice());
    case "clipper": {
      const t = peakOf(chs) * Math.pow(10, -Math.min(12, num(p, "reduction_db", 3)) / 20);
      const k = t * (1 - 0.6 * Math.max(0, Math.min(1, num(p, "knee", 0.5))));
      info[m.id] = { threshold: t, delta_gain_db: 0 };
      const span = t - k;
      return chs.map((ch) =>
        ch.map((v) => {
          const a = Math.abs(v);
          if (a <= k) return v;
          const y = span > 1e-12 ? k + span * Math.tanh((a - k) / span) : t;
          return v < 0 ? -y : y;
        })
      );
    }
    case "fades": {
      const curve = (p.curve as string | undefined) ?? "cosine";
      return chs.map((ch) => {
        const out = ch.slice();
        const n = out.length;
        const nIn = Math.min(n, Math.round((num(p, "fade_in_ms", 0) / 1000) * sr));
        const nOut = Math.min(n, Math.round((num(p, "fade_out_ms", 0) / 1000) * sr));
        for (let i = 0; nIn > 1 && i < nIn; i++) out[i] *= fadeGain(curve, (i + 0.5) / nIn, true);
        for (let i = 0; nOut > 1 && i < nOut; i++) {
          out[n - nOut + i] *= fadeGain(curve, (i + 0.5) / nOut, false);
        }
        return out;
      });
    }
    case "transient_shaper":
    case "saturation":
    case "bitcrusher":
    case "ring_modulator":
    case "frequency_shifter":
    case "comb_resonator":
    case "multiband_compressor":
    case "de_noise":
      // Stand-ins: the processing itself is in backend/fx/ (transient.py, saturation.py,
      // bitcrush.py, ringmod.py, freqshift.py, comb.py, multiband.py), tested in pytest.
      return chs.map((ch) => ch.slice());
    default:
      throw new Error(`unknown module type ${m.type}`);
  }
}

interface ChainJson {
  region?: [number, number] | null;
  modules?: ModuleSpec[];
  output_gain_db?: number;
  stop_after?: string | null;
  mono?: "off" | "mix" | "left" | "right";
}

export interface LoopSearchBody {
  source_id: string;
  chain: ChainJson;
  mode: "pairs" | "fixed_end";
  loop_end: number | null;
  min_length_s: number;
  window_ms: number;
}

/** Modules with a Mix stage (and so a level change), from the real registry. */
const DEFS = (registry as { modules: { type: string; mix: boolean }[] }).modules;
const MIXED = new Set(DEFS.filter((d) => d.mix).map((d) => d.type));

function meanSquare(chs: Float32Array[]): number {
  let sum = 0;
  let n = 0;
  for (const ch of chs) {
    for (const v of ch) sum += v * v;
    n += ch.length;
  }
  return n ? sum / n : 0;
}

function renderChain(
  src: Source,
  chain: ChainJson
): {
  chs: Float32Array[];
  info: Record<string, Record<string, number>>;
  output: Record<string, number>;
} {
  const [r0, r1] = chain.region ?? [0, src.channels[0]?.length ?? 0];
  let chs = src.channels.map((ch) => ch.slice(r0, r1));
  const info: Record<string, Record<string, number>> = {};
  const stopAfter = chain.stop_after ?? null;
  for (const m of chain.modules ?? []) {
    if (m.enabled === false) {
      if (m.id === stopAfter) break;
      continue;
    }
    const dry = chs;
    chs = renderModule(chs, src.sampleRate, m, info);
    // The Mix stage (ADR 0031), without the backend's latency alignment (no mocked module lags).
    const mix = MIXED.has(m.type) ? num(m.params ?? {}, "mix_pct", 100) / 100 : 1;
    if (mix < 1) chs = chs.map((ch, c) => ch.map((v, i) => v * mix + dry[c][i] * (1 - mix)));
    const gain = MIXED.has(m.type) ? num(m.params ?? {}, "output_gain_db", 0) : 0;
    if (gain !== 0) chs = scaled(chs, Math.pow(10, gain / 20));
    const level: Record<string, number> = {};
    // Whole-sound RMS: the backend leaves silent stretches out, which the mocked sine has none of.
    const [pin, pout] = [meanSquare(dry), meanSquare(chs)];
    if (MIXED.has(m.type) && pin > 0) level.level_change_db = 10 * Math.log10(Math.max(pout / pin, 1e-30));
    info[m.id] = { in_peak: peakOf(dry), out_peak: peakOf(chs), ...level, ...info[m.id] };
    if (m.id === stopAfter) break;
  }
  const out = stopAfter === null ? chain.output_gain_db ?? 0 : 0;
  if (out !== 0) chs = scaled(chs, Math.pow(10, out / 20));
  // The output's mono fold (backend/fx/chain.py fold_to_mono), with the same cancellation flag.
  const output: Record<string, number> = {};
  const mono = stopAfter === null ? chain.mono ?? "off" : "off";
  if (mono !== "off" && chs.length > 1) {
    if (mono === "mix") {
      const mixed = chs[0].map((_, i) => chs.reduce((sum, ch) => sum + ch[i], 0) / chs.length);
      const before = meanSquare(chs);
      const loss = before > 1e-20 ? 10 * Math.log10(Math.max(meanSquare([mixed]) / before, 1e-12)) : 0;
      output.mono_loss_db = loss;
      output.mono_cancels = loss <= -4.5 ? 1 : 0;
      chs = [mixed];
    } else {
      chs = [chs[mono === "left" ? 0 : 1]];
    }
  }
  return { chs, info, output };
}

/**
 * A stand-in for the backend's measured gain-reduction trace (backend/fx/traces.py, tested in
 * tests/test_fx_traces.py): the module's static curve at each ~1 ms hop's peak level, so the UI
 * tests see a reduction that moves with the knobs. The De-esser's is a flat
 * -max reduction * intensity wherever there is sound. The Clipper's is its curve at each hop's
 * loudest channel's peak, as the backend measures it (traces.peak_gain_per_hop).
 */
function mockTrace(
  input: Float32Array[],
  sr: number,
  m: ModuleSpec
): { hop: number; levelDb: Float32Array; gainDb: Float32Array; bandsDb?: Float32Array[] } {
  const hop = Math.max(1, Math.round(sr / 1000));
  const n = input[0]?.length ?? 0;
  const count = Math.ceil(n / hop);
  const levelDb = new Float32Array(count);
  const gainDb = new Float32Array(count);
  const mod = { ...m, enabled: true, params: m.params ?? {} } as unknown as ChainModule;
  const p = m.params ?? {};
  const clipT = peakOf(input) * Math.pow(10, -Math.min(12, num(p, "reduction_db", 3)) / 20);
  const clipK = clipKneeStart(clipT, num(p, "knee", 0.5));
  for (let h = 0; h < count; h++) {
    if (m.type === "clipper") {
      let peak = 0;
      for (let i = h * hop; i < Math.min(n, (h + 1) * hop); i++) {
        for (const ch of input) peak = Math.max(peak, Math.abs(ch[i]));
      }
      const clips = num(p, "reduction_db", 3) > 0.01 && peak > 1e-5;
      levelDb[h] = peak > 1e-9 ? 20 * Math.log10(peak) : -180;
      gainDb[h] = clips ? Math.min(0, 20 * Math.log10(clipCurve(peak, clipT, clipK) / peak)) : 0;
      continue;
    }
    let peak = 0;
    for (let i = h * hop; i < Math.min(n, (h + 1) * hop); i++) {
      let a = 0;
      for (const ch of input) a += Math.abs(ch[i]);
      peak = Math.max(peak, a / Math.max(1, input.length));
    }
    const level = peak > 1e-9 ? 20 * Math.log10(peak) : -180;
    levelDb[h] = level;
    if (m.type === "compressor") {
      const s = compressorSettings(mod);
      gainDb[h] = staticGainDb(level, s.thresholdDb, s.ratio, s.kneeDb);
    } else if (m.type === "gate") {
      gainDb[h] = gateStaticGainDb(level, gateSettings(mod));
    } else if (m.type === "limiter") {
      const s = limiterSettings(mod);
      gainDb[h] = limiterStaticGainDb(level, s.driveDb, s.ceilingDb);
    } else {
      gainDb[h] = level > -60 ? (-num(p, "max_reduction_db", 12) * num(p, "intensity_pct", 50)) / 100 : 0;
    }
  }
  if (m.type === "multiband_compressor") {
    // Not the module's gains (tests/test_fx_multiband.py has those): each band's sound is taken
    // as its limits, down while the sound is loud and up while it is quiet.
    const depth = num(p, "depth_pct", 100) / 100;
    const bandsDb = ["low", "mid", "high"].map((band) => {
      const up = 24 * depth * (num(p, `${band}_up_pct`, 80) / 100);
      const down = -24 * depth * (num(p, `${band}_down_pct`, 80) / 100);
      return levelDb.map((level) => (level > -20 ? down : level > -60 ? up : 0));
    });
    gainDb.forEach((_, h) => (gainDb[h] = Math.min(0, ...bandsDb.map((b) => b[h]))));
    return { hop, levelDb, gainDb, bandsDb };
  }
  return { hop, levelDb, gainDb };
}

function planar(chs: Float32Array[]): Float32Array {
  const frames = chs[0]?.length ?? 0;
  const out = new Float32Array(frames * chs.length);
  chs.forEach((ch, c) => out.set(ch, c * frames));
  return out;
}

/** Stand-in for the backend's loop search: up to four loops of shrinking length, spread over the
 * sound, that respect the mode and the minimum length. Positions only; no audio analysis. */
function mockLoopCandidates(
  chs: Float32Array[],
  sr: number,
  body: LoopSearchBody
): Record<string, unknown> {
  const frames = chs[0]?.length ?? 0;
  const minLen = Math.round(body.min_length_s * sr);
  const candidates: Array<Record<string, unknown>> = [];
  for (let k = 0; k < 4; k++) {
    const len = Math.round(minLen + ((frames - minLen) * (3 - k)) / 5);
    const end = body.mode === "fixed_end" ? body.loop_end ?? frames : frames - Math.round((k * sr) / 10);
    const start = end - len;
    if (start >= 0 && len >= minLen) {
      candidates.push({ start, end, score: 0.9 - k * 0.1, period: false });
    }
  }
  return {
    frames,
    sample_rate: sr,
    candidates,
    reason: candidates.length ? null : "The sound is shorter than the minimum loop length.",
  };
}

/**
 * The real Split planner (backend/fx/split.py) and loop bake (backend/fx/loop.py) through
 * `split_backend.py`: one Python process per test worker, started on the first request that
 * needs it. Answers come back in order.
 */
class SplitBackend {
  private proc: ChildProcessWithoutNullStreams | null = null;
  private readonly waiting: ((line: string) => void)[] = [];

  private start(): ChildProcessWithoutNullStreams {
    const script = fileURLToPath(new URL("./split_backend.py", import.meta.url));
    const root = fileURLToPath(new URL("../../", import.meta.url));
    // The backend's own locked dependencies (pyproject.toml, uv.lock), without the ML stack the
    // planner and the loop bake never import. A new backend dependency is installed by default, so
    // this can only get slower, never miss a package.
    const heavy = ["torch", "transformers", "lancedb", "pyarrow"].flatMap((p) => ["--prune", p]);
    const exported = spawnSync(
      "uv",
      ["export", "--quiet", "--color", "never", "--frozen", "--no-dev", "--no-emit-project", "--no-hashes", ...heavy],
      { cwd: root, encoding: "utf-8" }
    );
    if (exported.status !== 0) throw new Error(`uv export failed: ${exported.stderr}`);
    const reqs = join(mkdtempSync(join(tmpdir(), "ff-e2e-")), "requirements.txt");
    writeFileSync(reqs, exported.stdout);
    const proc = spawn(
      "uv",
      ["run", "--quiet", "--no-project", "--with-requirements", reqs, "python", script],
      { stdio: ["pipe", "pipe", "pipe"] }
    );
    proc.stderr.on("data", (d: Buffer) => process.stderr.write(d));
    createInterface({ input: proc.stdout }).on("line", (line) => this.waiting.shift()?.(line));
    process.on("exit", () => proc.kill());
    return proc;
  }

  /** Resolves once the process answers: an empty request comes back as an error. */
  ready(): Promise<void> {
    this.proc ??= this.start();
    return new Promise((resolve) => {
      this.waiting.push(() => resolve());
      this.proc?.stdin.write("{}\n");
    });
  }

  ask(
    route: "split" | "split/output" | "loop",
    src: { channels: Float32Array[]; sampleRate: number },
    body: unknown,
    format = "f32"
  ): Promise<{ ok?: unknown; bytes?: string; error?: string }> {
    this.proc ??= this.start();
    const audio = Buffer.from(planar(src.channels).buffer).toString("base64");
    const line = JSON.stringify({
      route,
      audio,
      channels: src.channels.length,
      sample_rate: src.sampleRate,
      body,
      format,
      output: route === "split/output",
    });
    return new Promise((resolve) => {
      this.waiting.push((answer) => resolve(JSON.parse(answer) as { ok?: unknown; bytes?: string; error?: string }));
      this.proc?.stdin.write(line + "\n");
    });
  }
}

let splitBackend: SplitBackend | null = null;

/**
 * Starts this worker's `split_backend.py` and waits until it answers. Specs do
 * this through `usesSplitBackend` (fixtures.ts).
 */
export async function startSplitBackend(): Promise<void> {
  splitBackend ??= new SplitBackend();
  await splitBackend.ready();
}

export class FxMock {
  readonly sources = new Map<string, Source>();
  /** Every /api/fx/variations request: its seed, indices and take count. */
  readonly variationsCalls: { seed: number | null; indices: number[] | null; count: number }[] =
    [];
  /** How many /api/fx/split requests were answered. */
  splitCalls = 0;
  /** How long a split request takes, to see requests coalesce. */
  splitDelayMs = 0;
  /** Split requests being answered right now (at most one, when the page coalesces). */
  splitInFlight = 0;
  /** The most split requests that were in flight at once. */
  splitMaxInFlight = 0;
  /** Every /api/fx/split/output request body. */
  readonly splitOutputCalls: unknown[] = [];
  /** Every /api/fx/loop request: its points, snap, align, crossfade settings and whether it asked
   * for audio, and the points the backend answered with (snapped and aligned when asked). */
  readonly loopCalls: {
    start: number;
    end: number;
    snap: boolean;
    align: boolean;
    spec: Record<string, unknown>;
    audio: boolean;
    answer?: { start: number; end: number };
  }[] = [];
  /** How long a loop request takes, to see requests coalesce. */
  loopDelayMs = 0;
  /** Loop requests being answered right now, and the most at once. */
  loopInFlight = 0;
  loopMaxInFlight = 0;
  /** How many /api/fx/trace requests were answered. */
  traceCalls = 0;
  /** How long a variations request takes, to see the busy state. */
  variationsDelayMs = 0;
  /** Every loop search request, in order. */
  readonly loopSearches: LoopSearchBody[] = [];
  private nextId = 1;
  private nextSeed = 1000;

  constructor(
    private readonly libraryAudio: () => Buffer,
    private readonly hangLibrary: () => boolean
  ) {}

  /** `bitDepth`: a decoded file's (the mock's WAVs are 16-bit); null for uploaded audio. */
  private add(src: Source, bitDepth: number | null = null): Record<string, unknown> {
    const id = `src${this.nextId++}`;
    this.sources.set(id, src);
    const rate = src.sampleRate;
    const nearest = (rates: number[]) =>
      rates.includes(rate) ? rate : rates.find((r) => r >= rate) ?? rates[rates.length - 1];
    const lossless = { bit_depth: bitDepth === null ? 24 : Math.max(16, bitDepth), sample_rate: rate };
    return {
      source_id: id,
      channels: src.channels.length,
      frames: src.channels[0]?.length ?? 0,
      sample_rate: rate,
      // Mirrors the backend's `source_outputs` for the rates and depths the tests use.
      stored_as: {
        kind: bitDepth === null ? "" : "WAV",
        sample_rate: rate,
        bit_depth: bitDepth,
        float: false,
        outputs: {
          wav: lossless,
          flac: lossless,
          mp3: { bit_depth: null, sample_rate: nearest([8000, 16000, 22050, 24000, 32000, 44100, 48000]) },
          ogg: { bit_depth: null, sample_rate: rate },
          opus: { bit_depth: null, sample_rate: nearest([8000, 16000, 24000, 48000]) },
        },
      },
    };
  }

  /** Answers a /api/fx/* request; false when the path is not one of them. */
  async handle(route: Route, p: string, url: URL): Promise<boolean> {
    if (!p.startsWith("/api/fx/")) return false;
    if (p === "/api/fx/modules") {
      await route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(registry) });
      return true;
    }
    const req = route.request();
    const json = (body: unknown, status = 200) =>
      route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });

    if (p === "/api/fx/sources/library") {
      if (this.hangLibrary()) return true; // leave the request pending
      await json(this.add(parseWav(this.libraryAudio()), 16));
      return true;
    }
    if (p === "/api/fx/sources/file") {
      await json(this.add(parseWav(req.postDataBuffer() ?? Buffer.alloc(0)), 16));
      return true;
    }
    if (p === "/api/fx/sources/upload") {
      const nCh = Number(url.searchParams.get("channels"));
      const body = req.postDataBuffer() ?? Buffer.alloc(0);
      const all = new Float32Array(body.buffer.slice(body.byteOffset, body.byteOffset + body.length));
      const frames = all.length / nCh;
      const channels = Array.from({ length: nCh }, (_, c) => all.slice(c * frames, (c + 1) * frames));
      await json(this.add({ channels, sampleRate: Number(url.searchParams.get("sample_rate")) }));
      return true;
    }
    const del = /^\/api\/fx\/sources\/([^/]+)$/.exec(p);
    if (del && req.method() === "DELETE") {
      await json({ removed: this.sources.delete(decodeURIComponent(del[1])) });
      return true;
    }
    const silence = /^\/api\/fx\/sources\/([^/]+)\/silence$/.exec(p);
    if (silence) {
      // A stub: the real detection is backend/fx/region.py (tested there). Drops the first 100 ms.
      const src = this.sources.get(decodeURIComponent(silence[1]));
      if (!src) {
        await json({ detail: "source not found" }, 404);
        return true;
      }
      const frames = src.channels[0]?.length ?? 0;
      const start = Math.min(Math.round(src.sampleRate * 0.1), Math.max(0, frames - 1));
      await json({ start_frame: start, end_frame: frames, frames });
      return true;
    }
    if (p === "/api/fx/render") {
      const body = JSON.parse(req.postData() ?? "{}") as { source_id: string; chain: ChainJson };
      const src = this.sources.get(body.source_id);
      if (!src) {
        await json({ detail: "source not found" }, 404);
        return true;
      }
      const { chs, info, output } = renderChain(src, body.chain);
      const frames = chs[0]?.length ?? 0;
      await route.fulfill({
        status: 200,
        headers: {
          "Content-Type": "application/octet-stream",
          "X-Fx-Channels": String(chs.length),
          "X-Fx-Frames": String(frames),
          "X-Fx-Sample-Rate": String(src.sampleRate),
          "X-Fx-Format": "f32",
          "X-Fx-Scale": "1",
          "X-Fx-Render-Ms": "0",
          "X-Fx-Rendered-Modules": String(body.chain.modules?.length ?? 0),
          "X-Fx-Info": JSON.stringify(info),
          "X-Fx-Output": JSON.stringify(output),
        },
        body: Buffer.from(planar(chs).buffer),
      });
      return true;
    }
    if (p === "/api/fx/split") {
      const body = JSON.parse(req.postData() ?? "{}") as { source_id: string; chain: ChainJson };
      const src = this.sources.get(body.source_id);
      if (!src) {
        await json({ detail: "source not found" }, 404);
        return true;
      }
      const { chs } = renderChain(src, body.chain);
      this.splitCalls += 1;
      this.splitInFlight += 1;
      this.splitMaxInFlight = Math.max(this.splitMaxInFlight, this.splitInFlight);
      if (this.splitDelayMs > 0) {
        await new Promise((r) => setTimeout(r, this.splitDelayMs));
      }
      splitBackend ??= new SplitBackend();
      const answer = await splitBackend.ask("split", { channels: chs, sampleRate: src.sampleRate }, body);
      this.splitInFlight -= 1;
      await (answer.error === undefined ? json(answer.ok) : json({ detail: answer.error }, 422));
      return true;
    }
    if (p === "/api/fx/split/output") {
      const body = JSON.parse(req.postData() ?? "{}") as { source_id: string; chain: ChainJson };
      const src = this.sources.get(body.source_id);
      if (!src) {
        await json({ detail: "source not found" }, 404);
        return true;
      }
      const { chs } = renderChain(src, body.chain);
      this.splitOutputCalls.push(body);
      splitBackend ??= new SplitBackend();
      const answer = await splitBackend.ask("split/output", { channels: chs, sampleRate: src.sampleRate }, body);
      const made = (answer.ok ?? []) as { name: string; channels: number; frames: number; audio: string }[];
      const head = Buffer.from(
        JSON.stringify({
          sample_rate: src.sampleRate,
          format: "f32",
          outputs: made.map((m) => ({ name: m.name, channels: m.channels, frames: m.frames, scale: 1 })),
        })
      );
      const len = Buffer.alloc(4);
      len.writeUInt32LE(head.length, 0);
      await route.fulfill({
        status: 200,
        headers: { "Content-Type": "application/octet-stream" },
        body: Buffer.concat([len, head, ...made.map((m) => Buffer.from(m.audio, "base64"))]),
      });
      return true;
    }
    if (p === "/api/fx/loop") {
      const body = JSON.parse(req.postData() ?? "{}") as {
        source_id: string;
        chain: ChainJson;
        start: number;
        end: number;
        snap?: boolean;
        align?: boolean;
        spec?: Record<string, unknown>;
        audio?: boolean;
      };
      const src = this.sources.get(body.source_id);
      if (!src) {
        await json({ detail: "source not found" }, 404);
        return true;
      }
      const { chs } = renderChain(src, body.chain);
      const call: FxMock["loopCalls"][number] = {
        start: body.start,
        end: body.end,
        snap: !!body.snap,
        align: !!body.align,
        spec: body.spec ?? {},
        audio: !!body.audio,
      };
      this.loopCalls.push(call);
      this.loopInFlight += 1;
      this.loopMaxInFlight = Math.max(this.loopMaxInFlight, this.loopInFlight);
      if (this.loopDelayMs > 0) {
        await new Promise((r) => setTimeout(r, this.loopDelayMs));
      }
      splitBackend ??= new SplitBackend();
      const answer = await splitBackend.ask(
        "loop",
        { channels: chs, sampleRate: src.sampleRate },
        body,
        url.searchParams.get("format") ?? "f32"
      );
      this.loopInFlight -= 1;
      if (answer.error !== undefined) {
        await json({ detail: answer.error }, 422);
        return true;
      }
      const bytes = Buffer.from(answer.bytes ?? "", "base64");
      const head = JSON.parse(bytes.toString("utf8", 4, 4 + bytes.readUInt32LE(0))) as { start: number; end: number };
      call.answer = { start: head.start, end: head.end };
      await route.fulfill({
        status: 200,
        headers: { "Content-Type": "application/octet-stream" },
        body: bytes,
      });
      return true;
    }
    if (p === "/api/fx/trace") {
      const body = JSON.parse(req.postData() ?? "{}") as { source_id: string; chain: ChainJson };
      const src = this.sources.get(body.source_id);
      if (!src) {
        await json({ detail: "source not found" }, 404);
        return true;
      }
      const target = (body.chain.modules ?? []).find((m) => m.id === body.chain.stop_after);
      if (!target || target.enabled === false || !["compressor", "gate", "de_esser", "limiter", "clipper", "multiband_compressor"].includes(target.type)) {
        await json({ detail: "no trace" }, 422);
        return true;
      }
      // Its input: the chain through it with it bypassed.
      const bypassed = (body.chain.modules ?? []).map((m) => (m === target ? { ...m, enabled: false } : m));
      const { chs } = renderChain(src, { ...body.chain, modules: bypassed });
      const t = mockTrace(chs, src.sampleRate, target);
      let minAt = 0;
      t.gainDb.forEach((g, i) => {
        if (g < t.gainDb[minAt]) minAt = i;
      });
      const bands = t.bandsDb ?? [];
      const out = new Float32Array((2 + bands.length) * t.gainDb.length);
      [t.levelDb, t.gainDb, ...bands].forEach((series, i) => out.set(series, i * t.gainDb.length));
      this.traceCalls += 1;
      await route.fulfill({
        status: 200,
        headers: {
          "Content-Type": "application/octet-stream",
          "X-Fx-Trace-Hop": String(t.hop),
          "X-Fx-Trace-Count": String(t.gainDb.length),
          "X-Fx-Trace-Min-Db": String(Math.min(0, t.gainDb[minAt] ?? 0)),
          "X-Fx-Trace-Min-At": String(minAt),
          "X-Fx-Trace-Bands": String(bands.length),
        },
        body: Buffer.from(out.buffer),
      });
      return true;
    }
    if (p === "/api/fx/variations") {
      // Takes are copies of the chain's output at slightly different gains: the generator itself
      // is tested in tests/test_variations.py. The body follows backend/fx/routes.py.
      const body = JSON.parse(req.postData() ?? "{}") as {
        source_id: string;
        chain: ChainJson;
        spec: { count: number };
        seed: number | null;
        indices: number[] | null;
        base_name: string;
      };
      const src = this.sources.get(body.source_id);
      if (!src) {
        await json({ detail: "source not found" }, 404);
        return true;
      }
      if (this.variationsDelayMs > 0) {
        await new Promise((r) => setTimeout(r, this.variationsDelayMs));
      }
      const { chs } = renderChain(src, body.chain);
      const seed = body.seed ?? this.nextSeed++;
      const all = Array.from({ length: body.spec.count }, (_, i) => i);
      const takes = (body.indices ?? all).map((i) => {
        const audio = scaled(chs, 1 - 0.05 * i);
        return {
          audio,
          json: {
            index: i,
            name: `${body.base_name}_var_${String(i + 1).padStart(2, "0")}`,
            seed: seed + i,
            channels: audio.length,
            frames: audio[0]?.length ?? 0,
            scale: 1,
            semitones: 0.5 * (i - 2),
            length_ratio: 1,
            level_db: 0,
            tilt_db: 0,
            attack_db: 0,
            timing_ms: 0,
            pitch_curve: Array(64).fill(0),
            volume_curve: Array(64).fill(0),
          },
        };
      });
      this.variationsCalls.push({ seed: body.seed, indices: body.indices, count: body.spec.count });
      const head = Buffer.from(
        JSON.stringify({
          seed,
          sample_rate: src.sampleRate,
          format: "f32",
          takes: takes.map((t) => t.json),
        }),
        "utf-8"
      );
      const len = Buffer.alloc(4);
      len.writeUInt32LE(head.length, 0);
      await route.fulfill({
        status: 200,
        headers: { "Content-Type": "application/octet-stream" },
        body: Buffer.concat([
          len,
          head,
          ...takes.map((t) => Buffer.from(planar(t.audio).buffer)),
        ]),
      });
      return true;
    }
    if (p === "/api/fx/loop-candidates") {
      const body = JSON.parse(req.postData() ?? "{}") as LoopSearchBody;
      this.loopSearches.push(body);
      const src = this.sources.get(body.source_id);
      if (!src) {
        await json({ detail: "source not found" }, 404);
        return true;
      }
      await json(mockLoopCandidates(renderChain(src, body.chain).chs, src.sampleRate, body));
      return true;
    }
    await json({ detail: "Not found" }, 404);
    return true;
  }
}
