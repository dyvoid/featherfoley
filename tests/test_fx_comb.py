"""Comb / resonator (backend/fx/comb.py): rings at the pitch, keeps the length, stays stable."""

from __future__ import annotations

import numpy as np
import numpy.typing as npt
import pytest
from featherfoley.fx.comb import resonate
from featherfoley.fx.modules import MODULES

SR = 48000
F32 = npt.NDArray[np.float32]


def _noise(frames: int = SR, channels: int = 1) -> F32:
    return (np.random.default_rng(1).standard_normal((channels, frames)) * 0.2).astype(np.float32)


def _peak_of_response(pitch: float) -> float:
    """The frequency the ring is strongest at: the peak of the impulse response's spectrum."""
    x = np.zeros((1, SR * 2), np.float32)
    x[0, 0] = 1.0
    y = resonate(x, SR, pitch, 92.0)
    spec = np.abs(np.fft.rfft(y[0]))
    freqs = np.fft.rfftfreq(y.shape[1], 1.0 / SR)
    keep = (freqs >= pitch * 0.7) & (freqs <= pitch * 1.3)
    return float(freqs[keep][np.argmax(spec[keep])])


@pytest.mark.parametrize("pitch", [110.0, 440.0, 1000.0, 3000.0, 5000.0])
def test_the_ring_is_strongest_at_the_pitch_in_tune(pitch: float) -> None:
    assert abs(_peak_of_response(pitch) - pitch) <= pitch * 0.003


def test_an_impulse_rings_one_cycle_apart_and_dies_away() -> None:
    x = np.zeros((1, SR), np.float32)
    x[0, 10] = 1.0
    y = resonate(x, SR, 480.0, 80.0)  # 100 frames per cycle
    assert y[0, 110] > 0.3 * y[0, 10] and y[0, 210] < y[0, 110]
    assert np.abs(y[0, -2000:]).max() < 1e-3


def test_length_channels_and_dtype_are_kept_and_nothing_follows_the_end() -> None:
    x = _noise(12345, 3)
    y = resonate(x, SR, 220.0, 90.0)
    assert y.shape == x.shape and y.dtype == np.float32 and np.isfinite(y).all()


def test_broadband_loudness_is_kept() -> None:
    x = _noise(SR * 2)
    y = resonate(x, SR, 330.0, 90.0)
    ratio = float(np.sqrt(np.mean(y**2)) / np.sqrt(np.mean(x**2)))
    assert 0.8 < ratio < 1.25


def test_zero_amount_silence_empty_and_extreme_pitches() -> None:
    x = _noise(4000)
    np.testing.assert_array_equal(resonate(x, SR, 220.0, 0.0), x)
    assert np.all(resonate(np.zeros((2, 50), np.float32), SR, 220.0, 90.0) == 0)
    assert resonate(np.zeros((1, 0), np.float32), SR, 220.0, 90.0).shape == (1, 0)
    for sr, pitch in ((8000, 5000.0), (192000, 20.0), (44100, 5000.0)):
        out = resonate(_noise(sr), sr, pitch, 95.0)
        assert np.isfinite(out).all() and np.abs(out).max() < 20.0


def test_it_is_a_creative_module_with_mix_delta_and_presets() -> None:
    d = MODULES["comb_resonator"]
    assert d.category == "Creative" and d.mix and d.delta and not d.changes_length
    assert len(d.presets) >= 3
