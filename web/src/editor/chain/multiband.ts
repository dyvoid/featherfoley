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
  { name: "Low", up: "low_up_pct", down: "low_down_pct" },
  { name: "Mid", up: "mid_up_pct", down: "mid_down_pct" },
  { name: "High", up: "high_up_pct", down: "high_down_pct" },
] as const;

/** A band's two amounts, and the edge of its window that sets each. */
export const EDGES = ["up", "down"] as const;
export type Edge = (typeof EDGES)[number];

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

/** How far (dB, signed) a band may be turned in one direction at `pct` of that amount. */
export function limitDb(edge: Edge, pct: number, t: MultibandTables): number {
  return ((edge === "up" ? t.max_up_db : -t.max_down_db) * pct) / 100;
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
