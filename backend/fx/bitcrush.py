"""Bitcrusher: fewer bits and a lower sample rate, for lo-fi grit.

Bits rounds each sample to a coarser grid of levels across full scale (as a lower bit depth
stores it), so quiet sounds are crushed harder than loud ones, as on old hardware. Rate holds
each sample for as long as a lower sample rate would (sample and hold, no smoothing filter), so
the highs fold back as the metallic aliasing of early samplers. Neither moves the sound in time
or changes its length.
"""

from __future__ import annotations

from fractions import Fraction

import numpy as np

from . import dsp

#: Bits at or above this are left as they are: the grid is finer than float audio needs.
TRANSPARENT_BITS = 24.0


def crush(audio: dsp.Audio, sample_rate: int, bits: float, rate_hz: float) -> dsp.Audio:
    y = audio
    frames = y.shape[1]
    if rate_hz < sample_rate and frames > 0:
        # Each frame takes the value of the last "sample" of the lower rate at or before it:
        # sample k of the lower rate falls on frame floor(k * sample_rate / rate). Whole-number
        # arithmetic on the rate as a fraction, so no frame is off by one from rounding.
        rate = Fraction(rate_hz).limit_denominator(1000)
        num, den = rate.numerator, rate.denominator
        k = (np.arange(frames, dtype=np.int64) * num) // (sample_rate * den)
        held = (k * (sample_rate * den)) // num
        del k
        y = np.take(y, held, axis=1)
    if bits < TRANSPARENT_BITS:
        # 2^(bits-1) steps per polarity, zero included (1 bit is -1, 0 and 1); fractional bits
        # give the grid sizes in between, whose top step falls short of full scale.
        levels = np.float32(2.0 ** (bits - 1.0))
        y = np.clip(np.round(y * levels) / levels, -1.0, 1.0)
    return np.ascontiguousarray(y, dtype=np.float32)
