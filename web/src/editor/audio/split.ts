/**
 * Split a long recording (e.g. a dialogue session) into pieces at its pauses.
 *
 * Two stages, so moving a slider is cheap on a long file:
 * 1. `levelEnvelope` (once per audio): RMS level in dBFS per 10 ms hop over a
 *    20 ms window, the loudest channel per hop.
 * 2. `findPauses` + `planSegments` (per setting change): runs of hops below the
 *    threshold that last at least `minPauseMs` become pauses; the sound between
 *    pauses becomes segments, short segments are merged into a neighbour, and
 *    each segment keeps `paddingMs` of the pause on either side.
 *
 * Dialogue has short internal pauses (breaths, commas). `minPauseMs` is the main
 * guard against cutting inside a line; a cut can also be joined by hand.
 *
 * 3. `applyManualCuts`: cuts placed (or moved) by hand split the pieces exactly where they
 *    are, after the pause-based plan, so the minimum piece length never merges them away.
 */

export interface LevelEnvelope {
  /** dBFS per hop. */
  db: Float32Array;
  hopSamples: number;
  length: number;
  sampleRate: number;
}

export interface SplitSpec {
  /** Below this level (dBFS) a hop counts as silence. */
  thresholdDb: number;
  /** A silence must last this long to become a cut. */
  minPauseMs: number;
  /** Pause kept at each edge of a piece, at most half the pause. */
  paddingMs: number;
  /** Pieces shorter than this (without padding) merge into a neighbour. */
  minSegmentMs: number;
}

export const DEFAULT_SPLIT_SPEC: SplitSpec = {
  thresholdDb: -45,
  minPauseMs: 600,
  paddingMs: 150,
  minSegmentMs: 400,
};

export const SPLIT_LIMITS = {
  thresholdDb: { min: -80, max: -20 },
  minPauseMs: { min: 100, max: 3000 },
  paddingMs: { min: 0, max: 1000 },
  minSegmentMs: { min: 0, max: 5000 },
} as const;

/** A silence in samples, [start, end). */
export interface Pause {
  start: number;
  end: number;
}

/** A cut between two pieces: the pause it sits in, keyed by its midpoint. */
export interface SplitCut {
  /** Midpoint of the pause; stable id for joining this cut by hand. */
  at: number;
  pause: Pause;
  /**
   * "cut" splits here; "joined" was joined by hand (click to cut again);
   * "merged" is joined because a side is shorter than the minimum piece;
   * "manual" was placed by hand (click removes it, drag moves it).
   */
  state: "cut" | "joined" | "merged" | "manual";
  /** A manual cut's id (stable while it is dragged). */
  id?: number;
}

/** A cut placed by hand, at a sample. */
export interface ManualCut {
  id: number;
  at: number;
}

export interface SplitSegment {
  /** Output range in samples (padding included), [start, end). */
  start: number;
  end: number;
}

export interface SplitPlan {
  segments: SplitSegment[];
  /** Every cut between the sound regions, joined ones included, in order. */
  cuts: SplitCut[];
}

const HOP_MS = 10;
const WINDOW_MS = 20;
const FLOOR_DB = -120;

export function levelEnvelope(
  channels: readonly Float32Array[],
  sampleRate: number
): LevelEnvelope {
  const length = channels[0]?.length ?? 0;
  const hop = Math.max(1, Math.round((sampleRate * HOP_MS) / 1000));
  const win = Math.max(hop, Math.round((sampleRate * WINDOW_MS) / 1000));
  const hops = Math.ceil(length / hop);
  const db = new Float32Array(hops);
  for (let h = 0; h < hops; h++) {
    // Window centred on the hop, so a pause edge is not shifted by half a window.
    const from = Math.max(0, h * hop + Math.floor((hop - win) / 2));
    const to = Math.min(length, from + win);
    let loudest = 0;
    for (const ch of channels) {
      let sum = 0;
      for (let i = from; i < to; i++) {
        sum += ch[i] * ch[i];
      }
      const ms = to > from ? sum / (to - from) : 0;
      if (ms > loudest) {
        loudest = ms;
      }
    }
    db[h] = loudest > 0 ? Math.max(FLOOR_DB, 10 * Math.log10(loudest)) : FLOOR_DB;
  }
  return { db, hopSamples: hop, length, sampleRate };
}

