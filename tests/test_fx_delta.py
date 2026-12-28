"""Null tests for the delta's gain compensation (ADR 0034).

A sound a module leaves alone must give a silent delta at any Mix and output gain, once the output
gain (ADR 0045) and the module's fixed gain (`delta_gain_db`) are taken back out. `compensated_delta` mirrors `deltaOf` in
web/src/editor/audio/delta.ts; web/e2e/delta-formula.spec.ts pins the browser's side.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import numpy.typing as npt
import pytest
from featherfoley.fx import dsp
from featherfoley.fx.chain import ChainSpec, ModuleSpec, RenderResult, render
from featherfoley.fx.modules import MODULES
from featherfoley.fx.store import FxStore

SR = 48000
F32 = npt.NDArray[np.float32]
MIXES = (0.0, 25.0, 60.0, 100.0)
#: The delta of a sound a module leaves alone stays this far under the sound itself.
NULL_DB = -90.0


def compensated_delta(
    x: F32, out: F32, mix: float, gain_db: float, output_gain_db: float = 0.0
) -> npt.NDArray[np.float64]:
    """What the module removed: mix * x - (out / output_gain - (1 - mix) * x) / gain."""
    g = 10 ** (gain_db / 20)
    x64 = x.astype(np.float64)
    blend = out.astype(np.float64) / 10 ** (output_gain_db / 20)
    return mix * x64 - (blend - (1 - mix) * x64) / g


def _sine(level_db: float, hz: float = 440.0, seconds: float = 1.0, cosine: bool = False) -> F32:
    t = np.arange(int(seconds * SR)) / SR
    # A cosine is at full level from the first sample, so a gate is open from the start (a sine
    # starts quiet, and a gate opening is something it removes). Other modules get the sine: a
    # cosine starts with a click, which is sibilance to a de-esser.
    wave = np.cos if cosine else np.sin
    x = 10 ** (level_db / 20) * wave(2 * math.pi * hz * t)
    return np.tile(x.astype(np.float32), (2, 1))


def _run(kind: str, x: F32, **params: Any) -> RenderResult:
    store = FxStore(1 << 30)
    version = MODULES[kind].version
    chain = ChainSpec(modules=[ModuleSpec(id="m", type=kind, version=version, params=params)])
    return render(store, store.add_source(x, SR), chain)


def _null_db(x: F32, res: RenderResult, mix_pct: float, output_gain_db: float = 0.0) -> float:
    gain_db = res.info["m"]["delta_gain_db"]
    d = compensated_delta(x, res.audio, mix_pct / 100, gain_db, output_gain_db)
    return 20 * math.log10(max(float(np.abs(d).max()), 1e-30) / dsp.peak_of(x))


# Each case: a module set up so that the sound is under everything it reacts to.
UNTOUCHED: list[tuple[str, F32, dict[str, Any]]] = [
    ("compressor", _sine(-40.0), {"threshold_db": -20.0, "ratio": 4.0, "makeup_db": 9.0}),
    ("compressor", _sine(-40.0), {"threshold_db": -20.0, "ratio": 8.0, "auto_makeup": True}),
    ("limiter", _sine(-20.0), {"drive_db": 12.0, "ceiling_db": -1.0}),
    ("limiter", _sine(-20.0), {"drive_db": 0.0, "ceiling_db": -1.0}),
    ("gate", _sine(-6.0, cosine=True), {"threshold_db": -40.0}),
    ("de_esser", _sine(-6.0, hz=150.0), {}),
    ("eq", _sine(-6.0), {}),
    ("transient_shaper", _sine(-6.0), {}),
    ("bitcrusher", _sine(-6.0), {"bits": 24.0, "rate_hz": 48000.0}),
]


@pytest.mark.parametrize("mix_pct", MIXES)
@pytest.mark.parametrize(("kind", "x", "params"), UNTOUCHED, ids=lambda v: str(v)[:24])
def test_an_untouched_sound_gives_a_silent_delta(
    kind: str, x: F32, params: dict[str, Any], mix_pct: float
) -> None:
    res = _run(kind, x, mix_pct=mix_pct, **params)
    assert _null_db(x, res, mix_pct) < NULL_DB


@pytest.mark.parametrize("output_gain_db", [-24.0, 7.5, 24.0])
@pytest.mark.parametrize("mix_pct", [25.0, 100.0])
@pytest.mark.parametrize(("kind", "x", "params"), UNTOUCHED, ids=lambda v: str(v)[:24])
def test_the_output_gain_stays_out_of_the_delta(
    kind: str, x: F32, params: dict[str, Any], mix_pct: float, output_gain_db: float
) -> None:
    res = _run(kind, x, mix_pct=mix_pct, output_gain_db=output_gain_db, **params)
    assert _null_db(x, res, mix_pct, output_gain_db) < NULL_DB


def test_every_delta_module_reports_its_delta_gain() -> None:
    x = _sine(-40.0)
    for kind, definition in MODULES.items():
        res = _run(kind, x)
        assert ("delta_gain_db" in res.info["m"]) == definition.delta, kind


def test_the_gain_to_take_out_is_the_makeup_or_the_drive() -> None:
    x = _sine(-40.0)
    comp = _run("compressor", x, threshold_db=-20.0, makeup_db=7.5)
    assert comp.info["m"]["delta_gain_db"] == pytest.approx(7.5)
    assert comp.info["m"]["delta_gain_db"] == comp.info["m"]["makeup_db"]
    lim = _run("limiter", x, drive_db=6.0, ceiling_db=-3.0)
    assert lim.info["m"]["delta_gain_db"] == pytest.approx(6.0)  # the ceiling is no gain
    assert _run("gate", x).info["m"]["delta_gain_db"] == 0.0


@pytest.mark.parametrize("oversample", [True, False])
@pytest.mark.parametrize("mix_pct", MIXES)
def test_the_clipper_s_delta_is_silent_away_from_what_it_clips(
    oversample: bool, mix_pct: float
) -> None:
    """The Clipper always reaches the peak (its threshold is relative to it), so its null is
    everywhere the clip does not reach: exactly the input there, oversampled or not."""
    x = _sine(-12.0)
    x[:, 24000:24480] *= 4  # one loud burst; the rest stays under the knee
    res = _run("clipper", x, reduction_db=3.0, knee=0.5, oversample=oversample, mix_pct=mix_pct)
    d = compensated_delta(x, res.audio, mix_pct / 100, res.info["m"]["delta_gain_db"])
    knee = dsp.knee_start(res.info["m"]["threshold"], 0.5)
    hot = np.any(np.abs(x) > knee, axis=0)
    # The band-limited clip spreads over the down-filter's length around each clipped sample.
    reach = np.convolve(hot.astype(np.float64), np.ones(2 * 40 + 1), "same") > 0
    assert hot.any()
    assert float(np.abs(d[:, ~reach]).max()) < 1e-12  # the Mix's float rounding


@pytest.mark.parametrize("mix_pct", MIXES)
def test_the_saturation_s_delta_is_silent_away_from_what_it_bends(mix_pct: float) -> None:
    """Hard saturation is straight under its knee: the null holds there, oversampled."""
    x = _sine(-12.0)
    x[:, 24000:24480] *= 4  # one loud burst; the rest stays under the knee
    res = _run("saturation", x, character="hard", drive_db=6.0, mix_pct=mix_pct)
    d = compensated_delta(x, res.audio, mix_pct / 100, res.info["m"]["delta_gain_db"])
    away = np.ones(x.shape[1], dtype=bool)
    away[24000 - 200 : 24480 + 200] = False
    assert float(np.abs(d[:, away]).max()) < 1e-5


@pytest.mark.parametrize("mix_pct", MIXES)
def test_de_noise_s_delta_is_near_silent_on_a_sound_above_its_floor(mix_pct: float) -> None:
    """De-noise rebuilds the sound from its spectrum, so even untouched it is not bit-exact:
    its null is held to the filter's own resynthesis error, well under hearing."""
    x = _sine(-6.0)
    params = {"auto_floor": False, "floor_db": -80.0, "reduction_db": 1.0}
    res = _run("de_noise", x, mix_pct=mix_pct, **params)
    assert _null_db(x, res, mix_pct) < -60.0


@pytest.mark.parametrize("mix_pct", MIXES)
def test_the_multiband_s_delta_leaves_out_the_level_it_brings_back(mix_pct: float) -> None:
    """Only turned down, the quiet part after a hit is untouched but for the level at the end."""
    x = np.concatenate([_sine(-6.0), _sine(-40.0)], axis=1)
    amounts = {f"{band}_up_pct": 0.0 for band in ("low", "mid", "high")}
    res = _run("multiband_compressor", x, mix_pct=mix_pct, **amounts)
    gain_db = res.info["m"]["delta_gain_db"]
    assert gain_db > 1.0
    d = compensated_delta(x, res.audio, mix_pct / 100, gain_db)
    tail = d[:, -x.shape[1] // 4 :]
    assert 20 * np.log10(np.abs(tail).max() + 1e-12) < -100
