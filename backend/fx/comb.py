"""Comb / resonator: a very short feedback delay that rings at a chosen pitch.

The sound is fed back into itself after one period of the pitch, so every partial near that pitch
or one of its multiples is reinforced and rings on for a few cycles: noise gets a tone, an
impact gets a metallic or pipe-like colour. The feedback delay is a whole number of frames plus a
first-order all-pass for the fraction, so the pitch stays in tune up to high notes. The ring is
read only as far as the sound itself goes: nothing is added after its end, so the length is
kept. The output is scaled so that broadband sound keeps its loudness; a steady tone at the
pitch itself still gets louder (up to a few times at the highest Amount).
"""

from __future__ import annotations

import numpy as np
from scipy.optimize import brentq
from scipy.signal import lfilter

from . import dsp

#: Highest pitch as a share of the sample rate: the delay must stay a few frames long.
MAX_PITCH_SHARE = 0.25


def _allpass_coefficient(frac: float, omega: float) -> float:
    """The all-pass coefficient whose delay AT the pitch (angular frequency `omega`) is `frac`
    frames. The usual DC-matched value runs flat at high pitches by up to ten cents, because
    the all-pass delays high frequencies more than low ones."""
    dc = (1.0 - frac) / (1.0 + frac)

    def delay_error(c: float) -> float:
        z = np.exp(-1j * omega)
        return float(-np.angle((c + z) / (1.0 + c * z)) / omega - frac)

    try:
        return float(brentq(delay_error, -0.9, 0.95))
    except ValueError:
        return dc


def resonate(audio: dsp.Audio, sample_rate: int, pitch_hz: float, amount_pct: float) -> dsp.Audio:
    if audio.shape[1] == 0 or amount_pct <= 0.0:
        return np.ascontiguousarray(audio, dtype=np.float32)
    g = amount_pct / 100.0
    delay = sample_rate / min(pitch_hz, MAX_PITCH_SHARE * sample_rate)
    whole = max(1, int(np.floor(delay - 0.5)))
    frac = delay - whole  # 0.5 up to 1.5: where a first-order all-pass is accurate and stable
    c = _allpass_coefficient(
        frac, 2.0 * np.pi * min(pitch_hz, MAX_PITCH_SHARE * sample_rate) / sample_rate
    )
    # y = x / (1 - g z^-whole H(z)), with H = (c + z^-1) / (1 + c z^-1) the all-pass delay.
    a = np.zeros(whole + 2)
    a[0] = 1.0
    a[1] += c
    a[whole] -= g * c
    a[whole + 1] -= g
    b = np.array([1.0, c]) * np.sqrt(1.0 - g * g)
    y = lfilter(b, a, audio.astype(np.float64), axis=1)
    return np.ascontiguousarray(y, dtype=np.float32)
