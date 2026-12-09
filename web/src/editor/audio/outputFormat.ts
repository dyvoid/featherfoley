/**
 * Output format chosen in the Save / Download dialog. Every output is sent to
 * the backend as lossless WAV and encoded there (POST /api/transcode, or
 * library/save), which also dithers 16-bit targets (ADR 0026). What can be
 * chosen comes from the backend (`output_formats`, GET /api/output-formats),
 * so its tables live in one place.
 */
import { encodeWav, WavFormat } from "./wav";

export type OutputFormat = "wav" | "flac" | "mp3" | "ogg" | "opus";

export interface OutputSpec {
  format: OutputFormat;
  /** WAV and FLAC; 32 means 32-bit float (WAV only). null is "Source": the source's depth,
   * as `StoredAs.outputs` resolves it for the format. */
  bitDepth: number | null;
  /** Lossy formats, kbps. */
  bitrate: number;
  /** Resample to this rate (Hz); null is "Source": the source's rate, or the nearest the
   * format takes (`StoredAs.outputs`). */
  sampleRate: number | null;
}

/** A spec with "Source" turned into numbers for one source: what is sent and encoded. */
export interface ResolvedSpec extends Omit<OutputSpec, "bitDepth"> {
  bitDepth: number;
}

/** What the Studio's source file was stored as, from the backend when it is registered;
 * the values an export's "Source" options stand for. */
export interface StoredAs {
  /** The file's type, from its extension ("WAV", "MP3"); empty when unknown. */
  kind: string;
  sample_rate: number;
  /** Bits per sample; null for a lossy or unknown source. */
  bit_depth: number | null;
  /** Floating-point samples. */
  float: boolean;
  /** Per format, the bit depth (null for lossy formats) and sample rate "Source" becomes. */
  outputs: Record<OutputFormat, { bit_depth: number | null; sample_rate: number }>;
}

/** One format as the backend describes it. */
export interface FormatInfo {
  format: OutputFormat;
  label: string;
  extension: string;
  /** Takes a bit depth; otherwise a bitrate. */
  lossless: boolean;
  bit_depths: number[];
  bitrates_kbps: number[];
  sample_rates: number[];
}

export interface FormatCatalog {
  formats: FormatInfo[];
  default_bit_depth: number;
  default_bitrate_kbps: number;
}

let pendingCatalog: Promise<FormatCatalog> | null = null;

/** The output formats, fetched once per page load (a failed fetch is retried on the next call). */
export function fetchFormatCatalog(): Promise<FormatCatalog> {
  if (!pendingCatalog) {
    pendingCatalog = fetch("/api/output-formats")
      .then(async (r) => {
        if (!r.ok) {
          throw new Error(`Could not load the output formats (${r.status})`);
        }
        return (await r.json()) as FormatCatalog;
      })
      .catch((err: unknown) => {
        pendingCatalog = null;
        throw err;
      });
  }
  return pendingCatalog;
}

export function formatInfo(cat: FormatCatalog, format: OutputFormat): FormatInfo {
  return cat.formats.find((f) => f.format === format) ?? cat.formats[0];
}

export const DEFAULT_OUTPUT_SPEC: OutputSpec = {
  format: "wav",
  bitDepth: null,
  bitrate: 192,
  sampleRate: null,
};

export function extensionOf(cat: FormatCatalog, spec: OutputSpec): string {
  return formatInfo(cat, spec.format).extension;
}

/** Keep the spec valid when the format changes (e.g. 32-bit WAV → FLAC, 96 kHz → Opus). */
export function normalizeSpec(cat: FormatCatalog, spec: OutputSpec): OutputSpec {
  const info = cat.formats.find((f) => f.format === spec.format) ?? cat.formats[0];
  const depths = info.bit_depths;
  const rates = info.bitrates_kbps;
  return {
    format: info.format,
    bitDepth:
      spec.bitDepth !== null && depths.length > 0 && !depths.includes(spec.bitDepth)
        ? cat.default_bit_depth
        : spec.bitDepth,
    bitrate:
      rates.length > 0 && !rates.includes(spec.bitrate) ? cat.default_bitrate_kbps : spec.bitrate,
    sampleRate:
      spec.sampleRate !== null && info.sample_rates.includes(spec.sampleRate)
        ? spec.sampleRate
        : null,
  };
}

/** Swap any known audio extension on `name` for the spec's one. */
export function withExtension(cat: FormatCatalog, name: string, spec: OutputSpec): string {
  return `${stripExtension(cat, name)}${extensionOf(cat, spec)}`;
}

export function stripExtension(cat: FormatCatalog, name: string): string {
  const lower = name.toLowerCase();
  for (const { extension } of cat.formats) {
    if (lower.endsWith(extension)) {
      return name.slice(0, -extension.length);
    }
  }
  return name;
}

/** Turn "Source" into this source's values. Without what the source was stored as (audio
 * made in the Studio), "Source" keeps the rate and takes the default bit depth. */
export function resolveSpec(
  cat: FormatCatalog,
  spec: OutputSpec,
  stored: StoredAs | null
): ResolvedSpec {
  const out = stored?.outputs[spec.format];
  const rate = out && out.sample_rate !== stored?.sample_rate ? out.sample_rate : null;
  return {
    ...spec,
    bitDepth: spec.bitDepth ?? out?.bit_depth ?? cat.default_bit_depth,
    sampleRate: spec.sampleRate ?? rate,
  };
}

/** "24-bit", "32-bit float". */
export function bitDepthLabel(bits: number, float = bits === 32): string {
  return float ? `${bits}-bit float` : `${bits}-bit`;
}

