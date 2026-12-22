"""Ring modulator (backend/fx/ringmod.py): sums and differences, length and phase."""

from __future__ import annotations

import numpy as np
import numpy.typing as npt
from featherfoley.fx.modules import MODULES
from featherfoley.fx.ringmod import modulate

SR = 48000
F32 = npt.NDArray[np.float32]


def _sine(hz: float, frames: int = SR, channels: int = 1) -> F32:
    t = np.arange(frames) / SR
    return np.tile(np.sin(2 * np.pi * hz * t).astype(np.float32), (channels, 1))


def _peaks(y: F32, count: int) -> list[float]:
    spec = np.abs(np.fft.rfft(y[0] * np.hanning(y.shape[1])))
    bins = np.argsort(spec)[-count:]
    return sorted(float(b) * SR / y.shape[1] for b in bins)


def test_a_tone_comes_out_as_the_sum_and_the_difference() -> None:
    y = modulate(_sine(1000.0), SR, 300.0)
    low, high = _peaks(y, 2)
    assert abs(low - 700.0) <= 2.0 and abs(high - 1300.0) <= 2.0


def test_length_channels_and_peak_are_kept() -> None:
    x = _sine(500.0, 12345, 3)
    y = modulate(x, SR, 220.0)
    assert y.shape == x.shape and y.dtype == np.float32
    assert np.abs(y).max() <= np.abs(x).max() + 1e-6


def test_the_tone_starts_at_zero_phase_so_the_first_frame_is_silent() -> None:
    y = modulate(np.ones((2, 100), np.float32), SR, 100.0)
    assert y[0, 0] == 0.0 and y[1, 0] == 0.0 and y[0, 1] > 0.0


def test_a_carrier_past_the_rate_is_held_below_it() -> None:
    x = _sine(100.0, 4000, 1)
    y = modulate(x, 8000, 8000.0)
    ref = modulate(x, 8000, 0.49 * 8000)
    np.testing.assert_array_equal(y, ref)


def test_silence_and_empty() -> None:
    assert np.all(modulate(np.zeros((2, 50), np.float32), SR, 440.0) == 0)
    assert modulate(np.zeros((1, 0), np.float32), SR, 440.0).shape == (1, 0)


def test_it_is_a_creative_module_with_mix_delta_and_presets() -> None:
    d = MODULES["ring_modulator"]
    assert d.category == "Creative" and d.mix and d.delta and not d.changes_length
    assert len(d.presets) >= 3
