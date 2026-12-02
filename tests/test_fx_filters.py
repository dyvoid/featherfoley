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
    FILTER_MODULES,
    CompressorParams,
    auto_makeup_db,
    static_gain_db,
)
from featherfoley.fx.store import FxStore

SR = 48000
F32 = npt.NDArray[np.float32]

#: Words that must never reach the user: the tool's name and the filters' own names.
INSIDER_WORDS = ("ffmpeg", "acompressor", "agate", "alimiter", "afftdn", "acrusher", "deesser")


def _render(audio: F32, sr: int = SR, **params: Any) -> F32:
    store = FxStore(1 << 30)
    chain = ChainSpec(modules=[ModuleSpec(id="c", type="compressor", version=1, params=params)])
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

    configured = tmp_path / "my-ffmpeg"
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
