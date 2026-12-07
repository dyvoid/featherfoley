"""Pitch shifting that keeps the length (ADR 0011, "Pitch module").

WSOLA (waveform-similarity overlap-add): the sound is resampled, which moves its pitch and its
length together, then stretched back to its length without changing the pitch again. The
stretch copies Hann-windowed frames from the input; each frame's read position may move a
little (±10 ms) to where the input best continues the previous frame, so overlaps stay in
phase. The Variations generator (`variations.py`) uses the same stretch for its length spread.

Measured on test signals (ADR 0011): harmonic tones and chords stay clean at ±12 semitones,
and clicks keep their length and land within ~10 ms of their place.
"""

from __future__ import annotations

from fractions import Fraction

import numpy as np
from scipy.signal import resample_poly

from .dsp import Audio

#: Frame length, and how far (each way) a frame's read position may move to stay in phase.
FRAME_S = 0.04
TOLERANCE_S = 0.01
#: Correlate on every Nth sample of the overlap (the offsets themselves are searched in full).
DECIMATE = 4
#: Largest denominator of the resampling ratio: the pitch error stays far below a cent.
RATIO_DENOMINATOR = 500


def _fit(x: Audio, n: int) -> Audio:
    """Exactly n frames: cut, or pad with silence."""
    if x.shape[1] >= n:
        return np.ascontiguousarray(x[:, :n])
    return np.pad(x, ((0, 0), (0, n - x.shape[1])))


def wsola_stretch(x: Audio, sr: int, factor: float) -> Audio:
    """Make the sound `factor` times as long, pitch unchanged; offsets shared by all channels
    (found on a mono mix), so a stereo image stays intact."""
    n = x.shape[1]
    default_frame = max(64, 2 * round(FRAME_S * sr / 2))
    if abs(factor - 1) < 0.002 or n < 64:
        return x.copy()
    frame = default_frame if n >= default_frame * 2 else max(32, 2 * (n // 4))
    hop_out = frame // 2
    tol = min(round(TOLERANCE_S * sr), frame // 4)
    out_len = max(1, round(n * factor))

    win = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(frame) / frame)).astype(np.float32)
    pad = tol + frame + round(frame / factor)
    xp = np.pad(x.astype(np.float32, copy=False), ((0, 0), (pad, pad + frame)))
    mono = xp.mean(axis=0)
    span = hop_out - hop_out % DECIMATE or DECIMATE

    out = np.zeros((x.shape[0], out_len + frame), dtype=np.float64)
    norm = np.zeros(out_len + frame, dtype=np.float64)
    prev_in = 0
    k = 0
    while k * hop_out < out_len:
        out_pos = k * hop_out
        # Frames are copied unscaled, so map frame centres (not starts): events stay in time.
        ideal = round((out_pos + frame / 2) / factor - frame / 2)
        in_pos = ideal
        if k > 0:
            # The input's natural continuation of the previous frame, against every candidate
            # start within the tolerance: the most similar overlap keeps the frames in phase.
            ref = mono[pad + prev_in + hop_out : pad + prev_in + hop_out + span : DECIMATE]
            lo = pad + ideal - tol
            seg = mono[lo : lo + 2 * tol + span]
            cands = np.lib.stride_tricks.sliding_window_view(seg, span)[:, ::DECIMATE]
            in_pos = ideal - tol + int(np.argmax(cands @ ref))
        prev_in = in_pos
        out[:, out_pos : out_pos + frame] += xp[:, pad + in_pos : pad + in_pos + frame] * win
        norm[out_pos : out_pos + frame] += win
        k += 1

    # Divide by the summed windows, so overlaps add back to the input's level.
    res = np.where(norm[:out_len] > 1e-6, out[:, :out_len] / np.maximum(norm[:out_len], 1e-6), 0)
    return res.astype(np.float32)


def _resample(x: Audio, ratio: float) -> Audio:
    """Resample by `ratio` (output length ~ input length * ratio)."""
    frac = Fraction(ratio).limit_denominator(RATIO_DENOMINATOR)
    return np.asarray(resample_poly(x, frac.numerator, frac.denominator, axis=1), np.float32)


def shift(x: Audio, sr: int, semitones: float) -> Audio:
    """Shift the pitch by `semitones`, keeping the length exactly."""
    ratio = 2.0 ** (semitones / 12)
    return _fit(wsola_stretch(_resample(x, 1 / ratio), sr, ratio), x.shape[1])
