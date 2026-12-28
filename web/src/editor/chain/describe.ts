/** Display text for chain modules: control values, and one line per module for output dialogs. */

import type { ChainDoc, ChainModule } from "./model";
import type { ModuleDef, ParamSchema } from "./registry";

/** A parameter's value as text, with its unit; signed for ranges around zero. */
export function formatParam(s: ParamSchema, v: number): string {
  let unit = s.unit ?? "";
  let text: string;
  if (unit === "Hz") {
    text = v >= 1000 ? (v / 1000).toFixed(v >= 10000 ? 1 : 2) : v.toFixed(0);
    unit = v >= 1000 ? "kHz" : unit;
  } else {
    const step = s.step ?? (s.scale === "log" ? 0.01 : (Number(s.maximum) - Number(s.minimum)) / 100);
    const decimals = step >= 1 ? 0 : step >= 0.1 ? 1 : 2;
    text = v.toFixed(decimals);
    if ((s.minimum ?? 0) < 0 && v > 0) {
      text = `+${text}`;
    }
  }
  // A ratio's unit (":1") follows the number directly.
  return unit ? `${text}${unit.startsWith(":") ? "" : " "}${unit}` : text;
}

const num = (m: ChainModule, k: string): number => Number(m.params[k] ?? 0);
const signed = (v: number, d = 1) => `${v > 0 ? "+" : ""}${v.toFixed(d)}`;

/** One line saying what an enabled module does, for the output dialog's Included list. */
export function summarizeModule(m: ChainModule, def: ModuleDef | undefined): string {
  let line = summarizeSettings(m, def);
  if (def?.mix) {
    const mix = Number(m.params.mix_pct ?? 100);
    const gain = Number(m.params.output_gain_db ?? 0);
    if (mix < 100) line += `, mix ${mix.toFixed(0)}%`;
    if (Math.abs(gain) > 0.01) line += `, gain ${signed(gain)} dB`;
  }
  return line;
}

function summarizeSettings(m: ChainModule, def: ModuleDef | undefined): string {
  const label = def?.label ?? m.type;
  switch (m.type) {
    case "gain":
      return `Gain ${signed(num(m, "gain_db"))} dB`;
    case "normalize":
      return m.params.mode === "loudness"
        ? `Loudness normalized to ${Number(
            m.params.target_lufs ?? def?.params.properties.target_lufs?.default ?? 0
          ).toFixed(1)} LUFS`
        : `Peak normalized to ${num(m, "peak_dbfs").toFixed(1)} dB`;
    case "clipper": {
      const knee = num(m, "knee");
      return `Clipper: peaks ${num(m, "reduction_db").toFixed(1)} dB down (${
        knee < 0.05 ? "hard" : `knee ${Math.round(knee * 100)}%`
      }, ${m.params.oversample === false ? "NOT oversampled: draft, may alias" : "4x oversampled"})`;
    }
    case "fades": {
      const curve = String(m.params.curve ?? "cosine");
      const name = def?.params.properties.curve?.labels?.[curve] ?? curve;
      return `Fades ${num(m, "fade_in_ms")} / ${num(m, "fade_out_ms")} ms (${name})`;
    }
    case "reverse":
      return "Reversed";
    case "utility": {
      const parts: string[] = [];
      if (m.params.dc_remove) parts.push("DC offset removed");
      if (m.params.invert_left) parts.push("left inverted");
      if (m.params.invert_right) parts.push("right inverted");
      if (m.params.swap) parts.push("left and right swapped");
      const w = num(m, "width_pct");
      if (Math.abs(w - 100) > 0.01) parts.push(w === 0 ? "mono" : `width ${w.toFixed(0)}%`);
      return parts.length ? `Utility: ${parts.join(", ")}` : "Utility (no change)";
    }
    case "eq":
      return "EQ";
    case "compressor": {
      const makeup =
        m.params.auto_makeup === false ? `makeup ${signed(num(m, "makeup_db"))} dB` : "auto makeup";
      return `Compressor: threshold ${num(m, "threshold_db").toFixed(1)} dB, ${num(m, "ratio").toFixed(1)}:1, ${makeup}`;
    }
    case "gate":
      return `Gate: threshold ${num(m, "threshold_db").toFixed(1)} dB, ${num(m, "ratio").toFixed(1)}:1, range ${num(m, "range_db").toFixed(1)} dB`;
    case "limiter":
      return `Limiter: ceiling ${num(m, "ceiling_db").toFixed(1)} dB, drive ${signed(num(m, "drive_db"))} dB`;
    case "de_esser": {
      return `De-esser: above ${Math.round(num(m, "frequency_hz"))} Hz, intensity ${num(m, "intensity_pct").toFixed(0)}%, at most ${num(m, "max_reduction_db").toFixed(1)} dB`;
    }
    default:
      return label;
  }
}

/** What the chain changes, in order, for the output dialog. */
export function summarizeChain(
  doc: ChainDoc,
  defs: readonly ModuleDef[],
  trimLine: string | null
): string[] {
  const lines: string[] = [];
  if (trimLine) {
    lines.push(trimLine);
  }
  if (doc.bypassed && doc.modules.some((m) => m.enabled)) {
    lines.push("All modules bypassed");
  } else {
    for (const m of doc.modules) {
      if (m.enabled) {
        lines.push(summarizeModule(m, defs.find((d) => d.type === m.type)));
      }
    }
  }
  if (Math.abs(doc.outputGainDb) > 0.01) {
    lines.push(`Output ${signed(doc.outputGainDb)} dB`);
  }
  if (doc.mono !== "off") {
    lines.push(`Mono output (${doc.mono === "mix" ? "channels mixed" : `${doc.mono} channel`})`);
  }
  return lines;
}
