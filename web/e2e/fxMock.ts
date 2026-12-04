// Mock of the backend effects chain (/api/fx/*, ADR 0011) for the e2e suite.
//
// The real modules are tested in tests/test_fx.py; this renders close enough for the UI
// tests: exact gain, normalize, reverse, DC and fades, the app's own biquads for the EQ, the
// soft clip curve without oversampling, and Pitch as a pass-through. Bodies are float32 (the
// page runs on localhost).
import type { Route } from "@playwright/test";
import { readFileSync } from "node:fs";

// The real registry, kept current by tests/test_fx.py (uv run python -m featherfoley.fx.snapshot).
const registry: unknown = JSON.parse(
  readFileSync(new URL("./fxModules.json", import.meta.url), "utf-8")
);
import { applyEq, DEFAULT_EQ_SPEC, type EqSpec } from "../src/editor/audio/eq";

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
      return applyEq(chs, sr, eqSpecOf(p));
    case "pitch":
      // Not shifted: the real module is tested in tests/test_fx.py; the length is kept, as there.
      return chs.map((ch) => ch.slice());
    case "compressor":
    case "gate":
    case "de_esser":
      // Not processed: the real modules are tested in tests/test_fx_filters.py; length kept.
      return chs.map((ch) => ch.slice());
    case "clipper": {
      const t = peakOf(chs) * Math.pow(10, -Math.min(12, num(p, "reduction_db", 3)) / 20);
      const k = t * (1 - 0.6 * Math.max(0, Math.min(1, num(p, "knee", 0.5))));
      info[m.id] = { threshold: t };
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
    default:
      throw new Error(`unknown module type ${m.type}`);
  }
}

export class FxMock {
  readonly sources = new Map<string, Source>();
  private nextId = 1;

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
      const body = JSON.parse(req.postData() ?? "{}") as {
        source_id: string;
        chain: {
          region?: [number, number] | null;
          modules?: ModuleSpec[];
          output_gain_db?: number;
          stop_after?: string | null;
        };
      };
      const src = this.sources.get(body.source_id);
      if (!src) {
        await json({ detail: "source not found" }, 404);
        return true;
      }
      const [r0, r1] = body.chain.region ?? [0, src.channels[0]?.length ?? 0];
      let chs = src.channels.map((ch) => ch.slice(r0, r1));
      const info: Record<string, Record<string, number>> = {};
      const stopAfter = body.chain.stop_after ?? null;
      for (const m of body.chain.modules ?? []) {
        if (m.enabled === false) {
          if (m.id === stopAfter) break;
          continue;
        }
        const inPeak = peakOf(chs);
        chs = renderModule(chs, src.sampleRate, m, info);
        info[m.id] = { in_peak: inPeak, out_peak: peakOf(chs), ...info[m.id] };
        if (m.id === stopAfter) break;
      }
      const out = stopAfter === null ? body.chain.output_gain_db ?? 0 : 0;
      if (out !== 0) chs = scaled(chs, Math.pow(10, out / 20));
      const frames = chs[0]?.length ?? 0;
      const planar = new Float32Array(frames * chs.length);
      chs.forEach((ch, c) => planar.set(ch, c * frames));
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
        },
        body: Buffer.from(planar.buffer),
      });
      return true;
    }
    await json({ detail: "Not found" }, 404);
    return true;
  }
}
