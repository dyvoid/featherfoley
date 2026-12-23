"""Split a long recording (e.g. a dialogue session) into pieces at its pauses (ADR 0009, 0029).

The one implementation: the Studio's Split page (`POST /api/fx/split`), the `split_plan` and
`split_write` commands (CLI and MCP) all call it.

Stages, so moving a setting is cheap on a long file:
1. `level_envelope` (once per sound): RMS level in dBFS per 10 ms hop over a 20 ms window, the
   loudest channel per hop. The Studio caches it per rendered sound.
2. `find_pauses` + `plan_segments` (per setting change): runs of hops below the threshold that
   last at least the minimum pause become pauses; the sound between pauses becomes pieces, short
   pieces merge into a neighbour, and each piece keeps some of the pause on either side.
3. `apply_manual_cuts`: cuts placed by hand split the pieces exactly where they are (snapped to a
   zero crossing), after the pause-based plan, so the minimum piece length never merges them away.
   One that is joined keeps its place as an edge between two rows of one piece.
4. `join_layout`: the pieces as one sound, a left-out piece cut out together with the pause after
   it.

Dialogue has short internal pauses (breaths, commas). The minimum pause is the main guard against
cutting inside a line; a cut can also be joined by hand.

A piece is one output file. It holds one row per range joined into it (`SplitPlan.rows`), so a
join never hides what it joined and can be taken back row by row. Joins only group rows: the
audio of a piece runs from its first row to its last, the pauses between them included.
"""

from __future__ import annotations

import bisect
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from functools import cached_property
from typing import Any, Literal

import numpy as np
import numpy.typing as npt

from ..filenames import MAX_STEM, safe_stem, strip_known_extension
from .dsp import Audio, fades, js_round, ms_to_samples, snap_to_zero_crossing
from .split_spec import SplitSpec

HOP_MS = 10
WINDOW_MS = 20
FLOOR_DB = -120.0
#: How far (ms) a cut by hand may move to land on a zero crossing.
CUT_SNAP_MS = 5.0
#: Hops summed per block in `level_envelope`: bounds memory and float error on long sounds.
_BLOCK_HOPS = 8192

CutState = Literal["cut", "joined", "merged", "manual", "moved"]


@dataclass(frozen=True)
class LevelEnvelope:
    #: dBFS per hop.
    db: npt.NDArray[np.float32]
    hop: int
    #: Frames of the sound it was measured on.
    length: int
    sample_rate: int


@dataclass(frozen=True)
class Pause:
    """A silence in frames, [start, end)."""

    start: int
    end: int


@dataclass(frozen=True)
class Cut:
    """A cut between two pieces: the pause it sits in, keyed by its midpoint."""

    #: Midpoint of the pause (a cut by hand: where it is); the id for joining it by hand.
    at: int
    pause: Pause
    #: cut: splits here; joined: joined by hand; merged: joined because a side is shorter than
    #: the minimum piece; manual: placed by hand, splits here; moved: a cut by hand took over
    #: from this pause, which no longer splits (and is no join: it makes no row).
    state: CutState
    #: A cut by hand's id, as the caller gave it; set on a joined one too.
    id: int | None = None


@dataclass(frozen=True)
class Segment:
    """A piece in frames, padding included, [start, end)."""

    start: int
    end: int


@dataclass(frozen=True)
class Row:
    """One range of a piece in frames, [start, end). A piece has one row, plus one per join."""

    start: int
    end: int
    #: Index of the piece it belongs to.
    piece: int
    #: The cuts between this row and the next one (none after the last row). Joining the two rows
    #: joins all of them; they are joined when the next row belongs to the same piece.
    link: tuple[Cut, ...] = ()


