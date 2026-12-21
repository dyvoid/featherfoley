"""Saturation (backend/fx/ffmpeg_modules.py): characters, drive, the Tone tilt and Tape."""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import numpy.typing as npt
import pytest
from featherfoley.fx.chain import ChainSpec, ModuleSpec, render
from featherfoley.fx.modules import MODULES
from featherfoley.fx.store import FxStore

SR = 48000
F32 = npt.NDArray[np.float32]


def _tone(hz: float, level_db: float = -6.0, seconds: float = 1.0, sr: int = SR) -> F32:
    t = np.arange(int(seconds * sr)) / sr
    x = 10 ** (level_db / 20) * np.sin(2 * math.pi * hz * t)
    return np.tile(x.astype(np.float32), (2, 1))


def _run(x: F32, sr: int = SR, **params: Any) -> F32:
    store = FxStore(1 << 30)
    chain = ChainSpec(modules=[ModuleSpec(id="s", type="saturation", version=1, params=params)])
    return render(store, store.add_source(x, sr), chain).audio


def _harmonics_db(y: F32, hz: float, sr: int = SR) -> float:
    """Energy above the fundamental against the fundamental's (dB)."""
    spec = np.abs(np.fft.rfft(y[0] * np.hanning(y.shape[1])))
    f = np.fft.rfftfreq(y.shape[1], 1 / sr)
    fund = spec[np.abs(f - hz) < hz * 0.1]
    rest = spec[f > hz * 1.5]
    return 20 * math.log10(float(np.sqrt(np.sum(rest**2)) / np.sqrt(np.sum(fund**2))))


def test_length_is_kept_and_a_click_stays_on_its_sample() -> None:
    x = np.zeros((2, SR // 4), dtype=np.float32)
    x[:, 6000] = 0.5
    for character in ("soft", "tape", "hard"):
        y = _run(x, character=character, drive_db=6.0)
        assert y.shape == x.shape
        if character != "tape":  # Tape's roll-off is a filter: it smears a click
            assert int(np.argmax(np.abs(y[0]))) == 6000
        assert _run(x, character=character, drive_db=6.0, tone_pct=50.0).shape == x.shape


def test_more_drive_adds_more_harmonics_and_hard_adds_most() -> None:
    x = _tone(220.0)
    light = _harmonics_db(_run(x, drive_db=3.0), 220.0)
    heavy = _harmonics_db(_run(x, drive_db=18.0), 220.0)
    hard = _harmonics_db(_run(x, character="hard", drive_db=18.0), 220.0)
    assert light < heavy - 6.0
    assert hard > heavy


def test_drive_follows_the_sound_not_its_level() -> None:
    loud, quiet = _tone(220.0, -1.0), _tone(220.0, -30.0)
    y_loud, y_quiet = _run(loud, drive_db=12.0), _run(quiet, drive_db=12.0)
    np.testing.assert_allclose(y_quiet * (10 ** (29 / 20)), y_loud, atol=2e-4)
    # Brought back to its own peak, then Output moves it.
    assert np.abs(y_loud).max() == pytest.approx(np.abs(loud).max(), rel=0.05)
    y_down = _run(loud, drive_db=12.0, output_db=-6.0)
    np.testing.assert_allclose(y_down, y_loud * 10 ** (-6 / 20), atol=2e-4)


def test_tone_moves_where_the_saturation_lands() -> None:
    x = _tone(110.0, -12.0) + _tone(3000.0, -12.0)
    spec_f = np.fft.rfftfreq(x.shape[1], 1 / SR)

    def third_db(y: F32, hz: float) -> float:
        """A component's third harmonic against the component (dB)."""
        spec = np.abs(np.fft.rfft(y[0] * np.hanning(y.shape[1])))
        at = lambda f: float(spec[np.abs(spec_f - f) < 5].max())  # noqa: E731
        return 20 * math.log10(at(3 * hz) / at(hz))

    warm = _run(x, drive_db=9.0, tone_pct=-100.0)
    bright = _run(x, drive_db=9.0, tone_pct=100.0)
    # Tone down saturates the low end harder, Tone up the highs.
    assert third_db(warm, 110.0) > third_db(bright, 110.0) + 3
    assert third_db(bright, 3000.0) > third_db(warm, 3000.0) + 3


def test_tone_keeps_the_sounds_balance_where_nothing_saturates() -> None:
    # A quiet sound barely reaches the curve: the tilt and its mirror cancel out.
    x = (np.random.default_rng(0).standard_normal((2, SR // 2)) * 0.01).astype(np.float32)
    x[:, 0] = 0.5  # the peak the drive is measured from
    tilted, flat = _run(x, drive_db=0.0, tone_pct=100.0), _run(x, drive_db=0.0)

    def balance_db(y: F32) -> float:
        spec = np.abs(np.fft.rfft(y[0, 1000:])) ** 2
        f = np.fft.rfftfreq(y.shape[1] - 1000, 1 / SR)
        return 10 * math.log10(float(spec[f < 400].sum()) / float(spec[f > 3000].sum()))

    assert balance_db(tilted) == pytest.approx(balance_db(flat), abs=0.3)


def test_tape_controls_act_only_on_tape() -> None:
    x = (np.random.default_rng(1).standard_normal((2, SR // 2)) * 0.2).astype(np.float32)
    soft = _run(x, character="soft", drive_db=6.0)
    soft_other = _run(x, character="soft", drive_db=6.0, low_lift_db=6.0, high_cut_hz=3000.0)
    np.testing.assert_array_equal(soft, soft_other)
    tape_open = _run(x, character="tape", drive_db=6.0, low_lift_db=0.0, high_cut_hz=20000.0)
    tape_dark = _run(x, character="tape", drive_db=6.0, low_lift_db=0.0, high_cut_hz=3000.0)

    def top(y: F32) -> float:
        spec = np.abs(np.fft.rfft(y[0]))
        return float(np.sum(spec[np.fft.rfftfreq(y.shape[1], 1 / SR) > 8000] ** 2))

    assert top(tape_dark) < top(tape_open) * 0.1


def test_low_rates_mono_and_silence() -> None:
    y = _run(_tone(440.0, sr=8000)[:1], sr=8000, character="tape", drive_db=12.0, tone_pct=-50.0)
    assert y.shape == (1, 8000) and np.all(np.isfinite(y))
    assert np.all(_run(np.zeros((2, 4800), dtype=np.float32), drive_db=24.0) == 0)


def test_it_is_a_creative_module_with_mix_delta_and_presets() -> None:
    d = MODULES["saturation"]
    assert d.category == "Creative" and d.mix and d.delta and not d.changes_length
    assert {p.name for p in d.presets} >= {"Tape", "Crunch"}


def test_blocks_join_seamlessly(monkeypatch: pytest.MonkeyPatch) -> None:
    from featherfoley.fx import saturation

    x = (np.random.default_rng(3).standard_normal((2, 20003)) * 2.0).astype(np.float32)
    whole = saturation._bend(x, "soft")
    monkeypatch.setattr(saturation, "BLOCK_FRAMES", 4096)
    np.testing.assert_allclose(saturation._bend(x, "soft"), whole, atol=1e-6)


def test_tone_does_not_change_how_hard_the_peak_is_driven() -> None:
    from featherfoley.fx import saturation

    x = _tone(3000.0)
    for tone in (-100.0, 0.0, 100.0):
        _, gain_db = saturation.saturate(x, SR, "hard", 0.0, tone, 0.0, 0.0, 20000.0)
        # At 0 dB drive the tilted peak sits at the knee: hard clips nothing, so no gain.
        assert gain_db == pytest.approx(0.0, abs=0.05)
