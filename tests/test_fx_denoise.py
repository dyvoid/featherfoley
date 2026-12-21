"""De-noise (backend/fx/ffmpeg_modules.py): the measured floor and the reduction."""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import numpy.typing as npt
import pytest
from featherfoley.fx.chain import ChainSpec, ModuleSpec, RenderResult, render
from featherfoley.fx.ffmpeg_filter import run_filter
from featherfoley.fx.ffmpeg_modules import (
    DENOISE_AUTO_MARGIN_DB,
    denoise_latency_frames,
    noise_floor_db,
)
from featherfoley.fx.modules import MODULES
from featherfoley.fx.store import FxStore
from scipy.signal import correlate

SR = 48000
F32 = npt.NDArray[np.float32]
QUIET = slice(2000, 20000)  # noise only
TONE = slice(40000, 60000)  # the tone over the noise


def _noisy_tone(noise_rms: float = 0.01, channels: int = 2) -> F32:
    t = np.arange(2 * SR) / SR
    tone = 0.5 * np.sin(2 * math.pi * 440 * t) * ((t > 0.5) & (t < 1.5))
    noise = np.random.default_rng(0).standard_normal(len(t)) * noise_rms
    return np.tile((tone + noise).astype(np.float32), (channels, 1))


def _run_at(x: F32, rate: int, **params: Any) -> RenderResult:
    store = FxStore(1 << 30)
    chain = ChainSpec(modules=[ModuleSpec(id="d", type="de_noise", version=1, params=params)])
    return render(store, store.add_source(x, rate), chain)


def _run(x: F32, **params: Any) -> RenderResult:
    return _run_at(x, SR, **params)


def _change_db(x: F32, y: F32, part: slice) -> float:
    return 20 * math.log10(float(np.sqrt(np.mean(y[0, part] ** 2) / np.mean(x[0, part] ** 2))))


def test_the_floor_is_measured_from_the_quiet_stretches() -> None:
    assert noise_floor_db(_noisy_tone(0.01), SR) == pytest.approx(-40.0, abs=0.5)
    assert noise_floor_db(_noisy_tone(0.001), SR) == pytest.approx(-60.0, abs=0.5)


@pytest.mark.parametrize("reduction_db", [6.0, 12.0, 24.0])
def test_auto_floor_turns_the_noise_down_by_the_reduction(reduction_db: float) -> None:
    x = _noisy_tone()
    res = _run(x, reduction_db=reduction_db)
    assert res.audio.shape == x.shape
    assert _change_db(x, res.audio, QUIET) == pytest.approx(-reduction_db, abs=1.0)
    assert _change_db(x, res.audio, TONE) == pytest.approx(0.0, abs=0.2)
    assert res.info["d"]["floor_db"] == pytest.approx(-40.0 + DENOISE_AUTO_MARGIN_DB, abs=0.5)


def test_a_floor_set_below_the_noise_leaves_it() -> None:
    x = _noisy_tone()
    res = _run(x, auto_floor=False, floor_db=-70.0)
    assert res.info["d"]["floor_db"] == -70.0
    assert abs(_change_db(x, res.audio, QUIET)) < 1.0


def test_silence_short_and_mono_sounds() -> None:
    assert np.all(_run(np.zeros((2, 4800), np.float32)).audio == 0)
    short = _noisy_tone()[:1, :100]
    y = _run(short, auto_floor=False, floor_db=-80.0, reduction_db=1.0).audio
    assert y.shape == (1, 100)
    assert float(np.abs(y - short).max()) < 1e-3
    assert noise_floor_db(np.zeros((1, 0), np.float32), SR) < -60


def test_it_is_a_cleanup_module_with_mix_delta_and_presets() -> None:
    d = MODULES["de_noise"]
    assert d.category == "Cleanup" and d.mix and d.delta and not d.changes_length
    assert len(d.presets) >= 3


@pytest.mark.parametrize(
    "rate", [8000, 11025, 16000, 22050, 32000, 44100, 48000, 88200, 96000, 192000]
)
def test_the_filter_s_latency_is_known_at_every_rate(rate: int) -> None:
    x = (np.random.default_rng(0).standard_normal((1, rate)) * 0.3).astype(np.float32)
    y = run_filter(x, rate, "afftdn=nr=1:nf=-80")
    lag = int(np.argmax(correlate(y[0], x[0], "full", method="fft"))) - (rate - 1)
    assert lag == denoise_latency_frames(rate)


@pytest.mark.parametrize("rate", [11025, 16000, 48000, 192000])
def test_the_sound_comes_out_on_time_and_whole_start_to_end(rate: int) -> None:
    x = (np.random.default_rng(1).standard_normal((2, rate // 2)) * 0.3).astype(np.float32)
    y = _run_at(x, rate, auto_floor=False, floor_db=-80.0, reduction_db=1.0).audio
    assert y.shape == x.shape
    assert float(np.abs(y - x).max()) < 1e-3


def test_one_loud_channel_does_not_lift_the_others_floor() -> None:
    x = _noisy_tone(0.001)
    x[0] = 0.3 * np.sin(2 * math.pi * 220 * np.arange(x.shape[1]) / SR)
    assert noise_floor_db(x, SR) == pytest.approx(-60.0, abs=0.5)