@dataclass(frozen=True)
class SplitPlan:
    rows: tuple[Row, ...]
    #: Every cut between the sound regions, joined ones included, in order.
    cuts: tuple[Cut, ...]

    @cached_property
    def segments(self) -> tuple[Segment, ...]:
        """The pieces: each from its first row's start to its last row's end."""
        return tuple(Segment(rows[0].start, rows[-1].end) for rows in self.pieces)

    @cached_property
    def pieces(self) -> list[list[Row]]:
        """The rows of each piece."""
        out: list[list[Row]] = []
        for row in self.rows:
            if row.piece == len(out):
                out.append([])
            out[-1].append(row)
        return out


@dataclass(frozen=True)
class ManualCut:
    id: int
    at: int
    #: Joined: it splits nothing, but stays as the edge between two rows of a piece.
    joined: bool = False


@dataclass(frozen=True)
class PieceName:
    """A name given to a piece by hand, kept on the piece that holds frame `at`, so it stays
    with the piece while the settings move its edges."""

    at: int
    name: str


@dataclass(frozen=True)
class JoinLayout:
    """The included pieces as one sound."""

    #: Spans of the sound copied in order, [start, end) each.
    spans: tuple[tuple[int, int], ...]
    #: Where each included piece starts in the joined sound.
    starts: tuple[int, ...]
    #: True when something was cut out (the joined sound is shorter than the sound).
    cut: bool
    length: int = field(default=0)