export function describeSpec(cat: FormatCatalog, spec: ResolvedSpec): string {
  const info = formatInfo(cat, spec.format);
  const quality = info.lossless
    ? bitDepthLabel(spec.bitDepth)
    : `${spec.bitrate} kbps`;
  const rate = spec.sampleRate ? `, ${spec.sampleRate / 1000} kHz` : "";
  return `${info.label} ${quality}${rate}`;
}

/** The WAV sent to the backend: float only when 32-bit float is wanted. */
export function uploadWav(
  channels: readonly Float32Array[],
  sampleRate: number,
  spec: ResolvedSpec
): ArrayBuffer {
  const fmt: WavFormat =
    spec.format === "wav" && spec.bitDepth === 32 ? "float32" : "int24";
  return encodeWav(channels, sampleRate, fmt);
}

/** Where an output comes from, so the backend can carry the source's metadata and mark
 * loops (ADR 0027). */
export interface OutputSource {
  /** The library file the output was made from; null when the source is not in the library. */
  fileId: string | null;
  /** Seconds into that file where the output's first sample sits; null when the output is
   * not a plain stretch of it (reversed, or made from a replaced source). */
  startS: number | null;
  /** The output is a loop. */
  loop: boolean;
}

/** A named point in an output, in frames of the uploaded audio; written as a WAV cue
 * point (ADR 0027). */
export interface OutputMarker {
  at: number;
  label: string;
}

/** The upload form for /api/transcode and library/save: the audio and any markers. */
export function uploadForm(wav: ArrayBuffer, name: string, markers?: OutputMarker[]): FormData {
  const form = new FormData();
  form.append("file", new Blob([wav], { type: "audio/wav" }), name);
  if (markers && markers.length > 0) {
    form.append("markers", JSON.stringify(markers));
  }
  return form;
}

/** Query parameters for an output's source, understood by library/save and /api/transcode. */
export function sourceParams(source: OutputSource): Record<string, string> {
  const params: Record<string, string> = { loop: String(source.loop) };
  if (source.fileId) {
    params.source_file_id = source.fileId;
    if (source.startS !== null) {
      params.source_start_s = String(Math.max(0, source.startS));
    }
  }
  return params;
}

/** Query parameters understood by library/save and /api/transcode. */
export function specParams(cat: FormatCatalog, spec: ResolvedSpec): Record<string, string> {
  const params: Record<string, string> = formatInfo(cat, spec.format).lossless
    ? { format: spec.format, bit_depth: String(spec.bitDepth) }
    : { format: spec.format, bitrate: String(spec.bitrate) };
  if (spec.sampleRate !== null) {
    params.sample_rate = String(spec.sampleRate);
  }
  return params;
}

/** Encode for download, in the backend like every other output. */
export async function encodeForDownload(
  cat: FormatCatalog,
  channels: readonly Float32Array[],
  sampleRate: number,
  spec: ResolvedSpec,
  source: OutputSource,
  markers?: OutputMarker[]
): Promise<Blob> {
  const form = uploadForm(uploadWav(channels, sampleRate, spec), "export.wav", markers);
  const res = await fetch(
    `/api/transcode?${new URLSearchParams({ ...specParams(cat, spec), ...sourceParams(source) })}`,
    { method: "POST", body: form }
  );
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || `Encoding failed: ${res.statusText}`);
  }
  return res.blob();
}

/** Encode a library sound for download in the backend, from its file: nothing is decoded or
 * uploaded here, and its metadata is carried over (ADR 0027). */
export async function encodeLibraryFile(
  cat: FormatCatalog,
  fileId: string,
  spec: ResolvedSpec
): Promise<Blob> {
  const params = new URLSearchParams({
    ...specParams(cat, spec),
    ...sourceParams({ fileId, startS: 0, loop: false }),
  });
  const res = await fetch(`/api/transcode?${params}`, { method: "POST" });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || `Encoding failed: ${res.statusText}`);
  }
  return res.blob();
}

/** What a library file is stored as, for the "Source" choices. */
export async function fetchStoredAs(fileId: string): Promise<StoredAs> {
  const res = await fetch(`/api/files/${encodeURIComponent(fileId)}/stored-as`);
  if (!res.ok) {
    throw new Error(`Could not read the sound's format (${res.status})`);
  }
  return (await res.json()) as StoredAs;
}

const STORAGE_KEY = "sfx.studio.outputSpec";

/** Last used format, per viewer, as stored: check it with `normalizeSpec` once the
 * catalog is in. Any storage failure falls back to WAV 24. */
export function loadOutputSpec(): OutputSpec {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (raw) {
      const p = JSON.parse(raw) as Partial<OutputSpec>;
      if (typeof p.format === "string") {
        return { ...DEFAULT_OUTPUT_SPEC, ...p } as OutputSpec;
      }
    }
  } catch {
    // ignore
  }
  return DEFAULT_OUTPUT_SPEC;
}

export function storeOutputSpec(spec: OutputSpec): void {
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(spec));
  } catch {
    // ignore
  }
}

export function downloadBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  // Revoking in the same task can cancel the download in some browsers.
  window.setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

const ZIP_KEY = "sfx.studio.zipMulti";

/** Several files download as one zip unless the viewer turned that off. */
export function loadZipMulti(): boolean {
  try {
    return window.localStorage.getItem(ZIP_KEY) !== "0";
  } catch {
    return true;
  }
}

export function storeZipMulti(on: boolean): void {
  try {
    window.localStorage.setItem(ZIP_KEY, on ? "1" : "0");
  } catch {
    // ignore
  }
}
