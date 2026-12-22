"""Multiband compressor (backend/fx/multiband.py): exact split, both-way evening, length."""

from __future__ import annotations

import numpy as np
import numpy.typing as npt
from featherfoley.fx.modules import MODULES
from featherfoley.fx.multiband import compress, split

SR = 48000
F32 = npt.NDArray[np.float32]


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
    np.testing.assert_array_equal(compress(x, SR, 120, 2500, (0, 0, 0), 100, 10, 120), x)
    np.testing.assert_array_equal(compress(x, SR, 120, 2500, (80, 80, 80), 0, 10, 120), x)


def test_loud_parts_come_down_and_quiet_parts_come_up() -> None:
    x = _hit_and_tail()
    y = compress(x, SR, 120, 2500, (100, 100, 100), 100, 5, 60)
    hit = (0, SR // 4)
    tail = (SR // 2, SR + SR // 4)
    before = _rms_db(x, *hit) - _rms_db(x, *tail)
    after = _rms_db(y, *hit) - _rms_db(y, *tail)
    assert _rms_db(y, *hit) < _rms_db(x, *hit) - 1.0
    assert _rms_db(y, *tail) > _rms_db(x, *tail) + 1.0
    assert after < before - 3.0


def test_a_band_with_no_amount_is_not_touched() -> None:
    t = np.arange(SR) / SR
    low = 0.5 * np.sin(2 * np.pi * 60.0 * t)
    x = low.astype(np.float32)[None]
    y = compress(x, SR, 120, 2500, (0, 100, 100), 100, 5, 60)
    # A low tone sits in the low band, which has no amount; the other bands hold only the
    # crossover's own leakage of it.
    assert float(np.max(np.abs(y[:, 2000:-2000] - x[:, 2000:-2000]))) < 2e-3


def test_length_channels_dtype_and_edge_cases() -> None:
    for frames in (0, 1, 10, 30, 5000):
        x = _noise(frames, 0.2, 3)
        y = compress(x, SR, 120, 2500, (80, 80, 80), 100, 10, 120)
        assert y.shape == x.shape and y.dtype == np.float32 and np.isfinite(y).all()
    assert np.all(
        compress(np.zeros((2, 4800), np.float32), SR, 120, 2500, (90,) * 3, 100, 10, 100) == 0
    )
    # Crossovers past the sound's own limit, and a low edge above the high one.
    y = compress(_noise(8000, 0.2), 8000, 900, 12000, (80, 80, 80), 100, 10, 120)
    assert np.isfinite(y).all()
    y = compress(_noise(SR, 0.2), SR, 900, 200, (80, 80, 80), 100, 10, 120)
    assert np.isfinite(y).all()


def test_a_quiet_sound_and_a_loud_one_are_evened_alike() -> None:
    x = _hit_and_tail()
    loud = compress(x, SR, 120, 2500, (80, 80, 80), 100, 10, 120)
    quiet = compress(x * 0.5, SR, 120, 2500, (80, 80, 80), 100, 10, 120)
    np.testing.assert_allclose(loud * 0.5, quiet, atol=1e-3)


def test_digital_silence_between_hits_stays_silent() -> None:
    x = np.concatenate(
        [_noise(4800, 0.5), np.zeros((2, 9600), np.float32), _noise(4800, 0.5)], axis=1
    )
    y = compress(x, SR, 120, 2500, (100, 100, 100), 100, 5, 60)
    assert np.abs(y[:, 6000:13000]).max() < 1e-3


def test_it_is_a_dynamics_module_with_mix_delta_and_presets() -> None:
    d = MODULES["multiband_compressor"]
    assert d.category == "Dynamics" and d.mix and d.delta and not d.changes_length
    assert len(d.presets) >= 3
