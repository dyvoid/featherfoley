/**
 * Client for the backend effects chain, /api/fx (ADR 0011).
 *
 * A Studio session registers its source once (a library file or a dropped file is decoded by
 * the backend; rendered audio is uploaded as float32) and renders chains over it. Renders come
 * back planar: float32 on this machine, or int16 scaled to the render's peak when the page is
 * served to another machine, which halves the transfer.
 */
import type { DynamicsTrace } from "../chain/dynamics";
import type { StoredAs } from "./outputFormat";

export interface FxModuleSpec {
  id: string;
  type: string;
  version: number;
  enabled?: boolean;
  params?: Record<string, unknown>;
}

export interface FxChainSpec {
  version: 1;
  /** [start, end) in source frames; null renders the whole source. */
  region: [number, number] | null;
  modules: FxModuleSpec[];
  /** The Output fader (dB), after every module. */
  output_gain_db?: number;
  /** Render only through this module (and without the fader): the module view. */
  stop_after?: string | null;
}

/** Display values a module reported, e.g. the soft clip threshold or a gain's scale. */
export type FxModuleInfo = Record<string, number>;

export interface FxRender {
  channels: Float32Array[];
  sampleRate: number;
  /** By module id; modules that report nothing are absent. */
  info: Record<string, FxModuleInfo>;
  renderMs: number;
  renderedModules: number;
  /** What the source file was stored as: the values an export's "Source" stands for. */
  storedAs: StoredAs;
}

/** How the takes of a Variations batch differ (backend/fx/variation_spec.py). */
export interface VariationSpec {
  mode: "foley" | "melodic";
  count: number;
  pitch_shift: number;
  drift_amount: number;
  volume_amount: number;
  control_points: number;
  link_pitch_and_volume: boolean;
  tone_spread: number;
  protect_start_pct: number;
  protect_end_pct: number;
  length_spread_pct: number;
  preserve_formants: boolean;
  attack_snap: number;
}

export interface VariationsRequest {
  /** The chain whose output the takes are made from (the edit page's render). */
  chain: FxChainSpec;
  spec: VariationSpec;
  /** The batch seed; the backend picks one when omitted. */
  seed?: number;
  /** Only these takes of the batch (a re-roll). */
  indices?: number[];
  /** Names are `<base_name>_var_01` and on. */
  baseName: string;
}

/** One take, as the backend made it. */
export interface FxTake {
  index: number;
  name: string;
  /** The take's own seed (the batch seed and index make it). */
  seed: number;
  channels: Float32Array[];
  sampleRate: number;
  durationS: number;
  /** Overall pitch shift in semitones. */
  semitones: number;
  /** Drift and volume curves in [-1, 1], and the first channel's peak envelope in [0, 1]. */
  pitchCurve: number[];
  volumeCurve: number[];
  peaks: number[];
}

export interface FxVariations {
  seed: number;
  takes: FxTake[];
}

interface TakeJson {
  index: number;
  name: string;
  seed: number;
  channels: number;
  frames: number;
  scale: number;
  semitones: number;
  pitch_curve: number[];
  volume_curve: number[];
  peaks: number[];
}

export type FxSourceRef =
  | { kind: "library"; fileId: string }
  | { kind: "file"; file: File }
  | { kind: "pcm"; channels: readonly Float32Array[]; sampleRate: number };

interface SourceJson {
  source_id: string;
  channels: number;
  frames: number;
  sample_rate: number;
  stored_as: StoredAs;
}

/** A loop suggestion, in frames of the searched chain's output (ADR 0030). */
export interface LoopCandidate {
  start: number;
  /** Exclusive. */
  end: number;
  /** Join quality in [0, 1]. */
  score: number;
  /** The length is the source's own repetition period. */
  period: boolean;
}

export interface LoopSearchRequest {
  /** pairs: start and end both free; fixed_end: keep loopEnd and find starts for it. */
  mode: "pairs" | "fixed_end";
  loopEnd?: number;
  minLengthS: number;
  /** Audio compared on each side of a join. */
  windowMs: number;
}

export interface LoopSearchResult {
  /** Length of the searched audio, to check it is still the one on screen. */
  frames: number;
  candidates: LoopCandidate[];
  /** Why there are none, for the user. */
  reason: string | null;
}

/** Thrown when the backend stopped this render because a newer one for the source started. */
export class FxSuperseded extends Error {
  constructor() {
    super("superseded");
  }
}

export type FxFormat = "f32" | "i16";

/** float32 on the machine running the backend; scaled int16 from other machines. */
export function preferredFormat(hostname = window.location.hostname): FxFormat {
  const h = hostname.replace(/^\[|\]$/g, "");
  return h === "localhost" || h === "::1" || h.startsWith("127.") ? "f32" : "i16";
}

