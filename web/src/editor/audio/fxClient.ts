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
  /** Fold the output to one channel after the fader (backend/fx/chain.py, ADR 0039). */
  mono?: MonoMode;
}

/** The Output's channel switch: keep the channels, mix them, or keep one. */
export type MonoMode = "off" | "mix" | "left" | "right";

/** What the output stage reported: with a mono mix, its loss and whether that flags cancellation. */
export interface FxOutputInfo {
  mono_loss_db?: number;
  /** 1 when out-of-phase content cancels in the mono mix. */
  mono_cancels?: number;
}

/** Display values a module reported, e.g. the soft clip threshold or a gain's scale. */
export type FxModuleInfo = Record<string, number>;

export interface FxRender {
  channels: Float32Array[];
  sampleRate: number;
  /** By module id; modules that report nothing are absent. */
  info: Record<string, FxModuleInfo>;
  /** What the output stage reported (empty unless the output is mixed to mono). */
  output: FxOutputInfo;
  renderMs: number;
  renderedModules: number;
  /** What the source file was stored as: the values an export's "Source" stands for. */
  storedAs: StoredAs;
}

/** How the takes of a Variations batch differ (backend/fx/variation_spec.py). */
export interface VariationSpec {
  count: number;
  pitch_style: "natural" | "fixed_length";
  pitch_cents: number;
  snap_to_notes: boolean;
  movement_cents: number;
  level_db: number;
  tone_db: number;
  attack_db: number;
  timing_ms: number;
  tail_pct: number;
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
  /** Pitch and level over the take in [-1, 1] of the spec's ranges. */
  pitchCurve: number[];
  volumeCurve: number[];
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

/** Where a loop's crossfade material comes from (backend/fx/loop_spec.py). */
export type BakeMode = "auto" | "pre" | "post" | "head";
/** The placement a bake used: auto, or one without room, falls back. */
export type ResolvedMode = "pre" | "post" | "head";

/** The Loop page's crossfade settings; the defaults come from the registry. */
export interface LoopSpec {
  fade_ms: number;
  placement: BakeMode;
}

export interface LoopRequest {
  /** The loop points asked for, in frames of the chain's output. */
  start: number;
  end: number;
  /** Move both onto the nearest rising zero crossing first. */
  snap: boolean;
  /** Then move the point that brings the crossfade's two sides into phase, if one does. */
  align: boolean;
  spec: LoopSpec;
  /** Also send the baked loop (once the points settle). */
  audio: boolean;
}

/** How smooth the baked loop's wrap is. */
export interface SeamMetrics {
  stepDelta: number;
  slopeContinuity: number;
  energyMatch: number;
  /** How well the level holds through the crossfade, in [0, 1]. */
  levelContinuity: number;
  /** The crossfade's largest departure (dB) from its two sides' level; negative is a dip. */
  levelDevDb: number;
  /** All in one, in [0, 1]. */
  seamScore: number;
}

/** The backend's loop of a chain's output (backend/fx/loop.py). */
export interface LoopResult {
  /** Length of the looped audio, to check it is still the one on screen. */
  frames: number;
  sampleRate: number;
  /** The loop points used: snapped and aligned when asked, clamped. */
  start: number;
  end: number;
  mode: ResolvedMode;
  /** The crossfade used, in frames (head: at most half the region). */
  fade: number;
  /** Frames between `start` and the baked loop's first frame (head: the crossfade). */
  headSkip: number;
  /** Frames in the baked loop. */
  length: number;
  /** The crossfade sits at the baked loop's start (post), not its end. */
  fadeAtHead: boolean;
  /** Whether pre and post have room for the crossfade asked for. */
  fits: { pre: boolean; post: boolean };
  metrics: SeamMetrics;
  /** Channel 0 on both sides of the wrap: the loop's last frames, then its first. */
  seam: { tail: Float32Array; head: Float32Array };
  /** The baked crossfade, drawn over the sound at `at`: each channel's min and max per block
   * of `block` frames (a block of 1 is the audio itself). */
  crossfade: { at: number; frames: number; block: number; mins: Float32Array[]; maxs: Float32Array[] };
  /** The baked loop, when asked for. */
  channels: Float32Array[] | null;
}

interface LoopJson {
  frames: number;
  sample_rate: number;
  start: number;
  end: number;
  mode: ResolvedMode;
  fade: number;
  head_skip: number;
  length: number;
  fade_at_head: boolean;
  fits: { pre: boolean; post: boolean };
  metrics: {
    step_delta: number;
    slope_continuity: number;
    energy_match: number;
    level_continuity: number;
    level_dev_db: number;
    seam_score: number;
  };
  seam: { frames: number };
  overview: { at: number; frames: number; block: number; blocks: number; channels: number };
  audio: { format: FxFormat; scale: number; channels: number } | null;
}

/** A loop body: a uint32 JSON length, the JSON, then the parts backend/fx/routes.py lists. */
export function decodeLoop(buf: ArrayBuffer): LoopResult {
  const n = new DataView(buf).getUint32(0, true);
  const j = JSON.parse(new TextDecoder().decode(new Uint8Array(buf, 4, n))) as LoopJson;
  let pos = 4 + n;
  // Copied out: the parts after the JSON are not aligned for float32 views.
  const floats = (count: number): Float32Array => {
    const out = new Float32Array(buf.slice(pos, pos + count * 4));
    pos += count * 4;
    return out;
  };
  const tail = floats(j.seam.frames);
  const head = floats(j.seam.frames);
  const ov = j.overview;
  const mins = Array.from({ length: ov.channels }, () => floats(ov.blocks));
  const maxs = Array.from({ length: ov.channels }, () => floats(ov.blocks));
  let channels: Float32Array[] | null = null;
  if (j.audio) {
    const bytes = j.audio.format === "f32" ? 4 : 2;
    const size = j.audio.channels * j.length * bytes;
    channels = decodePlanar(buf.slice(pos, pos + size), j.audio.channels, j.length, j.audio.format, j.audio.scale);
  }
  return {
    frames: j.frames,
    sampleRate: j.sample_rate,
    start: j.start,
    end: j.end,
    mode: j.mode,
    fade: j.fade,
    headSkip: j.head_skip,
    length: j.length,
    fadeAtHead: j.fade_at_head,
    fits: j.fits,
    metrics: {
      stepDelta: j.metrics.step_delta,
      slopeContinuity: j.metrics.slope_continuity,
      energyMatch: j.metrics.energy_match,
      levelContinuity: j.metrics.level_continuity,
      levelDevDb: j.metrics.level_dev_db,
      seamScore: j.metrics.seam_score,
    },
    seam: { tail, head },
    crossfade: { at: ov.at, frames: ov.frames, block: ov.block, mins, maxs },
    channels,
  };
}

/** The Split page's settings (backend/fx/split_spec.py); defaults and ranges come from the registry. */
export interface SplitSpec {
  /** Below this level (dBFS) a hop counts as silence. */
  threshold_db: number;
  /** A silence must last this long to become a cut. */
  min_pause_ms: number;
  /** Pause kept at each edge of a piece, at most half the pause. */
  padding_ms: number;
  /** Pieces shorter than this (without padding) merge into a neighbour. */
  min_piece_ms: number;
  /** Fade each piece in and out at its cut edges. */
  fade: boolean;
  /** Length of that fade. */
  fade_ms: number;
}

/** A silence in frames, [start, end). */
export interface SplitPause {
  start: number;
  end: number;
}

/** A cut between two pieces, as the backend planned it. */
export interface SplitCut {
  /** Midpoint of the pause (a cut by hand: where it is, snapped); the id for joining it. */
  at: number;
  pause: SplitPause;
  /**
   * "cut" splits here; "joined" was joined by hand (click to cut again);
   * "merged" is joined because a side is shorter than the minimum piece;
   * "manual" was placed by hand (click removes it, drag moves it);
   * "moved" was dragged away, a cut by hand took over (click to cut here again).
   */
  state: "cut" | "joined" | "merged" | "manual" | "moved";
  /** A cut by hand's id (stable while it is dragged), joined or not. */
  id?: number;
}

/** An output file in frames, padding included, [start, end). */
export interface SplitSegment {
  start: number;
  end: number;
}

/** A piece as the page lists it: one range of an output file, which holds several once joined. */
export interface SplitRow extends SplitSegment {
  /** Index of the file it belongs to (`SplitResult.segments`). */
  piece: number;
  /** Indexes of the cuts between it and the next row; joining the two joins them all. */
  link: number[];
}

/** A cut placed by hand, at a frame (the backend snaps it to a zero crossing). */
export interface ManualCut {
  id: number;
  at: number;
  /** Joined: it splits nothing but stays, so the pieces can be unjoined again. */
  joined?: boolean;
}

export interface SplitRequest {
  spec: SplitSpec;
  /** Frames inside pauses whose cut is joined by hand. */
  joinedAt: readonly number[];
  /** Frames inside pauses whose cut was dragged away. */
  movedAt: readonly number[];
  manualCuts: readonly ManualCut[];
  /** Frames inside pieces that are left out of the output. */
  leftOutAt: readonly number[];
  /** Names given to pieces by hand, each on the piece holding its frame. */
  names: readonly { at: number; name: string }[];
  baseName: string;
}

/** The Split page's plan for a chain's output (backend/fx/split.py). */
export interface SplitResult {
  /** Length of the split audio, to check it is still the one on screen. */
  frames: number;
  /** The output files. */
  segments: SplitSegment[];
  /** The pieces listed: every range of every file, in order. */
  rows: SplitRow[];
  /** Every cut between the sound regions, joined ones included, in order. */
  cuts: SplitCut[];
  /** Per file: its output name. */
  names: string[];
  /** Per file: false when it is left out. */
  included: boolean[];
  /** The included pieces as one sound: spans of the audio copied in order, where each
   * included piece starts in it, and whether anything was cut out. */
  joined: { spans: [number, number][]; starts: number[]; cut: boolean };
}

interface SplitJson {
  frames: number;
  pieces: { start: number; end: number; name: string; included: boolean }[];
  rows: SplitRow[];
  cuts: {
    at: number;
    pause_start: number;
    pause_end: number;
    state: SplitCut["state"];
    id: number | null;
  }[];
  joined: SplitResult["joined"];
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
    };
  });
  return { seed: head.seed, takes };
}

