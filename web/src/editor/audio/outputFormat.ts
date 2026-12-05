/**
 * Output format chosen in the Save / Download dialog. Every output is sent to
 * the backend as lossless WAV and encoded there (POST /api/transcode, or
 * save-edited directly), which also dithers 16-bit targets (ADR 0026).
 */
import { encodeWav, WavFormat } from "./wav";

export type OutputFormat = "wav" | "flac" | "mp3" | "ogg" | "opus";

export interface OutputSpec {
  format: OutputFormat;
  /** WAV and FLAC; 32 means 32-bit float (WAV only). */
  bitDepth: number;
  /** Lossy formats, kbps. */
  bitrate: number;
}

export const FORMAT_CHOICES: { value: OutputFormat; label: string }[] = [
  { value: "wav", label: "WAV" },
  { value: "flac", label: "FLAC" },
  { value: "mp3", label: "MP3" },
  { value: "ogg", label: "OGG" },
  { value: "opus", label: "Opus" },
];

/** Mirrors backend/transcode.py; the backend rejects anything else. */
export const BIT_DEPTHS: Partial<Record<OutputFormat, number[]>> = {
  wav: [16, 24, 32],
  flac: [16, 24],
};

export const BITRATES: Partial<Record<OutputFormat, number[]>> = {
  mp3: [128, 192, 256, 320],
  ogg: [96, 128, 192, 256, 320],
  opus: [64, 96, 128, 192, 256],
};

const EXTENSIONS: Record<OutputFormat, string> = {
  wav: ".wav",
  flac: ".flac",
  mp3: ".mp3",
  ogg: ".ogg",
  opus: ".opus",
};

export const DEFAULT_OUTPUT_SPEC: OutputSpec = {
  format: "wav",
  bitDepth: 24,
  bitrate: 192,
};

export function extensionOf(spec: OutputSpec): string {
  return EXTENSIONS[spec.format];
}

/** Keep the spec valid when the format changes (e.g. 32-bit WAV → FLAC). */
export function normalizeSpec(spec: OutputSpec): OutputSpec {
  const depths = BIT_DEPTHS[spec.format];
  const rates = BITRATES[spec.format];
  return {
    format: spec.format,
    bitDepth:
      depths && !depths.includes(spec.bitDepth) ? 24 : spec.bitDepth,
    bitrate: rates && !rates.includes(spec.bitrate) ? 192 : spec.bitrate,
  };
}

/** Swap any known audio extension on `name` for the spec's one. */
export function withExtension(name: string, spec: OutputSpec): string {
  return `${stripExtension(name)}${extensionOf(spec)}`;
}

export function stripExtension(name: string): string {
  const lower = name.toLowerCase();
  for (const ext of Object.values(EXTENSIONS)) {
    if (lower.endsWith(ext)) {
      return name.slice(0, -ext.length);
    }
  }
  return name;
}

export function describeSpec(spec: OutputSpec): string {
  if (BIT_DEPTHS[spec.format]) {
    const depth = spec.bitDepth === 32 ? "32-bit float" : `${spec.bitDepth}-bit`;
    return `${spec.format.toUpperCase()} ${depth}`;
  }
  return `${spec.format === "opus" ? "Opus" : spec.format.toUpperCase()} ${spec.bitrate} kbps`;
}

/** The WAV sent to the backend: float only when 32-bit float is wanted. */
export function uploadWav(
  channels: readonly Float32Array[],
  sampleRate: number,
  spec: OutputSpec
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

/** Query parameters understood by save-edited and /api/transcode. */
export function specParams(spec: OutputSpec): Record<string, string> {
  return BIT_DEPTHS[spec.format]
    ? { format: spec.format, bit_depth: String(spec.bitDepth) }
    : { format: spec.format, bitrate: String(spec.bitrate) };
}

/** Encode for download, in the backend like every other output. */
export async function encodeForDownload(
  channels: readonly Float32Array[],
  sampleRate: number,
  spec: OutputSpec,
  source: OutputSource,
  markers?: OutputMarker[]
): Promise<Blob> {
  const form = uploadForm(uploadWav(channels, sampleRate, spec), "export.wav", markers);
  const res = await fetch(
    `/api/transcode?${new URLSearchParams({ ...specParams(spec), ...sourceParams(source) })}`,
    { method: "POST", body: form }
  );
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: res.statusText }));
    throw new Error(err.detail || `Encoding failed: ${res.statusText}`);
  }
  return res.blob();
}

const STORAGE_KEY = "sfx.studio.outputSpec";

/** Last used format, per viewer; any storage failure falls back to WAV 24. */
export function loadOutputSpec(): OutputSpec {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (raw) {
      const p = JSON.parse(raw) as Partial<OutputSpec>;
      if (p.format && p.format in EXTENSIONS) {
        return normalizeSpec({ ...DEFAULT_OUTPUT_SPEC, ...p } as OutputSpec);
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
