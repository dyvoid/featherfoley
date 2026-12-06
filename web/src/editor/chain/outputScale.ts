/**
 * The Output strip's scale: one taper shared by the fader, its dB labels and the meter, so a
 * label reads right on both. Positions run 0 (bottom) to 1 (top). The range comes from the
 * backend (the registry's `output_gain`, backend/fx/chain.py `OUTPUT_GAIN_*`): its floor means
 * silence (shown as -inf) and its top is the fader's; 0 dB sits at 0.8 so the useful range
 * around unity gets most of the travel.
 */

/** The fader's range (dB), as the backend serves it. */
export interface OutputRange {
  /** The fader's top; the meter's top too (above 0 dBFS is over-range). */
  max_db: number;
  /** The bottom: at or below it the output is silence and the fader reads -inf. */
  silent_db: number;
}

/** Fader steps from bottom to top; PageUp / PageDown move a tenth of it. */
export const OUTPUT_FADER_STEPS = 240;

/** Taper corners between the range's ends, [position, dB], bottom to top. Linear in dB between
 * them. */
const INNER_STOPS: readonly (readonly [number, number])[] = [
  [0.04, -60],
  [0.2, -30],
  [0.4, -12],
  [0.6, -6],
  [0.8, 0],
];
/** Labels on the scale between the range's ends, in dB. */
const INNER_LABELS: readonly number[] = [0, -6, -12, -30];

export interface OutputScale {
  range: OutputRange;
  /** Labels on the scale, top to bottom; the bottom one is -inf. */
  labels: readonly number[];
  dbToPos: (db: number) => number;
  posToDb: (pos: number) => number;
  /** A fader step (0..OUTPUT_FADER_STEPS) as dB, to 0.1 dB; the bottom step is the silent floor. */
  stepToDb: (step: number) => number;
  dbToStep: (db: number) => number;
  /** Within the range. */
  clamp: (db: number) => number;
  /** "-4.0", "+2.0", "-∞" (the unit is the caller's). */
  formatDb: (db: number) => string;
  /** A scale label: "+6", "0", "-12", "-∞". */
  formatScaleLabel: (db: number) => string;
}

export function outputScale(range: OutputRange): OutputScale {
  const top = range.max_db;
  const floor = range.silent_db;
  const stops: readonly (readonly [number, number])[] = [[0, floor], ...INNER_STOPS, [1, top]];
  const dbToPos = (db: number): number => {
    if (!(db > floor)) return 0;
    if (db >= top) return 1;
    for (let i = 1; i < stops.length; i++) {
      const [p0, d0] = stops[i - 1];
      const [p1, d1] = stops[i];
      if (db <= d1) return p0 + ((p1 - p0) * (db - d0)) / (d1 - d0);
    }
    return 1;
  };
  const posToDb = (pos: number): number => {
    const p = Math.max(0, Math.min(1, pos));
    for (let i = 1; i < stops.length; i++) {
      const [p0, d0] = stops[i - 1];
      const [p1, d1] = stops[i];
      if (p <= p1) return d0 + ((d1 - d0) * (p - p0)) / (p1 - p0);
    }
    return top;
  };
  return {
    range,
    labels: [top, ...INNER_LABELS, floor],
    dbToPos,
    posToDb,
    stepToDb: (step) => {
      const db = posToDb(step / OUTPUT_FADER_STEPS);
      return db <= floor ? floor : Math.round(db * 10) / 10;
    },
    dbToStep: (db) => Math.round(dbToPos(db) * OUTPUT_FADER_STEPS),
    clamp: (db) => Math.max(floor, Math.min(top, db)),
    formatDb: (db) => {
      if (!(db > floor)) return "-∞";
      const v = db.toFixed(1);
      return db > 0 && v !== "0.0" ? `+${v}` : v;
    },
    formatScaleLabel: (db) => {
      if (!(db > floor)) return "-∞";
      return db > 0 ? `+${db}` : String(db);
    },
  };
}
