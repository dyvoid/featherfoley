"""The part of a sound a render covers: IN/OUT times and silence trimming (ADR 0011).

Trim is not a module (it changes a sound's length), so it is resolved here into a chain's
`region` before rendering. The Studio's Trim silence button, `fx render` and `fx apply` all go
through `detect_silence` and `resolve_region`; there is no second implementation.
"""

from __future__ import annotations

import numpy as np

from .chain import MIN_REGION
from .dsp import Audio

#: Trim silence treats anything quieter than this (dBFS, any channel) as silence.
SILENCE_THRESHOLD_DB = -50.0
#: Kept before the first and after the last audible frame, so an onset is not clipped.
SILENCE_PAD_S = 0.006
#: A sound that would be trimmed below this is left whole.
SILENCE_MIN_KEPT_S = 0.02


def detect_silence(
    audio: Audio, sample_rate: int, threshold_db: float = SILENCE_THRESHOLD_DB
) -> tuple[int, int]:
    """[start, end) in frames that drops the silence at both ends; the whole sound when it is
    silent, too short or would be trimmed to almost nothing."""
    frames = int(audio.shape[1])
    if frames < 16 or audio.shape[0] == 0:
        return 0, frames
    loud = np.flatnonzero((np.abs(audio) >= 10.0 ** (threshold_db / 20.0)).any(axis=0))
    if loud.size == 0:
        return 0, frames
    pad = round(sample_rate * SILENCE_PAD_S)
    start = max(0, int(loud[0]) - pad)
    end = min(frames, int(loud[-1]) + 1 + pad)
    if end - start < round(sample_rate * SILENCE_MIN_KEPT_S):
        return 0, frames
    return start, end


def resolve_region(
    audio: Audio,
    sample_rate: int,
    start_s: float | None = None,
    end_s: float | None = None,
    trim_silence: bool = False,
    silence_db: float | None = None,
) -> tuple[int, int] | None:
    """The chain `region` for a sound, or None for all of it. `start_s`/`end_s` (seconds) pick
    a window; with `trim_silence` the silence (quieter than `silence_db`, default
    `SILENCE_THRESHOLD_DB`) is then cut from inside that window."""
    frames = int(audio.shape[1])
    start = 0 if start_s is None else max(0, round(start_s * sample_rate))
    end = frames if end_s is None else min(frames, round(end_s * sample_rate))
    if start_s is None and end_s is None and not trim_silence and frames < MIN_REGION:
        return None
    if end - start < MIN_REGION:
        raise ValueError(
            f"The region {start / sample_rate:.3f} s to {end / sample_rate:.3f} s is empty "
            f"(the sound is {frames / sample_rate:.3f} s)."
        )
    if trim_silence:
        threshold = SILENCE_THRESHOLD_DB if silence_db is None else silence_db
        inner = detect_silence(audio[:, start:end], sample_rate, threshold)
        start, end = start + inner[0], start + inner[1]
    if (start, end) == (0, frames):
        return None
    return start, end
