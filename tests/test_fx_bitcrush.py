"""Bitcrusher (backend/fx/bitcrush.py): the bit grid and the held sample rate."""

from __future__ import annotations

import math
from fractions import Fraction

import numpy as np
import numpy.typing as npt
import pytest
from featherfoley.fx.bitcrush import crush
from featherfoley.fx.modules import MODULES

SR = 48000
F32 = npt.NDArray[np.float32]


def _noise(channels: int = 2, frames: int = SR // 2) -> F32:
    return (np.random.default_rng(0).standard_normal((channels, frames)) * 0.2).astype(np.float32)


def test_bits_put_every_sample_on_the_grid() -> None:
    y = crush(_noise(), SR, 4.0, float(SR))
    levels = y * 8  # 4 bits: 2^3 steps per polarity
    np.testing.assert_allclose(levels, np.round(levels), atol=1e-6)
    assert len(np.unique(y)) <= 17


def test_fewer_bits_add_more_error() -> None:
    x = _noise()
    err = [float(np.sqrt(np.mean((crush(x, SR, b, float(SR)) - x) ** 2))) for b in (12, 8, 4)]
    assert err[0] < err[1] < err[2]
    # Each bit halves the step: about 6 dB less error per bit.
    assert 20 * math.log10(err[1] / err[0]) == pytest.approx(24.0, abs=1.5)


def test_rate_holds_each_sample_for_the_lower_rate() -> None:
    x = _noise(1, 4800)
    y = crush(x, SR, 24.0, 12000.0)
    assert y.shape == x.shape
    np.testing.assert_array_equal(y[0, 0::4], x[0, 0::4])
    for k in range(1, 4):
        np.testing.assert_array_equal(y[0, k::4], x[0, 0::4])


@pytest.mark.parametrize("rate", [7000.0, 1375.0, 696.0, 2040.0, 11025.0])
def test_any_rate_holds_exactly_the_frames_it_should(rate: float) -> None:
    x = np.arange(10007, dtype=np.float32)[None] / 20000  # each frame's value is its index
    y = crush(x, SR, 24.0, rate)
    assert y.shape == x.shape
    held = np.round(y[0] * 20000).astype(np.int64)
    r = Fraction(rate)
    want = [math.floor(math.floor(Fraction(i) * r / SR) * SR / r) for i in range(10007)]
    np.testing.assert_array_equal(held, want)


def test_the_top_of_both_ranges_changes_nothing() -> None:
    x = _noise()
    np.testing.assert_array_equal(crush(x, SR, 24.0, 48000.0), x)
    np.testing.assert_array_equal(crush(x, 44100, 24.0, 48000.0), x)


def test_silence_empty_and_many_channels() -> None:
    assert np.all(crush(np.zeros((2, 100), np.float32), SR, 2.0, 1000.0) == 0)
    assert crush(np.zeros((1, 0), np.float32), SR, 2.0, 1000.0).shape == (1, 0)
    assert crush(_noise(6, 999), 8000, 6.0, 3000.0).shape == (6, 999)


def test_it_is_a_creative_module_with_mix_delta_and_presets() -> None:
    d = MODULES["bitcrusher"]
    assert d.category == "Creative" and d.mix and d.delta and not d.changes_length
    assert len(d.presets) >= 3


def test_one_bit_is_three_levels_and_never_past_full_scale() -> None:
    x = np.linspace(-1.5, 1.5, 1001, dtype=np.float32)[None]
    assert set(np.unique(crush(x, SR, 1.0, float(SR)))) == {-1.0, 0.0, 1.0}
    assert np.abs(crush(x, SR, 2.7, float(SR))).max() <= 1.0
