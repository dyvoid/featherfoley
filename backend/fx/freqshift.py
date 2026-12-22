"""Frequency shifter: every frequency in the sound moved up or down by the same number of Hz.

Unlike a pitch shift, which multiplies frequencies, this adds to them, so a harmonic series
(100, 200, 300 Hz) shifted by 30 Hz becomes 130, 230, 330 Hz and stops being harmonic: the
result is eerie, bell-like or sci-fi. A shift of a few Hz gives a slow beating or phasing
between the original and the moved partials. The sound is made one-sided (the analytic signal,
with an FFT-based Hilbert transform over the whole sound), rotated by the shift and read back
as its real part, which moves each frequency without leaving a mirror image. Frequencies pushed
below 0 Hz fold back as their mirror. The sound is processed frame for frame, so its length and
timing are kept; each channel is handled on its own, one at a time, to bound the memory.
"""

from __future__ import annotations

import numpy as np

from . import dsp

#: Silence appended before the transform, in seconds: the Hilbert filter rings for a while, and
#: without room the end of the sound would wrap round into its start.
PAD_SECONDS = 0.25


def shift(audio: dsp.Audio, sample_rate: int, shift_hz: float) -> dsp.Audio:
    channels, frames = audio.shape
    if frames == 0 or shift_hz == 0.0:
        return np.ascontiguousarray(audio, dtype=np.float32)
    size = 1 << (frames + int(PAD_SECONDS * sample_rate) - 1).bit_length()
    # Weights that keep the positive frequencies (doubled) and drop the negative ones: the
    # analytic signal. DC and Nyquist stay as they are.
    weight = np.full(size // 2 + 1, 2.0)
    weight[0] = 1.0
    weight[-1] = 1.0
    # Rotation by shift_hz, in float64 phase: float32 loses the low bits within seconds.
    turn = np.exp((2j * np.pi * shift_hz / sample_rate) * np.arange(frames, dtype=np.float64))
    out = np.empty((channels, frames), dtype=np.float32)
    for c in range(channels):
        spec = np.fft.rfft(audio[c].astype(np.float64), size) * weight
        # One-sided spectrum to the full analytic signal: zeros for the negative half.
        full = np.zeros(size, dtype=np.complex128)
        full[: spec.size] = spec
        analytic = np.fft.ifft(full)[:frames]
        out[c] = (analytic * turn).real
    return out
