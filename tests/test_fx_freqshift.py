"""Frequency shifter (backend/fx/freqshift.py): partials move by Hz, not by a ratio."""

from __future__ import annotations

import numpy as np
import numpy.typing as npt
from featherfoley.fx.freqshift import shift
from featherfoley.fx.modules import MODULES

SR = 48000
F32 = npt.NDArray[np.float32]


def _tones(hzs: list[float], frames: int = SR, channels: int = 1) -> F32:
    t = np.arange(frames) / SR
    y = sum(np.sin(2 * np.pi * hz * t) for hz in hzs) / len(hzs)
    return np.tile(np.asarray(y, dtype=np.float32), (channels, 1))


def _peaks(y: F32, count: int) -> list[float]:
    spec = np.abs(np.fft.rfft(y[0] * np.hanning(y.shape[1])))
    bins = np.argsort(spec)[-count:]
    return sorted(float(b) * SR / y.shape[1] for b in bins)


def test_each_partial_moves_by_the_same_number_of_hz() -> None:
    y = shift(_tones([1000.0, 2000.0, 3000.0]), SR, 130.0)
    for got, want in zip(_peaks(y, 3), [1130.0, 2130.0, 3130.0], strict=True):
        assert abs(got - want) <= 2.0


def test_down_moves_them_down_and_leaves_no_mirror_image() -> None:
    y = shift(_tones([1000.0]), SR, -300.0)
    (peak,) = _peaks(y, 1)
    assert abs(peak - 700.0) <= 2.0
    spec = np.abs(np.fft.rfft(y[0] * np.hanning(y.shape[1])))
    mirror = int(1300.0 * y.shape[1] / SR)
    assert spec[mirror - 3 : mirror + 4].max() < 0.01 * spec.max()


def test_level_length_and_channels_are_kept() -> None:
    x = _tones([800.0], 20001, 3)
    y = shift(x, SR, 50.0)
    assert y.shape == x.shape and y.dtype == np.float32
    assert abs(float(np.sqrt(np.mean(y**2))) - float(np.sqrt(np.mean(x**2)))) < 0.02


def test_zero_shift_silence_and_empty() -> None:
    x = _tones([440.0], 4000)
    np.testing.assert_array_equal(shift(x, SR, 0.0), x)
    assert np.all(shift(np.zeros((2, 50), np.float32), SR, 40.0) == 0)
    assert shift(np.zeros((1, 0), np.float32), SR, 40.0).shape == (1, 0)


def test_the_end_does_not_wrap_into_the_start() -> None:
    # A burst at the very end must not leak into the first frames.
    x = np.zeros((1, 4800), np.float32)
    x[0, -200:] = 0.8
    y = shift(x, SR, 100.0)
    assert np.abs(y[0, :100]).max() < 0.02


def test_it_is_a_creative_module_with_mix_delta_and_presets() -> None:
    d = MODULES["frequency_shifter"]
    assert d.category == "Creative" and d.mix and d.delta and not d.changes_length
    assert len(d.presets) >= 3