/** Silences of at least `minPauseMs` below `thresholdDb`, including at the head and tail. */
export function findPauses(env: LevelEnvelope, thresholdDb: number, minPauseMs: number): Pause[] {
  const minHops = Math.max(1, Math.round(minPauseMs / HOP_MS));
  const out: Pause[] = [];
  const n = env.db.length;
  let runStart = -1;
  for (let h = 0; h <= n; h++) {
    const silent = h < n && env.db[h] < thresholdDb;
    if (silent && runStart < 0) {
      runStart = h;
    } else if (!silent && runStart >= 0) {
      const atEdge = runStart === 0 || h === n;
      // Head and tail silence is trimmed at any length; only cuts need minPause.
      if (h - runStart >= minHops || atEdge) {
        out.push({
          start: runStart * env.hopSamples,
          end: Math.min(env.length, h * env.hopSamples),
        });
      }
      runStart = -1;
    }
  }
  return out;
}

/**
 * Pieces between pauses. `joinedAt` holds the `at` of cuts joined by hand; a
 * cut matches when its pause contains that sample, so a join survives small
 * setting changes that move the pause edges.
 */
export function planSegments(
  pauses: readonly Pause[],
  length: number,
  sampleRate: number,
  spec: SplitSpec,
  joinedAt: ReadonlySet<number> = new Set()
): SplitPlan {
  if (length <= 0) {
    return { segments: [], cuts: [] };
  }
  // Sound regions: the complement of the pauses.
  const regions: { start: number; end: number }[] = [];
  let pos = 0;
  for (const p of pauses) {
    if (p.start > pos) {
      regions.push({ start: pos, end: p.start });
    }
    pos = Math.max(pos, p.end);
  }
  if (pos < length) {
    regions.push({ start: pos, end: length });
  }
  if (regions.length === 0) {
    return { segments: [], cuts: [] };
  }

  const isJoined = (gap: Pause): boolean => {
    for (const a of joinedAt) {
      if (a >= gap.start && a < gap.end) {
        return true;
      }
    }
    return false;
  };

  // Gaps between consecutive regions are the cut candidates.
  const cuts: SplitCut[] = [];
  for (let i = 0; i + 1 < regions.length; i++) {
    const pause = { start: regions[i].end, end: regions[i + 1].start };
    cuts.push({
      at: Math.floor((pause.start + pause.end) / 2),
      pause,
      state: isJoined(pause) ? "joined" : "cut",
    });
  }

  // Groups of regions that stay together: joined cuts first.
  type Group = { start: number; end: number; firstRegion: number; lastRegion: number };
  let groups: Group[] = [];
  for (let i = 0; i < regions.length; i++) {
    const last = groups[groups.length - 1];
    if (last && cuts[i - 1]?.state === "joined") {
      last.end = regions[i].end;
      last.lastRegion = i;
    } else {
      groups.push({ start: regions[i].start, end: regions[i].end, firstRegion: i, lastRegion: i });
    }
  }

  // Too-short groups merge into the neighbour across the shorter pause.
  const minLen = Math.round((spec.minSegmentMs / 1000) * sampleRate);
  if (minLen > 0) {
    let changed = true;
    while (changed && groups.length > 1) {
      changed = false;
      for (let g = 0; g < groups.length; g++) {
        if (groups[g].end - groups[g].start >= minLen) {
          continue;
        }
        const gapBefore = g > 0 ? groups[g].start - groups[g - 1].end : Infinity;
        const gapAfter = g + 1 < groups.length ? groups[g + 1].start - groups[g].end : Infinity;
        const into = gapBefore <= gapAfter ? g - 1 : g + 1;
        const a = Math.min(g, into);
        const merged: Group = {
          start: groups[a].start,
          end: groups[a + 1].end,
          firstRegion: groups[a].firstRegion,
          lastRegion: groups[a + 1].lastRegion,
        };
        groups = [...groups.slice(0, a), merged, ...groups.slice(a + 2)];
        changed = true;
        break;
      }
    }
  }

  // Padding: up to paddingMs of the pause, never past the pause midpoint (no overlap).
  const pad = Math.round((spec.paddingMs / 1000) * sampleRate);
  const segments = groups.map((g, i) => {
    const prevEnd = i > 0 ? groups[i - 1].end : null;
    const nextStart = i + 1 < groups.length ? groups[i + 1].start : null;
    const lo = prevEnd === null ? 0 : Math.ceil((prevEnd + g.start) / 2);
    const hi = nextStart === null ? length : Math.floor((g.end + nextStart) / 2);
    return {
      start: Math.max(lo, g.start - pad),
      end: Math.min(hi, g.end + pad),
    };
  });

  // A cut inside a merged group no longer splits.
  const kept = new Set(groups.slice(1).map((g) => g.firstRegion - 1));
  const shownCuts = cuts.map((c, i): SplitCut =>
    kept.has(i) || c.state === "joined" ? c : { ...c, state: "merged" }
  );
  return { segments, cuts: shownCuts };
}

