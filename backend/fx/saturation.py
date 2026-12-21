"""Saturation: a curve that bends the sound's peaks over, adding harmonics and soft compression.

The sound is scaled so its loudest peak sits at the curve's knee (plus the Drive), bent by the
chosen character's curve and brought back to its own peak, so a quiet and a loud sound saturate
alike and come out at their own level (Output moves it from there). The curve runs at `OVERSAMPLE` times the sample rate so the added harmonics do not fold
back as inharmonic tones; only the change the curve makes is resampled, so the parts that stay
under the knee pass through bit-for-bit (no resampling filter colours them).

Tone tilts the sound around `TILT_PIVOT_HZ` before the curve and tilts it back by exactly as
much after it (pre- and de-emphasis): the sound's own balance is kept and only where it
saturates moves, the lows (Tone down, warm) or the highs (Tone up, bright). Tape adds its low
lift and high roll-off after the curve.
"""

from __future__ import annotations

import math
from typing import Literal

import numpy as np
import numpy.typing as npt
from scipy.signal import resample_poly

from . import dsp

Character = Literal["soft", "tape", "hard"]
F64 = npt.NDArray[np.float64]

#: The curve runs at this many times the sample rate. Raise it if heavy drive on bright sounds
#: leaves a metallic fizz (folded-back harmonics); it costs time in proportion.
OVERSAMPLE = 4
#: The curve runs over blocks of this many frames, so a long sound never needs its whole
#: oversampled copy in memory at once; each block reads `_MARGIN` frames past either end.
BLOCK_FRAMES = 1 << 16
_MARGIN = 64
#: Where the Tone control tilts around (Hz).
TILT_PIVOT_HZ = 800.0
#: The tilt at full Tone (dB between the far ends): half of it on each side of the pivot.
#: Raise it for a stronger warm/bright difference.
TONE_TILT_DB = 12.0
#: The width of the tilt's two shelves (shelf Q): lower is a gentler, wider tilt.
TILT_Q = 0.5
#: Tape's low lift sits on a shelf at this frequency (Hz).
TAPE_LOW_HZ = 100.0


def _curve(u: F64, character: Character) -> F64:
    """Each character's curve: slope 1 at zero, so quiet parts pass at their own level, and
    a ceiling of 1."""
    if character == "soft":
        return np.tanh(u)
    if character == "tape":
        # Rounder than tanh: it bends earlier and approaches its ceiling more slowly.
        return (2.0 / math.pi) * np.arctan((math.pi / 2.0) * u)
    return np.clip(u, -1.0, 1.0)


def _bend(x: dsp.Audio, character: Character) -> dsp.Audio:
    """What the curve changes, at the sample rate: oversampled, bent and filtered back down,
    block by block (the resampling filter is far shorter than the margin)."""
    frames = x.shape[1]
    change = np.empty(x.shape, dtype=np.float32)
    for start in range(0, frames, BLOCK_FRAMES):
        lo, hi = max(0, start - _MARGIN), min(frames, start + BLOCK_FRAMES + _MARGIN)
        up = resample_poly(x[:, lo:hi].astype(np.float64), OVERSAMPLE, 1, axis=1)
        down = resample_poly(_curve(up, character) - up, 1, OVERSAMPLE, axis=1)
        end = min(frames, start + BLOCK_FRAMES)
        change[:, start:end] = down[:, start - lo : end - lo]
    return change


def _tilt(tone_pct: float, sample_rate: int, sign: float) -> list[dsp.Biquad]:
    half = sign * tone_pct / 100.0 * TONE_TILT_DB / 2.0
    if half == 0.0:
        return []
    return [
        dsp.low_shelf(TILT_PIVOT_HZ, -half, TILT_Q, sample_rate),
        dsp.high_shelf(TILT_PIVOT_HZ, half, TILT_Q, sample_rate),
    ]


def saturate(
    audio: dsp.Audio,
    sample_rate: int,
    character: Character,
    drive_db: float,
    tone_pct: float,
    output_db: float,
    low_lift_db: float,
    high_cut_hz: float,
) -> tuple[dsp.Audio, float]:
    """The saturated sound, brought back to the input's peak and moved by `output_db`, and the
    gain (dB) its quiet parts, under the knee, came out with."""
    peak = dsp.peak_of(audio)
    if peak <= 0.0 or audio.shape[1] == 0:
        return audio.copy(), 0.0
    tilted = dsp.apply_biquads(audio, _tilt(tone_pct, sample_rate, 1.0))
    # The drive is measured on the tilted sound, so Tone moves where it saturates and not how
    # hard: at 0 dB Drive the loudest tilted peak sits at the knee.
    tilted_peak = dsp.peak_of(tilted)
    if tilted_peak <= 0.0:
        return audio.copy(), 0.0
    drive = dsp.db_to_factor(drive_db) / tilted_peak
    x = (tilted * drive).astype(np.float32)
    y = x + _bend(x, character)
    after = _tilt(tone_pct, sample_rate, -1.0)
    if character == "tape":
        if low_lift_db > 0.0:
            after.append(dsp.low_shelf(TAPE_LOW_HZ, low_lift_db, math.sqrt(0.5), sample_rate))
        if high_cut_hz < 0.45 * sample_rate:
            after.append(dsp.lowpass(high_cut_hz, sample_rate))
    y = dsp.apply_biquads(y, after)
    out_peak = dsp.peak_of(y)
    if out_peak <= 0.0:
        return y, 0.0
    factor = peak / out_peak * dsp.db_to_factor(output_db)
    return dsp.scale(y, factor), 20.0 * math.log10(drive * factor)
