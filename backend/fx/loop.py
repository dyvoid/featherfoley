"""The loop bake, its seam view and seam metrics (ADR 0004, ADR 0029): one implementation for the
Studio's Loop page (POST /api/fx/loop), the CLI and MCP (`loop_write`).

A loop is a region [start, end) of a sound and a crossfade of `fade` frames. The baked loop is a
buffer that repeats seamlessly: every frame of it plays once per cycle, and its wrap continues
the source. Three placements of the crossfade exist:

- **pre:** the last `fade` frames blend the loop's tail [end-fade, end) with the frames before
  the start, [start-fade, start). The wrap then runs into `start` as the source does. Needs room
  before the start.
- **post:** the first `fade` frames blend [start, start+fade) with the frames after the end,
  [end, end+fade). The wrap runs from end-1 into end as the source does. Needs room after the end.
- **head** (internal): no audio outside the loop. The loop's own head [start, start+fade) is the
  fade-in material for its tail, and the buffer starts after it, at start+fade: the loop comes out
  one crossfade shorter, and the crossfade is at most half the region.

`auto` takes pre, then post, then head, the first the sound has room for; a placement without
room falls back the same way.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from typing import Any, Literal

import numpy as np
import numpy.typing as npt

from .dsp import (
    Audio,
    FadeCurve,
    encode_audio,
    fade_in_gain,
    fade_out_gain,
    js_round,
    ms_to_samples,
    snap_to_zero_crossing,
)
from .loop_spec import LoopSpec, Placement

Resolved = Literal["pre", "post", "head"]

#: How far a loop point moves to reach a rising zero crossing, in frames.
SNAP_REACH = 4096
#: The seam view shows this much of each side of the wrap (ms), at least SEAM_VIEW_MIN frames.
SEAM_VIEW_MS = 25.0
SEAM_VIEW_MIN = 64
#: The seam score's energy match compares this much (ms) on each side of the wrap, at least
#: SEAM_ENERGY_MIN frames and at most a quarter of the loop.
SEAM_ENERGY_MS = 50.0
SEAM_ENERGY_MIN = 32
#: The crossfade overview sent while loop points move: at most this many min/max blocks.
OVERVIEW_BLOCKS = 2048


@dataclass(frozen=True)
class LoopLayout:
    """How a region bakes: the placement used, the crossfade, and the baked buffer's place."""

    start: int
    end: int
    mode: Resolved
    fade: int
    #: Frames between `start` and the baked buffer's first frame: the crossfade for head, else 0.
    #: A playback position p in the loop is frame start + head_skip + p of the sound.
    head_skip: int
    #: Frames in the baked buffer.
    length: int

    @property
    def fade_at_head(self) -> bool:
        """The crossfade sits at the buffer's start (post), not its end."""
        return self.mode == "post"

    @property
    def crossfade_at(self) -> int:
        """Where the crossfade sits in the sound, as the Studio shows it: after the start for
        post, else before the end."""
        return self.start if self.mode == "post" else self.end - self.fade


@dataclass(frozen=True)
class SeamMetrics:
    #: Absolute sample jump at the wrap (0: continuous).
    step_delta: float
    #: How well the slope carries across the wrap, in [0, 1].
    slope_continuity: float
    #: How alike the level is just before and just after the wrap, in [0, 1].
    energy_match: float
    #: All three in one, in [0, 1].
    seam_score: float


def fits(mode: Resolved, start: int, end: int, fade: int, length: int) -> bool:
    """Whether `mode` has the audio its crossfade needs."""
    if mode == "pre":
        return start - fade >= 0
    if mode == "post":
        return end + fade <= length
    return True


def room(layout: LoopLayout, spec: LoopSpec, sample_rate: int, length: int) -> dict[str, bool]:
    """Whether pre and post have room for the crossfade asked for, at the layout's points."""
    region = layout.end - layout.start
    fade = max(0, min(ms_to_samples(spec.fade_ms, sample_rate), region))
    return {m: fits(m, layout.start, layout.end, fade, length) for m in ("pre", "post")}


def clamp_region(start: float, end: float, length: int) -> tuple[int, int]:
    """Whole frames, with at least two frames of loop inside a sound `length` long."""
    s = max(0, min(math.floor(start), length - 2))
    e = max(s + 2, min(math.floor(end), length))
    return s, e


