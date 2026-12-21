"""The Transient shaper (backend/fx/transient.py): attack and sustain apart, length kept."""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import numpy.typing as npt
import pytest
from featherfoley.fx.chain import ChainSpec, ModuleSpec, RenderResult, render
from featherfoley.fx.modules import MODULES
from featherfoley.fx.store import FxStore
from featherfoley.fx.transient import shape, shaper_gain_db

SR = 48000
F32 = npt.NDArray[np.float32]
ONSET = int(0.1 * SR)


def _hit(seconds: float = 1.0, decay_s: float = 0.15, seed: int = 0) -> F32:
    """Noise that starts at 0.1 s and dies away: an impact."""
    t = np.arange(int(seconds * SR)) / SR
    env = np.where(t >= 0.1, np.exp(-(t - 0.1) / decay_s), 0.0)
    rng = np.random.default_rng(seed)
    return (rng.standard_normal((2, t.size)) * 0.3 * env).astype(np.float32)


def _run(x: F32, **params: Any) -> RenderResult:
    store = FxStore(1 << 30)
    chain = ChainSpec(
        modules=[ModuleSpec(id="t", type="transient_shaper", version=1, params=params)]
    )
    return render(store, store.add_source(x, SR), chain)


def _peak_db(x: F32, start: int, end: int) -> float:
    return 20 * math.log10(float(np.abs(x[:, start:end]).max()) + 1e-12)


def _rms_db(x: F32, start: int, end: int) -> float:
    return 10 * math.log10(float(np.mean(np.square(x[:, start:end], dtype=np.float64))) + 1e-20)


ATTACK = (ONSET, ONSET + int(0.005 * SR))
TAIL = (ONSET + int(0.3 * SR), ONSET + int(0.6 * SR))


@pytest.mark.parametrize(("attack_db", "change"), [(6.0, 1), (-6.0, -1)])
def test_attack_moves_the_start_of_a_hit_and_leaves_its_tail(attack_db: float, change: int) -> None:
    x = _hit()
    y = _run(x, attack_db=attack_db).audio
    assert (_peak_db(y, *ATTACK) - _peak_db(x, *ATTACK)) * change > 4.0
    assert _rms_db(y, *TAIL) == pytest.approx(_rms_db(x, *TAIL), abs=0.5)


@pytest.mark.parametrize(("sustain_db", "change"), [(6.0, 1), (-6.0, -1)])
def test_sustain_moves_the_tail_and_leaves_the_start(sustain_db: float, change: int) -> None:
    x = _hit()
    y = _run(x, sustain_db=sustain_db).audio
    assert (_rms_db(y, *TAIL) - _rms_db(x, *TAIL)) * change > 4.0
    assert _peak_db(y, *ATTACK) == pytest.approx(_peak_db(x, *ATTACK), abs=0.5)


def test_a_hit_at_the_very_start_is_an_attack() -> None:
    x = _hit()[:, ONSET:]
    y = _run(x, attack_db=6.0).audio
    assert _peak_db(y, 0, 240) - _peak_db(x, 0, 240) > 4.0


def test_neutral_settings_change_nothing() -> None:
    x = _hit()
    np.testing.assert_array_equal(_run(x).audio, x)


def test_a_steady_tone_is_left_alone_after_its_start() -> None:
    t = np.arange(SR) / SR
    x = np.tile((0.5 * np.sin(2 * np.pi * 110 * t)).astype(np.float32), (2, 1))
    gain = shaper_gain_db(x, SR, 12.0, 12.0, 20.0, 200.0)
    # A sound starts from silence: its first moments are its attack.
    assert np.abs(gain[SR // 4 :]).max() < 0.05


def test_steady_noise_does_not_pump() -> None:
    x = (np.random.default_rng(1).standard_normal((2, 2 * SR)) * 0.2).astype(np.float32)
    gain = shaper_gain_db(x, SR, 12.0, 12.0, 20.0, 200.0)
    assert np.abs(gain[SR // 4 :]).max() < 0.5


def test_length_is_kept_and_a_click_stays_on_its_sample() -> None:
    x = np.zeros((2, SR // 2), dtype=np.float32)
    x[:, 12000] = 0.8
    y = _run(x, attack_db=12.0, sustain_db=-12.0).audio
    assert y.shape == x.shape
    assert int(np.argmax(np.abs(y[0]))) == 12000
    assert float(y[0, 12000]) > 0.8 * 10 ** (9 / 20)  # the click is the attack: raised


@pytest.mark.parametrize(("channels", "frames", "rate"), [(1, 1, SR), (2, 5, 8000), (6, 100, SR)])
def test_short_sounds_any_rate_and_many_channels_keep_their_shape(
    channels: int, frames: int, rate: int
) -> None:
    x = np.random.default_rng(2).standard_normal((channels, frames)).astype(np.float32) * 0.3
    y = shape(x, rate, 12.0, -12.0, 20.0, 200.0)
    assert y.shape == x.shape and y.dtype == np.float32 and np.all(np.isfinite(y))


def test_the_channels_get_the_same_gain() -> None:
    x = _hit()
    x[1] *= 0.25
    y = shape(x, SR, 9.0, -9.0, 20.0, 200.0)
    nz = np.abs(x[0]) > 1e-4
    np.testing.assert_allclose(y[0][nz] / x[0][nz], y[1][nz] / x[1][nz], rtol=1e-4)


def test_silence_and_mono_render() -> None:
    assert np.all(_run(np.zeros((1, 4800), dtype=np.float32), attack_db=12.0).audio == 0)
    assert _run(_hit()[:1], sustain_db=6.0).audio.shape[0] == 1


def test_it_is_a_dynamics_module_with_mix_delta_and_presets() -> None:
    d = MODULES["transient_shaper"]
    assert d.category == "Dynamics" and d.mix and d.delta and not d.changes_length
    assert d.presets