def level_envelope(audio: Audio, sample_rate: int) -> LevelEnvelope:
    """RMS level per hop (dBFS) of the loudest channel, the window centred on the hop."""
    length = int(audio.shape[1]) if audio.ndim == 2 else 0
    hop = max(1, js_round(sample_rate * HOP_MS / 1000))
    win = max(hop, js_round(sample_rate * WINDOW_MS / 1000))
    hops = -(-length // hop)
    # Centred on the hop, so a pause edge is not shifted by half a window.
    offset = (hop - win) // 2
    db = np.full(hops, FLOOR_DB, dtype=np.float32)
    for h0 in range(0, hops, _BLOCK_HOPS):
        h = np.arange(h0, min(hops, h0 + _BLOCK_HOPS), dtype=np.int64)
        lo = np.maximum(0, h * hop + offset)
        hi = np.minimum(length, lo + win)
        base, top = int(lo[0]), int(hi.max())
        n = np.maximum(hi - lo, 1)
        loudest = np.zeros(len(h))
        for ch in audio:
            x = ch[base:top].astype(np.float64)
            cs = np.concatenate(([0.0], np.cumsum(x * x)))
            ms = np.maximum(cs[hi - base] - cs[lo - base], 0.0) / n
            np.maximum(loudest, np.where(hi > lo, ms, 0.0), out=loudest)
        with np.errstate(divide="ignore"):
            level = np.maximum(FLOOR_DB, 10.0 * np.log10(loudest))
        db[h0 : h0 + len(h)] = np.where(loudest > 0, level, FLOOR_DB)
    return LevelEnvelope(db=db, hop=hop, length=length, sample_rate=sample_rate)


def find_pauses(env: LevelEnvelope, threshold_db: float, min_pause_ms: float) -> list[Pause]:
    """Silences of at least `min_pause_ms` below `threshold_db`. Silence at the head and tail
    counts at any length (it is trimmed); only a cut needs the minimum."""
    n = len(env.db)
    min_hops = max(1, js_round(min_pause_ms / HOP_MS))
    silent = np.concatenate(([False], env.db < threshold_db, [False]))
    edges = np.flatnonzero(np.diff(silent.astype(np.int8)))
    out: list[Pause] = []
    for start, end in zip(edges[0::2].tolist(), edges[1::2].tolist(), strict=True):
        if end - start >= min_hops or start == 0 or end == n:
            out.append(Pause(start * env.hop, min(env.length, end * env.hop)))
    return out


def plan_segments(
    pauses: Sequence[Pause],
    length: int,
    sample_rate: int,
    spec: SplitSpec,
    joined_at: Iterable[int] = (),
    moved_at: Iterable[int] = (),
) -> SplitPlan:
    """Pieces between pauses. `joined_at` holds the `at` of cuts joined by hand; a cut matches
    when its pause contains that frame, so a join survives small setting changes that move the
    pause edges. `moved_at` does the same for cuts a cut by hand took over from: the pieces stay
    together there as at a join, but as one row."""
    if length <= 0:
        return SplitPlan((), ())
    # Sound regions: the complement of the pauses.
    regions: list[tuple[int, int]] = []
    pos = 0
    for p in pauses:
        if p.start > pos:
            regions.append((pos, p.start))
        pos = max(pos, p.end)
    if pos < length:
        regions.append((pos, length))
    if not regions:
        return SplitPlan((), ())

    joins, moves = sorted(joined_at), sorted(moved_at)

    def holds(gap: Pause, frames: list[int]) -> bool:
        i = bisect.bisect_left(frames, gap.start)
        return i < len(frames) and frames[i] < gap.end

    def state_of(gap: Pause) -> CutState:
        return "moved" if holds(gap, moves) else "joined" if holds(gap, joins) else "cut"

    # Gaps between consecutive regions are the cut candidates.
    cuts: list[Cut] = []
    for (_, a_end), (b_start, _) in zip(regions, regions[1:], strict=False):
        gap = Pause(a_end, b_start)
        cuts.append(Cut((a_end + b_start) // 2, gap, state_of(gap)))

    # Groups of regions that stay together, joined cuts first: [start, end, first, last region].
    groups: list[list[int]] = []
    for i, (start, end) in enumerate(regions):
        if groups and cuts[i - 1].state != "cut":
            groups[-1][1] = end
            groups[-1][3] = i
        else:
            groups.append([start, end, i, i])

    # Too-short groups merge into the neighbour across the shorter pause, first one first.
    min_len = ms_to_samples(spec.min_piece_ms, sample_rate)
    if min_len > 0:
        g = 0
        while g < len(groups) and len(groups) > 1:
            if groups[g][1] - groups[g][0] >= min_len:
                g += 1
                continue
            before = groups[g][0] - groups[g - 1][1] if g > 0 else float("inf")
            after = groups[g + 1][0] - groups[g][1] if g + 1 < len(groups) else float("inf")
            a = min(g, g - 1 if before <= after else g + 1)
            groups[a : a + 2] = [[groups[a][0], groups[a + 1][1], groups[a][2], groups[a + 1][3]]]
            # Every group before `a` is long enough; the merged one is checked again.
            g = a

    # A cut inside a merged group no longer splits.
    kept = {grp[2] - 1 for grp in groups[1:]}
    shown = tuple(
        c if i in kept or c.state != "cut" else Cut(c.at, c.pause, "merged")
        for i, c in enumerate(cuts)
    )

    # Rows: a group's regions, apart where they were joined by hand.
    # Padding: up to padding_ms of the pause, never past the pause midpoint (no overlap).
    pad = ms_to_samples(spec.padding_ms, sample_rate)
    rows: list[Row] = []
    piece = 0
    lo = 0
    first = 0
    for i, (_, end) in enumerate(regions):
        last = i + 1 == len(regions)
        if not last and shown[i].state not in ("cut", "joined"):
            continue
        hi = length if last else (end + regions[i + 1][0]) // 2
        link = () if last else (shown[i],)
        rows.append(Row(max(lo, regions[first][0] - pad), min(hi, end + pad), piece, link))
        if not last:
            lo = -(-(end + regions[i + 1][0]) // 2)
            first = i + 1
            piece += shown[i].state == "cut"
    return SplitPlan(tuple(rows), shown)


def snap_manual_cuts(audio: Audio, sample_rate: int, cuts: Iterable[ManualCut]) -> list[ManualCut]:
    """Cuts by hand moved onto the nearest zero crossing (within `CUT_SNAP_MS`) of the first
    channel, so they don't click. Cuts outside the sound are dropped, and of two that land on
    the same frame the first given stays."""
    length = int(audio.shape[1])
    reach = js_round(sample_rate * CUT_SNAP_MS / 1000)
    out: list[ManualCut] = []
    seen: set[int] = set()
    for c in cuts:
        if not 0 < c.at < length:
            continue
        at = snap_to_zero_crossing(audio[0], c.at, reach, "any")
        if at not in seen:
            seen.add(at)
            out.append(ManualCut(c.id, at, c.joined))
    return out


def join_manual_cuts(
    cuts: Sequence[ManualCut],
    joined_at: Iterable[int],
    sample_rate: int,
    pauses: Iterable[Pause] = (),
) -> list[ManualCut]:
    """`cuts` with the nearest one to each frame of `joined_at` joined, when it is within
    `CUT_SNAP_MS`: a caller that joins by time may give the time it asked for, or the (rounded)
    one the cut landed on. A frame in one of `pauses` joins at that pause's cut instead, so a cut
    by hand can take over there."""
    held = list(pauses)
    reach = js_round(sample_rate * CUT_SNAP_MS / 1000)
    out = list(cuts)
    for at in joined_at:
        if any(p.start <= at < p.end for p in held):
            continue
        i = min(range(len(out)), key=lambda i: abs(out[i].at - at), default=None)
        if i is not None and abs(out[i].at - at) <= reach:
            out[i] = replace(out[i], joined=True)
    return out


def apply_manual_cuts(plan: SplitPlan, manual: Sequence[ManualCut]) -> SplitPlan:
    """Split the plan's rows at the cuts by hand: exactly there, with no padding, into two pieces
    or, at a joined one, into two rows of the same piece. A cut by hand outside every piece (in a
    left-out pause) splits nothing but is still listed, so it can be moved or removed. A pause
    inside a piece is part of it, so a cut by hand there takes over from the join."""
    if not manual:
        return plan
    hand = [
        Cut(m.at, Pause(m.at, m.at), "joined" if m.joined else "manual", m.id)
        for m in sorted(manual, key=lambda m: m.at)
    ]
    rows: list[Row] = []
    piece = 0

    def add(start: int, end: int, link: tuple[Cut, ...], joined: bool) -> None:
        nonlocal piece
        rows.append(Row(start, end, piece, link))
        piece += not joined

    start = plan.rows[0].start if plan.rows else 0
    for i, row in enumerate(plan.rows):
        for c in hand:
            if start < c.at < row.end:
                add(start, c.at, (c,), c.state == "joined")
                start = c.at
        if i + 1 == len(plan.rows):
            add(start, row.end, (), False)
            break
        after = plan.rows[i + 1]
        joined = after.piece == row.piece
        between = [c for c in hand if row.end <= c.at <= after.start]
        splitting = [c for c in between if c.state == "manual"] if joined else []
        if not splitting:
            add(start, row.end, (*row.link, *between), joined)
            start = after.start
        for c in splitting:
            add(start, c.at, (c,), False)
            start = c.at
    cuts = sorted([*plan.cuts, *hand], key=lambda c: c.at)
    return SplitPlan(tuple(rows), tuple(cuts))


def split_plan(
    env: LevelEnvelope,
    spec: SplitSpec,
    joined_at: Iterable[int] = (),
    manual: Sequence[ManualCut] = (),
    moved_at: Iterable[int] = (),
) -> SplitPlan:
    """The whole plan for a sound's envelope: pauses, pieces, joins and (snapped) cuts by hand."""
    pauses = find_pauses(env, spec.threshold_db, spec.min_pause_ms)
    plan = plan_segments(pauses, env.length, env.sample_rate, spec, joined_at, moved_at)
    return apply_manual_cuts(plan, manual)


def included(segments: Sequence[Segment], left_out_at: Iterable[int]) -> list[bool]:
    """Per piece: False when one of `left_out_at` lies inside it (it is left out)."""
    marks = sorted(left_out_at)
    out: list[bool] = []
    for s in segments:
        i = bisect.bisect_left(marks, s.start)
        out.append(not (i < len(marks) and marks[i] < s.end))
    return out


def segment_stems(stem: str, count: int) -> list[str]:
    """Default output names: "name_01", "name_02", ... (three digits past 99 pieces)."""
    width = len(str(count)) if count > 99 else 2
    return [f"{stem}_{i + 1:0{width}d}" for i in range(count)]


def piece_names(
    segments: Sequence[Segment], stem: str, named: Iterable[PieceName] = ()
) -> list[str]:
    """Every piece's output name: the one given by hand to the piece holding its frame (the
    earlier one when two land in one piece), else the default from `segment_stems` (numbered by
    position, so a piece keeps its number when another is named). Names by hand are made safe as
    filenames (an audio extension is dropped; one with nothing usable left is ignored). Names are
    unique ignoring case: by hand first, then the defaults; the later of two equal ones gets
    "_2", "_3"."""
    names = segment_stems(stem, len(segments))
    given: dict[int, str] = {}
    starts = [s.start for s in segments]
    for n in sorted(named, key=lambda n: n.at):
        i = bisect.bisect_right(starts, n.at) - 1
        clean = safe_stem(strip_known_extension(n.name))
        if i >= 0 and n.at < segments[i].end and clean and i not in given:
            given[i] = clean
    taken: set[str] = set()

    def unique(name: str) -> str:
        out, k = name, 2
        while out.lower() in taken:
            suffix = f"_{k}"
            out, k = name[: MAX_STEM - len(suffix)] + suffix, k + 1
        taken.add(out.lower())
        return out

    for i in sorted(given):
        names[i] = unique(given[i])
    for i in range(len(names)):
        if i not in given:
            names[i] = unique(names[i])
    return names


def join_layout(segments: Sequence[Segment], keep: Sequence[bool], length: int) -> JoinLayout:
    """The pieces as one sound: each piece runs from its start to the next piece's start (the
    pause after it included), so a left-out piece is cut out with its pause and the rest keep
    their rhythm. Audio before the first piece stays."""
    spans: list[tuple[int, int]] = []
    lead = segments[0].start if segments else length
    if lead > 0:
        spans.append((0, lead))
    starts: list[int] = []
    out_len = lead
    for i, seg in enumerate(segments):
        if not keep[i]:
            continue
        end = segments[i + 1].start if i + 1 < len(segments) else length
        starts.append(out_len)
        spans.append((seg.start, end))
        out_len += end - seg.start
    return JoinLayout(tuple(spans), tuple(starts), out_len != length, out_len)


def fade_edges(
    piece: Audio, sample_rate: int, spec: SplitSpec, at_start: bool = True, at_end: bool = True
) -> Audio:
    """`piece` faded in and out over `spec.fade_ms` at the edges asked for (a cosine curve), when
    `spec.fade` is on. A piece too short for both fades gets half its length each."""
    if not spec.fade:
        return piece
    n = ms_to_samples(spec.fade_ms, sample_rate)
    if at_start and at_end:
        n = min(n, int(piece.shape[1]) // 2)
    ms = 1000.0 * n / sample_rate
    return fades(piece, sample_rate, ms if at_start else 0, ms if at_end else 0, "cosine")


def piece_audio(audio: Audio, seg: Segment, sample_rate: int, spec: SplitSpec) -> Audio:
    """One piece of `audio`, faded at both edges when `spec.fade` is on."""
    return fade_edges(audio[:, seg.start : seg.end], sample_rate, spec)


def join_pieces(
    audio: Audio, layout: JoinLayout, spec: SplitSpec | None = None, sample_rate: int = 0
) -> Audio:
    """`audio` laid out as `layout` says. With `spec.fade` on, the edges where the sound was
    cut (not the ends of the file, nor where two spans run on from one another) are faded."""
    if not layout.spans:
        raise ValueError("No pieces to write")
    if spec is None or not spec.fade:
        if not layout.cut:
            return audio
        return np.concatenate([audio[:, a:b] for a, b in layout.spans], axis=1)
    spans = layout.spans
    parts = [
        fade_edges(
            audio[:, a:b],
            sample_rate,
            spec,
            # A cut edge: where the next kept span does not continue, or where the file
            # itself goes on past a first or last span (a left-out piece at either end).
            at_start=(spans[i - 1][1] != a) if i > 0 else a > 0,
            at_end=(spans[i + 1][0] != b) if i + 1 < len(spans) else b < audio.shape[1],
        )
        for i, (a, b) in enumerate(spans)
    ]
    return np.concatenate(parts, axis=1)


def plan_json(
    env: LevelEnvelope,
    audio: Audio,
    spec: SplitSpec,
    joined_at: Iterable[int],
    manual_cuts: Iterable[ManualCut],
    left_out_at: Iterable[int],
    base_name: str,
    named: Iterable[PieceName] = (),
    moved_at: Iterable[int] = (),
) -> dict[str, Any]:
    """The Studio's view of a split (`POST /api/fx/split`): every piece with its name (see
    `piece_names`) and whether it is included, the rows inside the pieces (each with the index
    of its piece, and of the cuts between it and the next row), every cut, and the included
    pieces laid out as one sound. `env` is the level envelope of `audio`; the cuts by hand are snapped on it.
    """
    manual = snap_manual_cuts(audio, env.sample_rate, manual_cuts)
    plan = split_plan(env, spec, joined_at, manual, moved_at)
    keep = included(plan.segments, left_out_at)
    names = piece_names(plan.segments, base_name, named)
    joined = join_layout(plan.segments, keep, env.length)
    index = {c: i for i, c in enumerate(plan.cuts)}
    return {
        "frames": env.length,
        "sample_rate": env.sample_rate,
        "pieces": [
            {"start": s.start, "end": s.end, "name": n, "included": k}
            for s, n, k in zip(plan.segments, names, keep, strict=True)
        ],
        "rows": [
            {"start": r.start, "end": r.end, "piece": r.piece, "link": [index[c] for c in r.link]}
            for r in plan.rows
        ],
        "cuts": [
            {
                "at": c.at,
                "pause_start": c.pause.start,
                "pause_end": c.pause.end,
                "state": c.state,
                "id": c.id,
            }
            for c in plan.cuts
        ],
        "joined": {
            "spans": [list(span) for span in joined.spans],
            "starts": list(joined.starts),
            "cut": joined.cut,
        },
    }


def outputs_audio(
    env: LevelEnvelope,
    audio: Audio,
    spec: SplitSpec,
    joined_at: Iterable[int],
    manual_cuts: Iterable[ManualCut],
    left_out_at: Iterable[int],
    base_name: str,
    one_file: bool,
    named: Iterable[PieceName] = (),
    moved_at: Iterable[int] = (),
) -> list[tuple[str, Audio]]:
    """What the Studio writes, as audio with the fades in (`POST /api/fx/split/output`): each
    included piece with its name, or the one joined sound named `base_name`."""
    manual = snap_manual_cuts(audio, env.sample_rate, manual_cuts)
    plan = split_plan(env, spec, joined_at, manual, moved_at)
    keep = included(plan.segments, left_out_at)
    if not any(keep):
        raise ValueError("No pieces to write")
    if one_file:
        layout = join_layout(plan.segments, keep, env.length)
        return [(base_name, join_pieces(audio, layout, spec, env.sample_rate))]
    names = piece_names(plan.segments, base_name, named)
    return [
        (n, piece_audio(audio, s, env.sample_rate, spec))
        for s, n, k in zip(plan.segments, names, keep, strict=True)
        if k
    ]