async function failure(res: Response): Promise<Error> {
  let detail = `${res.status} ${res.statusText}`;
  try {
    const body = (await res.json()) as { detail?: unknown };
    if (typeof body.detail === "string") {
      detail = body.detail;
    }
  } catch {
    // not JSON
  }
  return new Error(detail);
}

function planarBody(channels: readonly Float32Array[]): Blob {
  // A Blob streams; one large typed-array body can crash the tab.
  return new Blob(channels.map((ch) => new Float32Array(ch)));
}

/** Split a planar render body into channels. */
export function decodePlanar(
  buf: ArrayBuffer,
  channels: number,
  frames: number,
  format: FxFormat,
  scale: number
): Float32Array[] {
  const out: Float32Array[] = [];
  if (format === "f32") {
    // Views over the body: a copy would double the memory of a long render.
    for (let c = 0; c < channels; c++) {
      out.push(new Float32Array(buf, c * frames * 4, frames));
    }
    return out;
  }
  const ints = new Int16Array(buf);
  const k = scale / 32767;
  for (let c = 0; c < channels; c++) {
    const ch = new Float32Array(frames);
    const base = c * frames;
    for (let i = 0; i < frames; i++) {
      ch[i] = ints[base + i] * k;
    }
    out.push(ch);
  }
  return out;
}

/**
 * A variations body: a little-endian uint32 byte length, that many bytes of JSON, then each
 * take's planar audio in the JSON's order.
 */
export function decodeVariations(buf: ArrayBuffer): FxVariations {
  const n = new DataView(buf).getUint32(0, true);
  const head = JSON.parse(new TextDecoder().decode(new Uint8Array(buf, 4, n))) as {
    seed: number;
    sample_rate: number;
    format: FxFormat;
    takes: TakeJson[];
  };
  let pos = 4 + n;
  const bytes = head.format === "f32" ? 4 : 2;
  const takes = head.takes.map((t): FxTake => {
    const size = t.channels * t.frames * bytes;
    // Copied out so each take is aligned for its typed arrays and owns its memory.
    const part = buf.slice(pos, pos + size);
    pos += size;
    return {
      index: t.index,
      name: t.name,
      seed: t.seed,
      channels: decodePlanar(part, t.channels, t.frames, head.format, t.scale),
      sampleRate: head.sample_rate,
      durationS: t.frames / Math.max(1, head.sample_rate),
      semitones: t.semitones,
      pitchCurve: t.pitch_curve,
      volumeCurve: t.volume_curve,
      peaks: t.peaks,
    };
  });
  return { seed: head.seed, takes };
}

export class FxSession {
  private sourceId: string | null = null;
  private registering: Promise<SourceJson> | null = null;
  private closed = false;

  constructor(
    private readonly ref: FxSourceRef,
    private readonly format: FxFormat = preferredFormat()
  ) {}

  /** Register the source (once; again after the backend dropped it). */
  private register(signal?: AbortSignal): Promise<SourceJson> {
    if (!this.registering) {
      this.registering = this.post(signal).then(
        (src) => {
          this.sourceId = src.source_id;
          if (this.closed) {
            this.deleteSource();
          }
          return src;
        },
        (err: unknown) => {
          this.registering = null;
          throw err;
        }
      );
    }
    return this.registering;
  }

