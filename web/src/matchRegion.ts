import type { SearchHit } from "./types";

/** Files at most this long are matched as a whole: no region inside them is shown. */
const MIN_REGION_FILE_S = 12.5;

/**
 * The part of a long file that the search matched, in seconds, or null when the hit has no
 * region worth showing: browsing and keyword-only hits (no audio match), short files, and a
 * window that covers nearly the whole file. The Library's row waveform and the Studio both
 * use this rule, so the Studio shows the region exactly when the Library did.
 */
export function matchRegion(
  hit: Pick<SearchHit, "duration_s" | "best_offset_s" | "best_end_s" | "has_match">
): { startS: number; endS: number } | null {
  const dur = Math.max(0.01, hit.duration_s);
  const startS = Math.min(dur, Math.max(0, hit.best_offset_s));
  const endS = Math.min(dur, Math.max(startS, hit.best_end_s));
  const len = endS - startS;
  if (!hit.has_match || dur <= MIN_REGION_FILE_S) {
    return null;
  }
  if (startS > 0.5 || (len > 0 && len < dur * 0.85)) {
    return { startS, endS };
  }
  return null;
}