/**
 * Split the plan's pieces at the manual cuts: a piece is cut exactly there (no padding; the
 * cut is the boundary). A manual cut outside every piece (in a left-out pause) splits nothing
 * but is still listed, so it can be moved or removed.
 */
export function applyManualCuts(plan: SplitPlan, manual: readonly ManualCut[]): SplitPlan {
  if (manual.length === 0) {
    return plan;
  }
  const sorted = [...manual].sort((a, b) => a.at - b.at);
  const segments: SplitSegment[] = [];
  for (const seg of plan.segments) {
    let start = seg.start;
    for (const m of sorted) {
      if (m.at > start && m.at < seg.end) {
        segments.push({ start, end: m.at });
        start = m.at;
      }
    }
    segments.push({ start, end: seg.end });
  }
  const cuts: SplitCut[] = [
    ...plan.cuts,
    ...sorted.map(
      (m): SplitCut => ({ at: m.at, pause: { start: m.at, end: m.at }, state: "manual", id: m.id })
    ),
  ].sort((a, b) => a.at - b.at);
  return { segments, cuts };
}

/** Output name stems: "name_01", "name_02", ... (three digits past 99 pieces). */
export function segmentStems(stem: string, count: number): string[] {
  const width = count > 99 ? String(count).length : 2;
  return Array.from({ length: count }, (_, i) => `${stem}_${String(i + 1).padStart(width, "0")}`);
}

/** The pieces as one sound: each piece runs from its start to the next piece's start (the pause
 * after it included), so a left-out piece is cut out with its pause and the rest keep their
 * rhythm. Audio before the first piece stays. Returns the joined audio and where each kept
 * piece starts in it. */
export function joinPieces(
  channels: readonly Float32Array[],
  segments: readonly SplitSegment[],
  included: readonly boolean[]
): { channels: Float32Array[]; starts: number[]; cut: boolean } {
  const len = channels[0]?.length ?? 0;
  const spans: [number, number][] = [];
  const lead = segments.length > 0 ? segments[0].start : len;
  if (lead > 0) {
    spans.push([0, lead]);
  }
  const starts: number[] = [];
  let outLen = lead;
  segments.forEach((seg, i) => {
    if (!included[i]) {
      return;
    }
    const end = i + 1 < segments.length ? segments[i + 1].start : len;
    starts.push(outLen);
    spans.push([seg.start, end]);
    outLen += end - seg.start;
  });
  const cut = outLen !== len;
  if (!cut) {
    return { channels: [...channels], starts, cut };
  }
  const out = channels.map((ch) => {
    const joined = new Float32Array(outLen);
    let o = 0;
    for (const [a, b] of spans) {
      joined.set(ch.subarray(a, b), o);
      o += b - a;
    }
    return joined;
  });
  return { channels: out, starts, cut };
}
