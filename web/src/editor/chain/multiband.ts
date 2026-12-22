/**
 * The Multiband compressor card's settings and geometry. The gains themselves come from the
 * backend's trace (backend/fx/multiband.py, ADR 0042); here is only what the handles need: how
 * far a band may move at its amount, and where the splits may go.
 */

/** The module's static data, served with the registry (backend/fx/modules.py). */
export interface MultibandTables {
  max_up_db: number;
  max_down_db: number;
  /** The mid band's least width: upper split over lower split. */
  min_split_ratio: number;
}

export const BANDS = [
  { key: "low_pct", name: "Low" },
  { key: "mid_pct", name: "Mid" },
  { key: "high_pct", name: "High" },
] as const;

export type SplitKey = "low_hz" | "high_hz";

/** The splits the module works with (multiband.split): the upper one keeps its least distance
 * from the lower, and neither passes the sound's own highs. */
export function effectiveSplits(
  lowHz: number,
  highHz: number,
  nyquist: number,
  t: MultibandTables
): [number, number] {
  const top = 0.98 * nyquist;
  return [Math.min(lowHz, top), Math.min(Math.max(highHz, lowHz * t.min_split_ratio), top)];
}

/** Where a split may go: its own range, narrowed by the other split. */
export function splitRange(
  key: SplitKey,
  range: readonly [number, number],
  [lowHz, highHz]: readonly [number, number],
  t: MultibandTables
): [number, number] {
  const [min, max] = range;
  return key === "low_hz"
    ? [min, Math.max(min, Math.min(max, highHz / t.min_split_ratio))]
    : [Math.min(max, Math.max(min, lowHz * t.min_split_ratio)), max];
}

/** How far (dB) a band may be turned up and down at `pct` of its amount. */
export function limitsDb(pct: number, t: MultibandTables): { up: number; down: number } {
  return { up: (t.max_up_db * pct) / 100, down: (-t.max_down_db * pct) / 100 };
}

/** The range each band's gain covers over the sound, zero included. */
export function bandRanges(bandsDb: readonly Float32Array[] | undefined): { min: number; max: number }[] | null {
  if (!bandsDb?.length || bandsDb[0].length === 0) {
    return null;
  }
  return bandsDb.map((g) => ({
    min: g.reduce((a, b) => Math.min(a, b), 0),
    max: g.reduce((a, b) => Math.max(a, b), 0),
  }));
}
