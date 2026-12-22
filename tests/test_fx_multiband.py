"""Multiband compressor (backend/fx/multiband.py): exact split, both-way evening, length."""

from __future__ import annotations

from typing import Any

import numpy as np
import numpy.typing as npt
import pytest
from featherfoley.fx.modules import MODULES
from featherfoley.fx.multiband import Amounts, split, trace
from featherfoley.fx.multiband import compress as compress_with_level

SR = 48000
F32 = npt.NDArray[np.float32]


def _all(pct: float) -> Amounts:
    return ((pct, pct), (pct, pct), (pct, pct))


def compress(audio: F32, *settings: Any) -> F32:
    return compress_with_level(audio, *settings)[0]


def _rms_db(y: F32, lo: int, hi: int) -> float:
    return float(10 * np.log10(np.mean(np.square(y[:, lo:hi].astype(np.float64))) + 1e-18))


def _noise(frames: int, level: float, channels: int = 2, seed: int = 0) -> F32:
    rng = np.random.default_rng(seed)
    return (rng.standard_normal((channels, frames)) * level).astype(np.float32)


def _hit_and_tail() -> F32:
    """A loud burst, then a long quiet tail: a wide range for the module to even out."""
    x = np.concatenate([_noise(SR // 4, 0.5, seed=1), _noise(SR, 0.02, seed=2)], axis=1)
    return x.astype(np.float32)


def test_the_bands_add_back_to_the_input_exactly() -> None:
    x = _noise(SR, 0.3, 3)
    bands = split(x, SR, 150.0, 3000.0)
    assert len(bands) == 3
    np.testing.assert_allclose(sum(bands), x.astype(np.float64), atol=1e-12)


def test_the_bands_hold_the_right_frequencies() -> None:
    t = np.arange(SR) / SR
    for hz, want in ((40.0, 0), (800.0, 1), (9000.0, 2)):
        tone = np.sin(2 * np.pi * hz * t).astype(np.float32)[None]
        energy = [float(np.mean(b**2)) for b in split(tone, SR, 150.0, 3000.0)]
        assert int(np.argmax(energy)) == want and energy[want] > 0.9 * 0.5


def test_no_amount_or_no_depth_leaves_the_sound_alone() -> None:
    x = _hit_and_tail()
    np.testing.assert_array_equal(compress(x, SR, 120, 2500, _all(0), 100, 10, 120), x)
    np.testing.assert_array_equal(compress(x, SR, 120, 2500, _all(80), 0, 10, 120), x)


def test_loud_parts_come_down_and_quiet_parts_come_up() -> None:
    x = _hit_and_tail()
    y = compress(x, SR, 120, 2500, _all(100), 100, 5, 60)
    hit = (0, SR // 4)
    tail = (SR // 2, SR + SR // 4)
    before = _rms_db(x, *hit) - _rms_db(x, *tail)
    after = _rms_db(y, *hit) - _rms_db(y, *tail)
    assert after < before - 12.0
    # Denser at the same peak level, so louder.
    assert np.abs(y).max() == pytest.approx(np.abs(x).max(), rel=1e-5)
    assert _rms_db(y, *tail) > _rms_db(x, *tail) + 6.0


def test_up_and_down_work_apart() -> None:
    x = _hit_and_tail()
    up = trace(x, SR, 120, 2500, ((100, 0),) * 3, 100, 2, 60).bands_db
    down = trace(x, SR, 120, 2500, ((0, 100),) * 3, 100, 2, 60).bands_db
    both = trace(x, SR, 120, 2500, _all(100), 100, 2, 60).bands_db
    assert up is not None and down is not None and both is not None
    assert up.min() == 0 and up.max() > 6
    assert down.max() == 0 and down.min() < -6
    np.testing.assert_allclose(up + down, both, atol=1e-5)


def test_a_steady_sound_is_worked_on_too() -> None:
    # Steady noise with little in the highs: nothing in it is far from its own average, but the
    # bands are far from each other.
    low, mid, high = split(_noise(SR, 0.2, seed=4), SR, 120, 2500)
    x = (low + mid + 0.05 * high).astype(np.float32)
    y = compress(x, SR, 120, 2500, _all(100), 100, 2, 120)

    def tilt(z: F32) -> float:
        b = split(z, SR, 120, 2500)
        return _rms_db(b[2].astype(np.float32), 0, SR) - _rms_db(b[1].astype(np.float32), 0, SR)

    assert tilt(y) > tilt(x) + 3.0


def test_the_lift_fades_out_with_a_tail_instead_of_cutting_it_off() -> None:
    t = np.arange(3 * SR) / SR
    x = (0.5 * np.sin(2 * np.pi * 1000 * t) * 10 ** (-50 * t / 20)).astype(np.float32)[None]
    bands = trace(x, SR, 120, 2500, _all(100), 100, 2, 120).bands_db
    assert bands is not None and bands[1].max() > 15
    assert np.abs(np.diff(bands[1][20:])).max() < 1.0


def test_a_hit_is_not_lifted_by_the_quiet_before_it() -> None:
    quiet, hit = _noise(SR // 2, 0.005, seed=5), _noise(SR // 4, 0.5, seed=6)
    x = np.concatenate([quiet, hit], axis=1).astype(np.float32)
    t = trace(x, SR, 120, 2500, ((100, 0),) * 3, 100, 100, 120)
    assert t.bands_db is not None
    at = SR // 2 // t.hop
    assert t.bands_db[1:, at - 50].min() > 6
    assert t.bands_db[1:, at - 1 : at + 100].max() < 0.5


def test_a_band_with_no_amount_is_not_touched() -> None:
    t = np.arange(SR) / SR
    low = 0.5 * np.sin(2 * np.pi * 60.0 * t)
    x = low.astype(np.float32)[None]
    amounts = ((0, 0), (0, 0), (100, 100))
    gains = trace(x, SR, 120, 2500, amounts, 100, 5, 60).bands_db
    assert gains is not None and not gains[:2].any() and gains[2].any()
    # A low tone sits in the low band, which has no amount; the high band holds only the
    # crossover's own leakage of it.
    y = compress(x, SR, 120, 2500, amounts, 100, 5, 60)
    assert float(np.max(np.abs(y[:, 2000:-2000] - x[:, 2000:-2000]))) < 2e-3


def test_length_channels_dtype_and_edge_cases() -> None:
    for frames in (0, 1, 10, 30, 5000):
        x = _noise(frames, 0.2, 3)
        y = compress(x, SR, 120, 2500, _all(80), 100, 10, 120)
        assert y.shape == x.shape and y.dtype == np.float32 and np.isfinite(y).all()
    assert np.all(
        compress(np.zeros((2, 4800), np.float32), SR, 120, 2500, _all(90), 100, 10, 100) == 0
    )
    # Crossovers past the sound's own limit, and a low edge above the high one.
    y = compress(_noise(8000, 0.2), 8000, 900, 12000, _all(80), 100, 10, 120)
    assert np.isfinite(y).all()
    y = compress(_noise(SR, 0.2), SR, 900, 200, _all(80), 100, 10, 120)
    assert np.isfinite(y).all()


def test_a_quiet_sound_and_a_loud_one_are_evened_alike() -> None:
    x = _hit_and_tail()
    loud = compress(x, SR, 120, 2500, _all(80), 100, 10, 120)
    quiet = compress(x * 0.5, SR, 120, 2500, _all(80), 100, 10, 120)
    np.testing.assert_allclose(loud * 0.5, quiet, atol=1e-3)


def test_digital_silence_between_hits_stays_silent() -> None:
    x = np.concatenate(
        [_noise(4800, 0.5), np.zeros((2, 9600), np.float32), _noise(4800, 0.5)], axis=1
    )
    y = compress(x, SR, 120, 2500, _all(100), 100, 5, 60)
    assert np.abs(y[:, 6000:13000]).max() < 1e-3


def test_it_is_a_dynamics_module_with_mix_delta_and_presets() -> None:
    d = MODULES["multiband_compressor"]
    assert d.category == "Dynamics" and d.mix and d.delta and not d.changes_length
    assert len(d.presets) >= 3


def test_the_mid_band_is_at_least_an_octave_wide() -> None:
    x = _noise(SR, 0.2)
    for asked in (100.0, 900.0, 1799.0):
        for got, want in zip(split(x, SR, 900.0, asked), split(x, SR, 900.0, 1800.0), strict=True):
            np.testing.assert_array_equal(got, want)


def test_the_trace_is_the_gain_the_render_applied() -> None:
    x = _hit_and_tail()
    settings = (150.0, 3000.0, ((50.0, 90.0), (80.0, 60.0), (65.0, 65.0)), 70.0, 10.0, 120.0)
    t = trace(x, SR, *settings)
    assert t.bands_db is not None and t.bands_db.shape == (3, len(t.gain_db))
    assert t.bands_db.min() < -1.0 and t.bands_db.max() > 1.0
    # Rebuilding the output from the bands and the traced gains gives the render.
    at = np.arange(x.shape[1])
    centres = np.arange(len(t.gain_db)) * t.hop + t.hop / 2
    built = sum(
        band * 10 ** (np.interp(at, centres, gain) / 20)
        for band, gain in zip(split(x, SR, 150.0, 3000.0), t.bands_db, strict=True)
    )
    built *= np.abs(x).max() / np.abs(built).max()
    np.testing.assert_allclose(built, compress(x, SR, *settings), atol=1e-5)
    # The one-curve reading: the most any band is turned down.
    np.testing.assert_array_equal(t.gain_db, np.minimum(t.bands_db.min(axis=0), 0))
    assert t.gain_db[t.min_at] == t.min_gain_db


def test_the_trace_of_nothing_is_empty() -> None:
    t = trace(np.zeros((2, 0), np.float32), SR, 150.0, 3000.0, _all(50), 100.0, 10, 120)
    assert len(t.gain_db) == 0 and t.bands_db is not None and t.bands_db.shape == (3, 0)