def snap_region(channel: npt.NDArray[np.floating], start: float, end: float) -> tuple[int, int]:
    """Both loop points moved onto the nearest rising zero crossing within SNAP_REACH."""
    return (
        snap_to_zero_crossing(channel, start, SNAP_REACH, "rising"),
        snap_to_zero_crossing(channel, end, SNAP_REACH, "rising"),
    )


def loop_layout(
    start: int, end: int, fade_frames: int, placement: Placement, length: int
) -> LoopLayout:
    """The layout `bake` uses for [start, end) of a sound `length` frames long."""
    region = end - start
    fade = max(0, min(int(fade_frames), region))
    order: list[Resolved] = (
        ["pre", "post", "head"] if placement == "auto" else [placement, "pre", "post", "head"]
    )
    mode: Resolved = next((m for m in order if fits(m, start, end, fade, length)), "head")
    if mode == "head":
        # An internal crossfade takes its fade-in from inside the region: at most half of it.
        fade = min(fade, region // 2)
    head_skip = fade if mode == "head" else 0
    return LoopLayout(start, end, mode, fade, head_skip, region - head_skip)


def layout_for(
    audio: Audio,
    sample_rate: int,
    start: float,
    end: float,
    spec: LoopSpec,
    snap: bool,
) -> LoopLayout:
    """The layout of a loop the user asked for: points snapped when asked, then clamped."""
    length = int(audio.shape[1])
    if length < 2:
        raise ValueError("The sound is too short to loop.")
    if snap:
        start, end = snap_region(audio[0], start, end)
    s, e = clamp_region(start, end, length)
    return loop_layout(s, e, ms_to_samples(spec.fade_ms, sample_rate), spec.placement, length)


def bake(audio: Audio, layout: LoopLayout, curve: FadeCurve) -> Audio:
    """The loop as a buffer that repeats seamlessly."""
    s, e, f = layout.start, layout.end, layout.fade
    out = audio[:, s + layout.head_skip : e].astype(np.float32, copy=True)
    if f == 0:
        return out
    # Mid-frame t keeps the gains strictly inside (0, 1) at the edges.
    t = (np.arange(f, dtype=np.float64) + 0.5) / f
    g = fade_out_gain(curve, t)
    k = fade_in_gain(curve, t)
    src = audio.astype(np.float64, copy=False)
    n = out.shape[1]
    if layout.mode == "pre":
        mixed = src[:, e - f : e] * g + src[:, s - f : s] * k
        out[:, n - f :] = mixed.astype(np.float32)
    elif layout.mode == "post":
        mixed = src[:, e : e + f] * g + src[:, s : s + f] * k
        out[:, :f] = mixed.astype(np.float32)
    else:
        mixed = src[:, e - f : e] * g + src[:, s : s + f] * k
        out[:, n - f :] = mixed.astype(np.float32)
    return out


def seam_metrics(baked: Audio, sample_rate: int) -> SeamMetrics:
    """How smooth the baked loop's wrap (its last frame into its first) is, on channel 0."""
    if baked.shape[0] == 0 or baked.shape[1] < 8:
        return SeamMetrics(0.0, 1.0, 1.0, 1.0)
    ch = baked[0].astype(np.float64)
    n = len(ch)
    step = abs(ch[0] - ch[n - 1])
    slope_tail = ch[n - 1] - ch[n - 2]
    slope_wrap = ch[0] - ch[n - 1]
    slope_head = ch[1] - ch[0]
    slope_jump = (abs(slope_wrap - slope_tail) + abs(slope_head - slope_wrap)) / 2
    slope = _unit(1 - slope_jump * 6)

    win = min(n // 4, max(SEAM_ENERGY_MIN, js_round(sample_rate * SEAM_ENERGY_MS / 1000)))
    rms_tail = math.sqrt(float(np.sum(ch[n - win :] ** 2)) / max(1, win)) if win else 0.0
    rms_head = math.sqrt(float(np.sum(ch[:win] ** 2)) / max(1, win)) if win else 0.0
    loudest = max(rms_tail, rms_head, 1e-6)
    energy = 1.0 if loudest < 1e-4 else min(rms_tail, rms_head) / loudest

    score = _unit(_unit(1 - step * 4) * 0.45 + slope * 0.25 + energy * 0.3)
    return SeamMetrics(float(step), slope, energy, score)


def _unit(x: float) -> float:
    return float(max(0.0, min(1.0, x)))


def seam_view(
    baked: Audio, sample_rate: int
) -> tuple[npt.NDArray[np.float32], npt.NDArray[np.float32]]:
    """Channel 0 on both sides of the wrap: the loop's last frames and its first, equally many."""
    if baked.shape[0] == 0 or baked.shape[1] < 8:
        empty = np.zeros(0, dtype=np.float32)
        return empty, empty
    ch = baked[0]
    n = len(ch)
    half = min(n // 2, max(SEAM_VIEW_MIN, js_round(sample_rate * SEAM_VIEW_MS / 1000)))
    return (
        np.ascontiguousarray(ch[n - half :], dtype=np.float32),
        np.ascontiguousarray(ch[:half], dtype=np.float32),
    )


def crossfade_part(baked: Audio, layout: LoopLayout) -> Audio:
    """The baked crossfade, which the Studio draws over the sound at `layout.crossfade_at`."""
    f = layout.fade
    if f == 0:
        return baked[:, :0]
    return baked[:, :f] if layout.fade_at_head else baked[:, baked.shape[1] - f :]


def overview(part: Audio, blocks: int = OVERVIEW_BLOCKS) -> tuple[int, Audio, Audio]:
    """Each channel's min and max per block of `part`, with at most `blocks` blocks: the block
    size, the mins and the maxs. A block of 1 is the audio itself."""
    frames = int(part.shape[1])
    block = max(1, math.ceil(frames / blocks)) if frames else 1
    if block == 1:
        return 1, part, part
    count = math.ceil(frames / block)
    padded = np.pad(part, ((0, 0), (0, count * block - frames)), mode="edge")
    shaped = padded.reshape(part.shape[0], count, block)
    return block, shaped.min(axis=2), shaped.max(axis=2)


def loop_answer(
    audio: Audio,
    sample_rate: int,
    layout: LoopLayout,
    spec: LoopSpec,
    with_audio: bool,
    fmt: Literal["f32", "i16"],
) -> bytes:
    """The body POST /api/fx/loop answers with (laid out in backend/fx/routes.py): the loop of
    `audio` that `layout` describes, its seam view and metrics, the baked crossfade's overview,
    and with `with_audio` the baked loop in `fmt`."""
    frames = int(audio.shape[1])
    baked = bake(audio, layout, spec.curve)
    metrics = seam_metrics(baked, sample_rate)
    tail, head = seam_view(baked, sample_rate)
    block, mins, maxs = overview(crossfade_part(baked, layout))
    parts = [
        tail.astype("<f4").tobytes(),
        head.astype("<f4").tobytes(),
        np.ascontiguousarray(mins, dtype="<f4").tobytes(),
        np.ascontiguousarray(maxs, dtype="<f4").tobytes(),
    ]
    audio_head: dict[str, Any] | None = None
    if with_audio:
        payload, scale = encode_audio(baked, fmt)
        parts.append(payload)
        audio_head = {"format": fmt, "scale": scale, "channels": int(baked.shape[0])}
    described = json.dumps(
        {
            "frames": frames,
            "sample_rate": sample_rate,
            "start": layout.start,
            "end": layout.end,
            "mode": layout.mode,
            "fade": layout.fade,
            "head_skip": layout.head_skip,
            "length": layout.length,
            "fade_at_head": layout.fade_at_head,
            "fits": room(layout, spec, sample_rate, frames),
            "metrics": {
                "step_delta": metrics.step_delta,
                "slope_continuity": metrics.slope_continuity,
                "energy_match": metrics.energy_match,
                "seam_score": metrics.seam_score,
            },
            "seam": {"frames": len(tail)},
            "overview": {
                "at": layout.crossfade_at,
                "frames": layout.fade,
                "block": block,
                "blocks": int(mins.shape[1]),
                "channels": int(mins.shape[0]),
            },
            "audio": audio_head,
        },
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return b"".join([len(described).to_bytes(4, "little"), described, *parts])