/** A split output body: a little-endian uint32 byte length, that many bytes of JSON, then each output's planar audio. */
export function decodeSplitOutput(buf: ArrayBuffer): { name: string; channels: Float32Array[] }[] {
  const n = new DataView(buf).getUint32(0, true);
  const head = JSON.parse(new TextDecoder().decode(new Uint8Array(buf, 4, n))) as {
    format: FxFormat;
    outputs: { name: string; channels: number; frames: number; scale: number }[];
  };
  let pos = 4 + n;
  const bytes = head.format === "f32" ? 4 : 2;
  return head.outputs.map((o) => {
    const size = o.channels * o.frames * bytes;
    const part = buf.slice(pos, pos + size);
    pos += size;
    return { name: o.name, channels: decodePlanar(part, o.channels, o.frames, head.format, o.scale) };
  });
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
        output: JSON.parse(h.get("X-Fx-Output") ?? "{}") as FxOutputInfo,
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
      const bands = Number(h.get("X-Fx-Trace-Bands") ?? 0);
      const body = new Float32Array(await res.arrayBuffer());
      return {
        hop: Number(h.get("X-Fx-Trace-Hop")),
        levelDb: body.slice(0, count),
        gainDb: body.slice(count, 2 * count),
        minGainDb: Number(h.get("X-Fx-Trace-Min-Db")),
        minAt: Number(h.get("X-Fx-Trace-Min-At")),
        bandsDb: Array.from({ length: bands }, (_, b) => body.slice((2 + b) * count, (3 + b) * count)),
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

  /** The Loop page's loop of the output of `chain` (the backend renders it, usually from
   * cache): its layout, seam view and metrics, and with `req.audio` the baked loop. */
  async loop(chain: FxChainSpec, req: LoopRequest, signal?: AbortSignal): Promise<LoopResult> {
    for (let attempt = 0; ; attempt++) {
      const src = await this.register(signal);
      const res = await fetch(`/api/fx/loop?format=${this.format}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          source_id: src.source_id,
          chain,
          start: req.start,
          end: req.end,
          snap: req.snap,
          align: req.align,
          spec: req.spec,
          audio: req.audio,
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
      return decodeLoop(await res.arrayBuffer());
    }
  }

  /** The Split page's pieces and cuts for the output of `chain` (the backend renders it,
   * usually from cache, and keeps its level envelope while the settings change). */
  async split(chain: FxChainSpec, req: SplitRequest, signal?: AbortSignal): Promise<SplitResult> {
    for (let attempt = 0; ; attempt++) {
      const src = await this.register(signal);
      const res = await fetch("/api/fx/split", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          source_id: src.source_id,
          chain,
          spec: req.spec,
          joined_at: req.joinedAt,
          moved_at: req.movedAt,
          manual_cuts: req.manualCuts,
          left_out_at: req.leftOutAt,
          names: req.names,
          base_name: req.baseName,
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
      const j = (await res.json()) as SplitJson;
      return {
        frames: j.frames,
        segments: j.pieces.map((p) => ({ start: p.start, end: p.end })),
        rows: j.rows,
        names: j.pieces.map((p) => p.name),
        included: j.pieces.map((p) => p.included),
        cuts: j.cuts.map((c) => ({
          at: c.at,
          pause: { start: c.pause_start, end: c.pause_end },
          state: c.state,
          ...(c.id === null ? {} : { id: c.id }),
        })),
        joined: j.joined,
      };
    }
  }

  /**
   * What Download and Save write for the split `req` makes, with the fades in (the backend
   * makes them): each included piece, or with `oneFile` the one joined sound.
   */
  async splitOutput(
    chain: FxChainSpec,
    req: SplitRequest,
    oneFile: boolean,
    signal?: AbortSignal
  ): Promise<{ name: string; channels: Float32Array[] }[]> {
    for (let attempt = 0; ; attempt++) {
      const src = await this.register(signal);
      const res = await fetch(`/api/fx/split/output?format=${this.format}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          source_id: src.source_id,
          chain,
          spec: req.spec,
          joined_at: req.joinedAt,
          moved_at: req.movedAt,
          manual_cuts: req.manualCuts,
          left_out_at: req.leftOutAt,
          names: req.names,
          base_name: req.baseName,
          one_file: oneFile,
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
      return decodeSplitOutput(await res.arrayBuffer());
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
