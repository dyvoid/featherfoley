/**
 * The Output strip's scale: one taper shared by the fader, its dB labels and the meter, so a
 * label reads right on both. Positions run 0 (bottom) to 1 (top). The master range is
 * OUTPUT_GAIN_SILENT_DB (shown as -inf) up to +6 dB, with 0 dB at 0.8 so the useful range around
 * unity gets most of the travel. Mirrored by `OUTPUT_GAIN_*` in backend/fx/chain.py.
 */

/** The fader's top; the meter's top too (the 6 dB above 0 dBFS is over-range). */
export const OUTPUT_GAIN_MAX_DB = 6;
/** The bottom: at or below it the output is silence and the fader reads -inf. */
export const OUTPUT_GAIN_SILENT_DB = -90;

/** Fader steps from bottom to top; PageUp / PageDown move a tenth of it. */
export const OUTPUT_FADER_STEPS = 240;

/** Taper corners, [position, dB], bottom to top. Linear in dB between them. */
const STOPS: readonly (readonly [number, number])[] = [
  [0, OUTPUT_GAIN_SILENT_DB],
  [0.04, -60],
  [0.2, -30],
  [0.4, -12],
  [0.6, -6],
  [0.8, 0],
  [1, OUTPUT_GAIN_MAX_DB],
];

/** Labels on the scale, in dB; the bottom one is -inf. */
export const SCALE_LABELS: readonly number[] = [6, 0, -6, -12, -30, OUTPUT_GAIN_SILENT_DB];

export function dbToPos(db: number): number {
  if (!(db > OUTPUT_GAIN_SILENT_DB)) return 0;
  if (db >= OUTPUT_GAIN_MAX_DB) return 1;
  for (let i = 1; i < STOPS.length; i++) {
    const [p0, d0] = STOPS[i - 1];
    const [p1, d1] = STOPS[i];
    if (db <= d1) return p0 + ((p1 - p0) * (db - d0)) / (d1 - d0);
  }
  return 1;
}

export function posToDb(pos: number): number {
  const p = Math.max(0, Math.min(1, pos));
  for (let i = 1; i < STOPS.length; i++) {
    const [p0, d0] = STOPS[i - 1];
    const [p1, d1] = STOPS[i];
    if (p <= p1) return d0 + ((d1 - d0) * (p - p0)) / (p1 - p0);
  }
  return OUTPUT_GAIN_MAX_DB;
}

/** A fader step (0..OUTPUT_FADER_STEPS) as dB, to 0.1 dB; the bottom step is the silent floor. */
export function stepToDb(step: number): number {
  const db = posToDb(step / OUTPUT_FADER_STEPS);
  return db <= OUTPUT_GAIN_SILENT_DB ? OUTPUT_GAIN_SILENT_DB : Math.round(db * 10) / 10;
}

export function dbToStep(db: number): number {
  return Math.round(dbToPos(db) * OUTPUT_FADER_STEPS);
}

/** "-4.0", "+2.0", "-∞" (the unit is the caller's). */
export function formatDb(db: number): string {
  if (!(db > OUTPUT_GAIN_SILENT_DB)) return "-∞";
  const v = db.toFixed(1);
  return db > 0 && v !== "0.0" ? `+${v}` : v;
}

/** A scale label: "+6", "0", "-12", "-∞". */
export function formatScaleLabel(db: number): string {
  if (!(db > OUTPUT_GAIN_SILENT_DB)) return "-∞";
  return db > 0 ? `+${db}` : String(db);
}