  private async post(signal?: AbortSignal): Promise<SourceJson> {
    const ref = this.ref;
    let res: Response;
    if (ref.kind === "library") {
      res = await fetch("/api/fx/sources/library", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ file_id: ref.fileId }),
        signal,
      });
    } else if (ref.kind === "file") {
      res = await fetch(`/api/fx/sources/file?name=${encodeURIComponent(ref.file.name)}`, {
        method: "POST",
        body: ref.file,
        signal,
      });
    } else {
      const q = `channels=${ref.channels.length}&sample_rate=${ref.sampleRate}`;
      res = await fetch(`/api/fx/sources/upload?${q}`, {
        method: "POST",
        body: planarBody(ref.channels),
        signal,
      });
    }
    if (!res.ok) {
      throw await failure(res);
    }
    return (await res.json()) as SourceJson;
  }

  /** Render `chain` over the source. Throws FxSuperseded when a newer render overtook it. */
  async render(chain: FxChainSpec, signal?: AbortSignal): Promise<FxRender> {
    for (let attempt = 0; ; attempt++) {
      const src = await this.register(signal);
      const res = await fetch(`/api/fx/render?format=${this.format}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ source_id: src.source_id, chain }),
        signal,
      });
      if (res.status === 404 && attempt === 0) {
        // The backend dropped the source (cache budget, restart): register it again.
        this.registering = null;
        this.sourceId = null;
        continue;
      }
      if (res.status === 409) {
        throw new FxSuperseded();
      }
      if (!res.ok) {
        throw await failure(res);
      }
      const h = res.headers;
      const channels = Number(h.get("X-Fx-Channels"));
      const frames = Number(h.get("X-Fx-Frames"));
      const format = (h.get("X-Fx-Format") ?? this.format) as FxFormat;
      const buf = await res.arrayBuffer();
      return {
        channels: decodePlanar(buf, channels, frames, format, Number(h.get("X-Fx-Scale") ?? 1)),
        sampleRate: Number(h.get("X-Fx-Sample-Rate")),
        info: JSON.parse(h.get("X-Fx-Info") ?? "{}") as Record<string, FxModuleInfo>,
        renderMs: Number(h.get("X-Fx-Render-Ms") ?? 0),
        renderedModules: Number(h.get("X-Fx-Rendered-Modules") ?? 0),
        storedAs: src.stored_as,
      };
    }
  }

  /** Where the silence at both ends of the source ends: [start, end) in source frames. The
   * detection is backend/fx/region.py's, shared with `fx render --trim-silence`. */
  async detectSilence(signal?: AbortSignal): Promise<{ start: number; end: number; frames: number }> {
    for (let attempt = 0; ; attempt++) {
      const src = await this.register(signal);
      const res = await fetch(`/api/fx/sources/${encodeURIComponent(src.source_id)}/silence`, {
        method: "POST",
        signal,
      });
      if (res.status === 404 && attempt === 0) {
        this.registering = null;
        this.sourceId = null;
        continue;
      }
      if (!res.ok) {
        throw await failure(res);
      }
      const j = (await res.json()) as { start_frame: number; end_frame: number; frames: number };
      return { start: j.start_frame, end: j.end_frame, frames: j.frames };
    }
  }

  /** The gain-reduction trace of the dynamics module `chain.stop_after` names, measured by the
   * backend from that module's input and output (backend/fx/traces.py). */
  async trace(chain: FxChainSpec, signal?: AbortSignal): Promise<DynamicsTrace> {
    for (let attempt = 0; ; attempt++) {
      const src = await this.register(signal);
      const res = await fetch("/api/fx/trace", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ source_id: src.source_id, chain }),
        signal,
      });
      if (res.status === 404 && attempt === 0) {
        // The backend dropped the source (cache budget, restart): register it again.
        this.registering = null;
        this.sourceId = null;
        continue;
      }
      if (!res.ok) {
        throw await failure(res);
      }
      const h = res.headers;
      const count = Number(h.get("X-Fx-Trace-Count"));
      const body = new Float32Array(await res.arrayBuffer());
      return {
        hop: Number(h.get("X-Fx-Trace-Hop")),
        levelDb: body.slice(0, count),
        gainDb: body.slice(count, 2 * count),
        minGainDb: Number(h.get("X-Fx-Trace-Min-Db")),
        minAt: Number(h.get("X-Fx-Trace-Min-At")),
      };
    }
  }

  /** Round-robin takes of `req.chain`'s output, made by the backend (backend/fx/variations.py). */
  async variations(req: VariationsRequest, signal?: AbortSignal): Promise<FxVariations> {
    for (let attempt = 0; ; attempt++) {
      const src = await this.register(signal);
      const res = await fetch(`/api/fx/variations?format=${this.format}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          source_id: src.source_id,
          chain: req.chain,
          spec: req.spec,
          seed: req.seed ?? null,
          indices: req.indices ?? null,
          base_name: req.baseName,
        }),
        signal,
      });
      if (res.status === 404 && attempt === 0) {
        // The backend dropped the source (cache budget, restart): register it again.
        this.registering = null;
        this.sourceId = null;
        continue;
      }
      if (!res.ok) {
        throw await failure(res);
      }
      return decodeVariations(await res.arrayBuffer());
    }
  }

  /** Loop suggestions for the output of `chain` (the backend renders it, usually from cache). */
  async loopCandidates(
    chain: FxChainSpec,
    req: LoopSearchRequest,
    signal?: AbortSignal
  ): Promise<LoopSearchResult> {
    for (let attempt = 0; ; attempt++) {
      const src = await this.register(signal);
      const res = await fetch("/api/fx/loop-candidates", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          source_id: src.source_id,
          chain,
          mode: req.mode,
          loop_end: req.loopEnd ?? null,
          min_length_s: req.minLengthS,
          window_ms: req.windowMs,
        }),
        signal,
      });
      if (res.status === 404 && attempt === 0) {
        this.registering = null;
        this.sourceId = null;
        continue;
      }
      if (!res.ok) {
        throw await failure(res);
      }
      return (await res.json()) as LoopSearchResult;
    }
  }

  /** Free the backend's copy. Safe to call more than once, and before registering ends. */
  close(): void {
    this.closed = true;
    this.deleteSource();
  }

  private deleteSource(): void {
    const id = this.sourceId;
    this.sourceId = null;
    if (id) {
      void fetch(`/api/fx/sources/${encodeURIComponent(id)}`, {
        method: "DELETE",
        keepalive: true,
      }).catch(() => undefined);
    }
  }
}
