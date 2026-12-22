"""Tests for the effects modules built on ffmpeg's audio filters (ADR 0016)."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt
import pytest
from featherfoley.fx import ffmpeg_filter
from featherfoley.fx.chain import ChainSpec, ModuleSpec, RenderError, render
from featherfoley.fx.ffmpeg_filter import FilterError, run_filter
from featherfoley.fx.ffmpeg_modules import (
    AUTO_MAKEUP_SHARE,
    DEESS_FREQ_TABLE,
    FILTER_MODULES,
    CompressorParams,
    LimiterParams,
    auto_makeup_db,
    compressor_graph,
    deess_frequency_option,
    deess_intensity_option,
    gate_static_gain_db,
    limiter_graph,
    limiter_static_gain_db,
    static_gain_db,
)
from featherfoley.fx.store import FxStore

SR = 48000
F32 = npt.NDArray[np.float32]

#: Words that must never reach the user: the tool's name and the filters' own names.
INSIDER_WORDS = ("ffmpeg", "acompressor", "agate", "alimiter", "afftdn", "acrusher", "deesser")


def _render(audio: F32, sr: int = SR, **params: Any) -> F32:
    return _render_module("compressor", audio, sr, **params)


def _render_module(kind: str, audio: F32, sr: int = SR, **params: Any) -> F32:
    store = FxStore(1 << 30)
    chain = ChainSpec(modules=[ModuleSpec(id="c", type=kind, version=1, params=params)])
    return render(store, store.add_source(audio, sr), chain).audio


def _sine(level_db: float, seconds: float = 2.0, sr: int = SR, channels: int = 1) -> F32:
    t = np.arange(int(seconds * sr)) / sr
    x = 10 ** (level_db / 20) * np.sin(2 * math.pi * 440 * t)
    return np.tile(x.astype(np.float32), (channels, 1))


def _db(v: float) -> float:
    return 20 * math.log10(max(v, 1e-12))


def _noise(channels: int, frames: int, seed: int = 0) -> F32:
    rng = np.random.default_rng(seed)
    return (rng.standard_normal((channels, frames)) * 0.1).astype(np.float32)


# ----- Runner -----


@pytest.mark.parametrize("channels", [1, 2, 6, 9, 32])
@pytest.mark.parametrize("sr", [8000, 44100, 96000])
def test_runner_keeps_rate_channels_and_length(channels: int, sr: int) -> None:
    x = _noise(channels, sr // 3 + 7)
    y = run_filter(x, sr, "anull")
    assert y.shape == x.shape and y.dtype == np.float32
    assert np.array_equal(y, x)  # a pass-through filter returns the samples bit for bit


def test_runner_pads_and_trims_to_the_input_length() -> None:
    x = _noise(2, 4800)
    # A filter that drops the second half, and one that adds a tail.
    shorter = run_filter(x, SR, "atrim=end_sample=2400")
    assert shorter.shape == x.shape
    assert np.array_equal(shorter[:, :2400], x[:, :2400]) and not shorter[:, 2400:].any()
    longer = run_filter(x, SR, "apad=pad_len=1000")
    assert np.array_equal(longer, x)


def test_runner_handles_empty_and_large_input() -> None:
    assert run_filter(np.zeros((2, 0), np.float32), SR, "anull").shape == (2, 0)
    big = _noise(2, SR * 30)  # well past any pipe buffer
    assert np.array_equal(run_filter(big, SR, "anull"), big)


def test_runner_failure_raises_without_naming_the_tool() -> None:
    with pytest.raises(FilterError) as err:
        run_filter(_noise(1, 100), SR, "nosuchfilter")
    assert not any(w in str(err.value).lower() for w in INSIDER_WORDS)


def test_runner_uses_the_configured_executable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import subprocess

    from featherfoley.ffmpeg import bundled_ffmpeg

    configured = tmp_path / "my-ffmpeg.exe"
    configured.write_bytes(b"")
    ran: list[str] = []
    real_run = subprocess.run

    def spy(cmd: list[str], **kw: Any) -> Any:
        ran.append(cmd[0])
        return real_run([bundled_ffmpeg(), *cmd[1:]], **kw)

    monkeypatch.setattr(ffmpeg_filter.subprocess, "run", spy)
    try:
        ffmpeg_filter.configure(str(configured))
        run_filter(_noise(1, 100), SR, "anull")
        # A configured path that does not exist falls back to the bundled build (ADR 0012).
        ffmpeg_filter.configure(str(tmp_path / "missing-ffmpeg"))
        assert run_filter(_noise(1, 100), SR, "anull").shape == (1, 100)
    finally:
        ffmpeg_filter.configure("auto")
    assert ran == [str(configured), bundled_ffmpeg()]


def test_failing_module_is_a_render_error_naming_the_module(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from featherfoley.fx import ffmpeg_modules

    monkeypatch.setattr(ffmpeg_modules, "compressor_graph", lambda p: "nosuchfilter")
    with pytest.raises(RenderError, match="^Compressor: "):
        _render(_noise(1, 1000))


# ----- User-facing text -----


def test_filter_modules_never_show_insider_names() -> None:
    for m in FILTER_MODULES:
        text = json.dumps(m.describe()).lower()
        for word in INSIDER_WORDS:
            assert word not in text, f"{m.kind} shows {word!r} to the user"
        for key, prop in m.params.model_json_schema()["properties"].items():
            assert prop.get("description"), f"{m.kind}.{key} has no tooltip"
            assert prop.get("title"), f"{m.kind}.{key} has no label"


# ----- Compressor -----


def test_compressor_static_curve() -> None:
    assert static_gain_db(-30, -18, 4, 0) == 0
    assert static_gain_db(-6, -18, 4, 0) == pytest.approx(-9.0)  # 12 dB over -> 3 dB over
    assert static_gain_db(-18, -18, 4, 6) == pytest.approx(-0.75 * 9 / 12)  # mid-knee
    assert static_gain_db(-21, -18, 4, 6) == pytest.approx(0.0)  # knee start
    assert static_gain_db(-15, -18, 4, 6) == pytest.approx(-2.25)  # knee end meets the line


def test_compressor_auto_makeup_from_threshold_ratio_knee() -> None:
    p = CompressorParams(threshold_db=-18, ratio=4, knee_db=0)
    assert auto_makeup_db(p) == pytest.approx(13.5 * AUTO_MAKEUP_SHARE)
    assert auto_makeup_db(CompressorParams(threshold_db=0, ratio=4, knee_db=0)) == 0
    assert auto_makeup_db(CompressorParams(ratio=1)) == 0


@pytest.mark.parametrize("level_db", [-12.0, -6.0, 0.0])
def test_compressor_reduces_loud_steady_sound_near_the_static_curve(level_db: float) -> None:
    x = _sine(level_db)
    y = _render(x, auto_makeup=False, threshold_db=-18, ratio=4, knee_db=0, detection="peak")
    out = _db(float(np.abs(y[:, SR:]).max()))  # after the attack has settled
    expected = level_db + static_gain_db(level_db, -18, 4, 0)
    # The level detector rides between the sine's peaks, so the curve is met within ~1 dB.
    assert out == pytest.approx(expected, abs=1.0)
    assert out < level_db - 3


def test_compressor_leaves_sound_under_the_threshold_alone() -> None:
    x = _sine(-30.0)
    y = _render(x, auto_makeup=False, threshold_db=-18, knee_db=0)
    assert np.allclose(y, x, atol=1e-5)


@pytest.mark.parametrize("params", [{"ratio": 1.0}, {"mix_pct": 0.0}])
def test_compressor_neutral_settings_are_near_identity(params: dict[str, Any]) -> None:
    x = _noise(2, SR // 2) * 5
    y = _render(x, auto_makeup=False, **params)
    assert np.allclose(y, x, atol=1e-5)


def test_compressor_makeup() -> None:
    x = _sine(-6.0)
    base = _render(x, auto_makeup=False)
    manual = _render(x, auto_makeup=False, makeup_db=6.0)
    assert np.allclose(manual, base * 10 ** (6 / 20), atol=1e-4)
    auto = _render(x)
    gain = auto_makeup_db(CompressorParams())
    assert np.allclose(auto, base * 10 ** (gain / 20), atol=1e-4)
    # With Auto makeup on, the manual knob does nothing.
    assert np.array_equal(_render(x, makeup_db=20.0), auto)


@pytest.mark.parametrize("channels", [1, 2, 4, 9])
@pytest.mark.parametrize("sr", [8000, 96000])
def test_compressor_keeps_length_and_clicks_in_place(channels: int, sr: int) -> None:
    x = np.zeros((channels, sr), np.float32)
    x[:, sr // 2] = 0.9
    y = _render(x, sr, threshold_db=-40, ratio=10, attack_ms=0.1)
    assert y.shape == x.shape
    assert np.all(np.argmax(np.abs(y), axis=1) == sr // 2)


def test_compressor_silence_stays_silent() -> None:
    y = _render(np.zeros((2, SR), np.float32))
    assert np.all(np.isfinite(y)) and float(np.abs(y).max()) < 1e-9


@pytest.mark.parametrize(
    "params",
    [
        {"threshold_db": 1.0},
        {"threshold_db": -61.0},
        {"ratio": 0.5},
        {"ratio": 21.0},
        {"attack_ms": 0.0},
        {"release_ms": 4000.0},
        {"knee_db": 19.0},
        {"makeup_db": -1.0},
        {"mix_pct": 101.0},
        {"detection": "loudness"},
        {"threshold": 0.5},
    ],
)
def test_compressor_rejects_bad_params(params: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        _render(_noise(1, 1000), **params)


# ----- Shared by every filter module -----

#: Each filter module with settings that make it act hard on the test material.
HARD_SETTINGS: dict[str, dict[str, Any]] = {
    "compressor": {"threshold_db": -40, "ratio": 10, "attack_ms": 0.1},
    "de_esser": {"intensity_pct": 100, "max_reduction_db": 48},
    "gate": {"threshold_db": -20, "ratio": 20, "range_db": 80, "attack_ms": 0.1},
    "limiter": {"drive_db": 24, "ceiling_db": -12, "attack_ms": 0.1, "release_ms": 1},
    "de_noise": {"reduction_db": 40, "auto_floor": False, "floor_db": -20},
}


def test_every_filter_module_is_covered_here() -> None:
    assert {m.kind for m in FILTER_MODULES} == set(HARD_SETTINGS)


@pytest.mark.parametrize("kind", sorted(HARD_SETTINGS))
@pytest.mark.parametrize("channels", [1, 2, 9])
@pytest.mark.parametrize("sr", [8000, 44100, 96000])
def test_filter_module_keeps_length_and_clicks_in_place(kind: str, channels: int, sr: int) -> None:
    x = np.zeros((channels, sr), np.float32)
    x[:, sr // 2] = 0.9
    y = _render_module(kind, x, sr, **HARD_SETTINGS[kind])
    assert y.shape == x.shape
    assert np.all(np.argmax(np.abs(y), axis=1) == sr // 2)


@pytest.mark.parametrize("kind", sorted(HARD_SETTINGS))
def test_filter_module_silence_stays_silent(kind: str) -> None:
    y = _render_module(kind, np.zeros((2, SR), np.float32), **HARD_SETTINGS[kind])
    assert np.all(np.isfinite(y)) and float(np.abs(y).max()) < 1e-9


# ----- De-esser -----


def _band_db(x: F32, sr: int, lo: float, hi: float) -> float:
    """RMS level (dB) of x between lo and hi Hz."""
    spec = np.abs(np.fft.rfft(x, axis=-1)) ** 2
    freqs = np.fft.rfftfreq(x.shape[-1], 1 / sr)
    band = spec[..., (freqs >= lo) & (freqs < hi)].sum()
    return 10 * math.log10(max(float(band), 1e-30))


def _sibilant(sr: int, seconds: float = 2.0) -> F32:
    """A low buzz with bursts of loud 5-9 kHz noise: something for a de-esser to catch."""
    n = int(seconds * sr)
    t = np.arange(n) / sr
    buzz = sum(np.sin(2 * math.pi * 150 * k * t) / k for k in range(1, 12))
    buzz = buzz / np.abs(buzz).max() * 0.25
    spec = np.fft.rfft(np.random.default_rng(3).standard_normal(n))
    freqs = np.fft.rfftfreq(n, 1 / sr)
    spec[(freqs < 5000) | (freqs > 9000)] = 0
    hiss = np.fft.irfft(spec, n)
    hiss = hiss / np.sqrt(np.mean(hiss**2)) * 10 ** (-18 / 20)
    bursts = (np.sin(2 * math.pi * 1.5 * t) > 0.6).astype(float)
    return np.asarray([buzz * (1 - bursts) + hiss * bursts], np.float32)


@pytest.mark.parametrize("sr", [44100, 48000, 96000])
def test_deesser_turns_down_sibilance_and_leaves_the_rest(sr: int) -> None:
    x = _sibilant(sr)
    y = _render_module("de_esser", x, sr, intensity_pct=80, max_reduction_db=24)
    assert _band_db(y, sr, 5000, 9000) < _band_db(x, sr, 5000, 9000) - 3
    assert _band_db(y, sr, 100, 1000) == pytest.approx(_band_db(x, sr, 100, 1000), abs=0.5)


@pytest.mark.parametrize("params", [{"intensity_pct": 0.0}, {"max_reduction_db": 0.0}])
def test_deesser_neutral_settings_are_identity(params: dict[str, Any]) -> None:
    x = _sibilant(SR)
    y = _render_module("de_esser", x, **params)
    assert np.allclose(y, x, atol=1e-5)


def test_deesser_frequency_maps_hz_to_the_measured_table() -> None:
    f_lo, h_lo = DEESS_FREQ_TABLE[5]
    assert deess_frequency_option(h_lo, 44100) == pytest.approx((f_lo, h_lo))
    # At another rate the table's crossover scales with the rate.
    f, got = deess_frequency_option(3000.0, 96000)
    assert got == pytest.approx(3000.0)
    assert deess_frequency_option(3000.0 * 44100 / 96000, 44100)[0] == pytest.approx(f)
    # Out of reach at a low rate: the highest crossover possible, reported as applied.
    f, got = deess_frequency_option(8000.0, 16000)
    assert f == DEESS_FREQ_TABLE[-1][0] and got == pytest.approx(
        DEESS_FREQ_TABLE[-1][1] * 16000 / 44100
    )
    options = [deess_frequency_option(hz, 48000)[0] for hz in (500, 1000, 2000, 4000, 8000)]
    assert options == sorted(options)


@pytest.mark.parametrize("sr", [44100, 48000, 96000])
def test_deesser_crossover_matches_the_frequency_asked_for(sr: int) -> None:
    """Through the split at full de-essing, a tone at the frequency set comes out about 3 dB
    down (the slope there is gentle, about 1 dB per half octave, hence the tolerance)."""
    t = np.arange(sr) / sr
    noise = np.random.default_rng(0).standard_normal(sr) * 0.02  # keeps the detector busy
    for hz in (1000.0, 4000.0):
        x = np.asarray([0.02 * np.sin(2 * math.pi * hz * t) + noise], np.float32)
        y = _render_module(
            "de_esser", x, sr, intensity_pct=100, max_reduction_db=48, frequency_hz=hz
        )
        skip = sr // 4
        window = np.hanning(sr - skip)
        k = round(hz * (sr - skip) / sr)
        gain = abs(np.fft.rfft(y[0, skip:] * window)[k]) / abs(np.fft.rfft(x[0, skip:] * window)[k])
        assert _db(gain) == pytest.approx(-3.0, abs=0.75), f"{hz} Hz at {sr} Hz"


def test_deesser_intensity_is_about_as_strong_at_every_rate() -> None:
    cuts = []
    for sr in (44100, 48000, 96000):
        x = _sibilant(sr)
        y = _render_module("de_esser", x, sr, intensity_pct=85, max_reduction_db=24)
        cuts.append(_band_db(x, sr, 5000, 9000) - _band_db(y, sr, 5000, 9000))
    assert min(cuts) > 3 and max(cuts) - min(cuts) < 1.5, cuts
    assert deess_intensity_option(0, 48000) == 0
    assert deess_intensity_option(100, 96000) == pytest.approx(1.0, abs=0.01)


def test_deesser_reports_the_applied_frequency_through_the_chain() -> None:
    store = FxStore(1 << 30)
    spec = ModuleSpec(id="d", type="de_esser", version=1, params={"frequency_hz": 8000.0})
    res = render(store, store.add_source(_sibilant(16000), 16000), ChainSpec(modules=[spec]))
    applied = res.info["d"]["frequency_hz"]
    assert applied == pytest.approx(DEESS_FREQ_TABLE[-1][1] * 16000 / 44100)


@pytest.mark.parametrize(
    "params",
    [
        {"intensity_pct": -1.0},
        {"intensity_pct": 101.0},
        {"max_reduction_db": 49.0},
        {"frequency_hz": 400.0},
        {"frequency_hz": 9000.0},
        {"listen_removed": True},
        {"i": 0.5},
    ],
)
def test_deesser_rejects_bad_params(params: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        _render_module("de_esser", _noise(1, 1000), **params)


def test_deesser_handles_hot_signal_above_full_scale() -> None:
    from featherfoley.fx.chain import module_trace

    t = np.arange(SR // 2, dtype=np.float32) / SR
    hot = (2.0 * np.sin(2 * np.pi * 1000.0 * t))[None, :].astype(np.float32)
    store = FxStore(1 << 30)
    src = store.add_source(hot, SR)
    spec = ModuleSpec(id="d", type="de_esser", version=1, params={"intensity_pct": 80.0})
    chain = ChainSpec(modules=[spec], stop_after="d")
    res = render(store, src, chain)
    assert np.all(np.isfinite(res.audio))
    tr = module_trace(store, src, chain)
    assert np.all(np.isfinite(tr.trace.gain_db))
    assert np.all(np.isfinite(tr.trace.level_db))


# ----- Gate -----


def test_gate_static_curve() -> None:
    assert gate_static_gain_db(-10, -20, 4, 0, 80) == 0
    assert gate_static_gain_db(-25, -20, 4, 0, 80) == pytest.approx(-15.0)  # 5 under -> 15 off
    assert gate_static_gain_db(-60, -20, 4, 0, 30) == -30  # the range is the floor
    assert gate_static_gain_db(-17, -20, 4, 6, 80) == pytest.approx(0.0)  # knee end
    assert gate_static_gain_db(-23, -20, 4, 6, 80) == pytest.approx(
        -9.0
    )  # knee start meets the line
    assert gate_static_gain_db(-60, -20, 1, 6, 80) == 0  # 1:1 does nothing


def test_gate_turns_quiet_sound_down_to_its_curve() -> None:
    x = _sine(-50.0)
    y = _render_module("gate", x, threshold_db=-40, ratio=2, knee_db=0, range_db=80)
    out = _db(float(np.abs(y[:, SR:]).max()))
    # Peak detection rides each half-cycle's peak, so the curve is met within about 1 dB.
    assert out == pytest.approx(-50 + gate_static_gain_db(-50, -40, 2, 0, 80), abs=1.0)


def test_gate_leaves_sound_over_the_threshold_alone() -> None:
    x = _sine(-10.0)
    y = _render_module("gate", x, threshold_db=-30, knee_db=0, release_ms=500)
    assert np.allclose(y[:, SR // 10 :], x[:, SR // 10 :], atol=1e-4)


def test_gate_closes_down_to_the_range_between_hits() -> None:
    x = _noise(2, SR * 2) * 0.01  # about -40 dBFS of room noise
    x[:, SR // 2 : SR // 2 + 4800] = _noise(2, 4800, 5) * 5  # a loud hit
    y = _render_module("gate", x, threshold_db=-20, ratio=20, range_db=30, release_ms=20)
    tail = slice(SR, 2 * SR)
    assert _db(float(np.abs(y[:, tail]).max())) == pytest.approx(
        _db(float(np.abs(x[:, tail]).max())) - 30, abs=1.0
    )
    hit = slice(SR // 2 + 480, SR // 2 + 4800)
    assert np.allclose(y[:, hit], x[:, hit], atol=1e-3)


@pytest.mark.parametrize("params", [{"ratio": 1.0}, {"range_db": 0.0}])
def test_gate_neutral_settings_are_identity(params: dict[str, Any]) -> None:
    x = _noise(2, SR // 2) * 0.05
    y = _render_module("gate", x, threshold_db=-10, **params)
    assert np.allclose(y, x, atol=1e-6)


@pytest.mark.parametrize(
    "params",
    [
        {"threshold_db": 0.5},
        {"threshold_db": -81.0},
        {"ratio": 0.9},
        {"ratio": 21.0},
        {"range_db": -1.0},
        {"range_db": 81.0},
        {"attack_ms": 0.0},
        {"release_ms": 3001.0},
        {"knee_db": 19.0},
        {"detection": "rms"},
    ],
)
def test_gate_rejects_bad_params(params: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        _render_module("gate", _noise(1, 1000), **params)


# ----- Limiter -----


def test_limiter_static_curve() -> None:
    assert limiter_static_gain_db(-20, 0, -1) == 0
    assert limiter_static_gain_db(-1, 0, -1) == 0  # at the ceiling
    assert limiter_static_gain_db(0, 0, -1) == pytest.approx(-1.0)
    assert limiter_static_gain_db(-6, 12, -1) == pytest.approx(-7.0)  # drive counts


def test_limiter_graph_turns_auto_level_off_and_compensates_its_lookahead() -> None:
    g = limiter_graph(LimiterParams(), SR)
    assert ":level=0" in g and ":latency=1" in g


def test_limiter_shortest_attack_runs_at_low_rates() -> None:
    x = _sine(0.0, sr=8000, channels=2)
    y = _render_module("limiter", x, 8000, ceiling_db=-6, attack_ms=0.1)
    assert _db(float(np.abs(y).max())) <= -6 + 1e-4


@pytest.mark.parametrize("sr", [8000, 44100, 96000])
@pytest.mark.parametrize(
    ("drive_db", "ceiling_db"), [(0.0, -1.0), (12.0, -1.0), (24.0, 0.0), (6.0, -24.0)]
)
def test_limiter_holds_every_peak_at_the_ceiling(
    sr: int, drive_db: float, ceiling_db: float
) -> None:
    x = _sine(-3.0, sr=sr, channels=2)
    x[:, sr // 2 : sr // 2 + 64] = 1.0  # a transient over full scale before the drive
    x[1] *= 0.5  # channels at different levels
    y = _render_module("limiter", x, sr, drive_db=drive_db, ceiling_db=ceiling_db, attack_ms=0.1)
    assert _db(float(np.abs(y).max())) <= ceiling_db + 1e-4


def test_limiter_drive_raises_quiet_sound_and_leaves_it_unlimited() -> None:
    x = _sine(-30.0)
    y = _render_module("limiter", x, drive_db=12, ceiling_db=-1)
    assert np.allclose(y, x * 10 ** (12 / 20), atol=1e-5)


def test_limiter_settles_on_its_static_curve() -> None:
    x = _sine(-6.0)
    y = _render_module("limiter", x, drive_db=12, ceiling_db=-3, release_ms=20)
    out = _db(float(np.abs(y[:, SR:]).max()))
    assert out == pytest.approx(-6 + 12 + limiter_static_gain_db(-6, 12, -3), abs=0.1)


def test_limiter_neutral_settings_are_identity() -> None:
    x = _noise(2, SR // 2) * 0.05
    y = _render_module("limiter", x, drive_db=0, ceiling_db=0)
    assert np.allclose(y, x, atol=1e-6)


def test_limiter_limits_hot_input_without_re_normalizing() -> None:
    x = _sine(12.0)  # +12 dBFS, as a chain with gain before it can send
    y = _render_module("limiter", x, ceiling_db=-6, release_ms=20)
    assert _db(float(np.abs(y).max())) <= -6 + 1e-4
    assert _db(float(np.abs(y[:, SR:]).max())) == pytest.approx(-6.0, abs=0.1)


@pytest.mark.parametrize(
    "params",
    [
        {"drive_db": -0.5},
        {"drive_db": 24.5},
        {"ceiling_db": 0.1},
        {"ceiling_db": -24.5},
        {"attack_ms": 0.05},
        {"attack_ms": 81.0},
        {"release_ms": 0.5},
        {"release_ms": 8001.0},
        {"limit": 0.5},
    ],
)
def test_limiter_rejects_bad_params(params: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        _render_module("limiter", _noise(1, 1000), **params)


# ----- Through the API, as the Studio uses it -----


def test_api_renders_the_compressor_and_reports_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from .test_fx import _client, _decode

    client, fid = _client(tmp_path)
    src = client.post("/api/fx/sources/library", json={"file_id": fid}).json()["source_id"]
    mod = {"id": "c", "type": "compressor", "version": 1}
    dry = _decode(client.post("/api/fx/render", json={"source_id": src, "chain": {}}))
    params = {"threshold_db": -24.0, "ratio": 8.0, "auto_makeup": False}
    r = client.post(
        "/api/fx/render", json={"source_id": src, "chain": {"modules": [{**mod, "params": params}]}}
    )
    assert r.status_code == 200, r.text
    wet = _decode(r)
    assert wet.shape == dry.shape
    assert _db(float(np.abs(wet[:, 11025:]).max())) < _db(float(np.abs(dry).max())) - 6
    info = json.loads(r.headers["X-Fx-Info"])["c"]
    assert info["out_peak"] < info["in_peak"] and info["makeup_db"] == 0

    from featherfoley.fx import ffmpeg_modules

    monkeypatch.setattr(ffmpeg_modules, "compressor_graph", lambda p: "nosuchfilter")
    bad = client.post(
        "/api/fx/render",
        json={"source_id": src, "chain": {"modules": [{**mod, "params": {"ratio": 3.0}}]}},
    )
    assert bad.status_code == 500
    assert bad.json()["detail"].startswith("Compressor: ")
    assert "ffmpeg" not in bad.text.lower()


# ----- Mix (ADR 0031) -----


def test_compressor_mix_sounds_as_the_filter_s_own_mix_did() -> None:
    """The shared Mix stage replaced the compressor's own blend; a saved Parallel setting
    must sound the same as before."""
    x = _noise(2, SR // 2) * 5
    p = CompressorParams(threshold_db=-36, ratio=10, attack_ms=1, knee_db=0, mix_pct=40)
    before = run_filter(x, SR, compressor_graph(p) + ":mix=0.4")
    after = _render(x, **p.model_dump())
    assert np.allclose(after, before, atol=1e-5)


@pytest.mark.parametrize(
    "kind",
    [
        "compressor",
        "de_esser",
        "gate",
        "limiter",
        "clipper",
        "eq",
        "transient_shaper",
        "saturation",
        "bitcrusher",
        "ring_modulator",
        "frequency_shifter",
        "comb_resonator",
        "multiband_compressor",
        "de_noise",
    ],
)
def test_mix_zero_is_the_dry_sound_and_keeps_the_length(kind: str) -> None:
    x = _noise(2, SR // 3) * 5
    y = _render_module(kind, x, mix_pct=0.0)
    assert y.shape == x.shape
    assert np.allclose(y, x, atol=1e-6)
