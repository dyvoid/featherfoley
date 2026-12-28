"""Gain-reduction traces of the dynamics modules, measured from their input and output
(backend/fx/traces.py, ADR 0029), with their route and the `fx trace` command."""

# ruff: noqa: F811  (test arguments named after the imported fixtures)

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt
import pytest
from featherfoley.fx import traces
from featherfoley.fx.chain import ChainSpec, ModuleSpec, module_trace, render
from featherfoley.fx.ffmpeg_modules import (
    DeEsserParams,
    deess_frequency_option,
    deesser_split_low,
)
from featherfoley.fx.store import FxStore
from featherfoley.scan import compute_file_id

from .test_cli_server import library, run  # noqa: F401
from .test_fx import _client
from .test_fx_filters import _sibilant

F32 = npt.NDArray[np.float32]
SR = 48000


def _tone(level_db: float, seconds: float = 1.0, channels: int = 2) -> F32:
    t = np.arange(int(seconds * SR)) / SR
    x = 10 ** (level_db / 20) * np.sin(2 * math.pi * 220 * t)
    return np.asarray(np.stack([x] * channels), np.float32)


def _trace(kind: str, x: F32, sr: int = SR, **params: Any) -> traces.Trace:
    store = FxStore(1 << 30)
    spec = ModuleSpec(id="m", type=kind, version=1, params=params)
    chain = ChainSpec(modules=[spec], stop_after="m")
    return module_trace(store, store.add_source(x, sr), chain).trace


def _rendered(kind: str, x: F32, **params: Any) -> F32:
    store = FxStore(1 << 30)
    spec = ModuleSpec(id="m", type=kind, version=1, params=params)
    return render(store, store.add_source(x, SR), ChainSpec(modules=[spec])).audio


# ----- the measurement -----


def test_a_known_gain_curve_comes_back_per_hop() -> None:
    x = np.asarray(np.random.default_rng(1).uniform(0.1, 0.5, (2, 4800)), np.float64)
    gain = np.linspace(1.0, 0.1, 4800)
    hop = traces.trace_hop(SR)
    measured = traces.gain_per_hop(x * gain, x, hop)
    assert len(measured) == 100
    # The lowest in each hop: its last sample.
    assert measured == pytest.approx(gain[hop - 1 :: hop], rel=1e-9)


def test_silent_hops_keep_the_previous_gain() -> None:
    x = np.full((1, 480), 0.5)
    x[0, 96:288] = 0.0
    y = x * 0.5
    measured = traces.gain_per_hop(y, x, traces.trace_hop(SR))
    assert np.isnan(measured[2:6]).all()
    assert traces.hold(measured) == pytest.approx([0.5] * 10)
    assert traces.hold(traces.gain_per_hop(y * 0, x * 0, 48)) == pytest.approx([1.0] * 10)


def test_the_vectorised_one_pole_matches_its_loop() -> None:
    rng = np.random.default_rng(2)
    x = rng.standard_normal(5000)
    # Some poles past 1, as the de-esser's split has on input above full scale.
    a = rng.uniform(0.17, 1.3, 5000)
    b = 1.0 - a
    y = np.empty_like(x)
    acc = 0.0
    for n in range(len(x)):
        acc = a[n] * acc + b[n] * x[n]
        y[n] = acc
    assert traces.time_varying_one_pole(x, a, b) == pytest.approx(y, abs=1e-9)


def test_an_empty_sound_has_an_empty_trace() -> None:
    t = traces.finish(48, np.zeros(0, np.float32), np.zeros(0))
    assert (len(t.gain_db), t.min_gain_db, t.min_at) == (0, 0.0, 0)


# ----- Compressor -----


def test_compressor_trace_is_the_measured_gain_without_makeup() -> None:
    x = _tone(-6.0)
    t = _trace("compressor", x)
    y = _rendered("compressor", x)
    # Settled: the second half, where the tone is steady.
    half = x.shape[1] // 2
    total_db = 20 * math.log10(
        float(np.sqrt(np.mean(y[:, half:] ** 2)) / np.sqrt(np.mean(x[:, half:] ** 2)))
    )
    from featherfoley.fx.ffmpeg_modules import CompressorParams, auto_makeup_db

    settled = float(np.median(t.gain_db[len(t.gain_db) // 2 :]))
    assert settled == pytest.approx(total_db - auto_makeup_db(CompressorParams()), abs=0.3)
    assert settled < -3
    assert t.min_gain_db <= settled and t.gain_db[t.min_at] == t.min_gain_db


@pytest.mark.parametrize("kind", ["compressor", "gate", "de_esser", "limiter", "clipper"])
def test_a_trace_shows_the_module_alone_whatever_the_mix_and_gain(kind: str) -> None:
    """The Mix and the output gain come after the module (ADR 0031, 0045): neither changes what
    the module's trace says it takes off."""
    x = _tone(-6.0) if kind != "gate" else _tone(-60.0)
    full = _trace(kind, x)
    for mix in (50.0, 0.0):
        t = _trace(kind, x, mix_pct=mix, output_gain_db=9.0)
        assert np.allclose(t.gain_db, full.gain_db, atol=1e-4)


def test_compressor_silence_is_no_reduction_even_with_makeup() -> None:
    x = np.concatenate([np.zeros((2, SR // 2), np.float32), _tone(-30.0)], axis=1)
    t = _trace("compressor", x, threshold_db=-12.0, auto_makeup=False, makeup_db=12.0)
    assert t.min_gain_db == pytest.approx(0.0, abs=0.01)
    silent = _trace("compressor", np.zeros((1, 4800), np.float32), makeup_db=12.0)
    assert silent.min_gain_db == pytest.approx(0.0, abs=0.01)


def test_compressor_under_its_threshold_takes_nothing_off() -> None:
    t = _trace("compressor", _tone(-30.0), threshold_db=-12.0, knee_db=0.0)
    assert t.min_gain_db == pytest.approx(0.0, abs=0.01)


def test_compressor_level_follows_its_detection() -> None:
    x = _tone(-6.0)
    peak = _trace("compressor", x, detection="peak")
    rms = _trace("compressor", x, detection="rms")
    assert float(np.max(peak.level_db)) == pytest.approx(-6.0, abs=0.1)
    assert float(np.median(rms.level_db[50:-50])) == pytest.approx(-9.0, abs=0.2)


# ----- Gate -----


def test_gate_closes_the_pauses_by_its_range() -> None:
    x = _tone(-12.0, seconds=1.5)
    x[:, SR // 2 : SR] = 0.0005 * x[:, SR // 2 : SR] / np.abs(x).max()  # about -66 dBFS
    t = _trace("gate", x, threshold_db=-40.0, range_db=30.0)
    assert t.min_gain_db == pytest.approx(-30.0, abs=0.05)
    hop_s = t.hop / SR
    # Closed through the pause (after its release), open through the tone (the first hops
    # are the gate opening from closed).
    assert float(np.median(t.gain_db[int(0.7 / hop_s) : int(1.0 / hop_s)])) == pytest.approx(
        -30.0, abs=0.05
    )
    assert float(np.median(t.gain_db[int(0.1 / hop_s) : int(0.5 / hop_s)])) == pytest.approx(
        0.0, abs=0.01
    )
    assert _trace("gate", x, threshold_db=-40.0, ratio=1.0).min_gain_db == pytest.approx(
        0.0, abs=0.01
    )


# ----- Limiter -----


def test_limiter_trace_is_the_reduction_apart_from_the_drive() -> None:
    x = _tone(-6.0)
    t = _trace("limiter", x, drive_db=12.0, ceiling_db=-3.0, release_ms=20.0)
    settled = float(np.median(t.gain_db[len(t.gain_db) // 2 :]))
    # -6 dB driven by 12 comes out at the -3 dB ceiling: 9 dB taken off.
    assert settled == pytest.approx(-9.0, abs=0.2)
    assert float(np.max(t.level_db)) == pytest.approx(-6.0, abs=0.1)
    # Driven but under the ceiling: the drive is no reduction.
    quiet = _trace("limiter", _tone(-30.0), drive_db=12.0, ceiling_db=-1.0)
    assert quiet.min_gain_db == pytest.approx(0.0, abs=0.01)


def test_limiter_level_is_the_loudest_channel() -> None:
    x = _tone(-6.0)
    x[1] *= 0.1
    t = _trace("limiter", x)
    assert float(np.max(t.level_db)) == pytest.approx(-6.0, abs=0.1)


# ----- Clipper -----


@pytest.mark.parametrize("oversample", [False, True])
def test_clipper_trace_is_what_it_takes_off_the_peaks(oversample: bool) -> None:
    t = _trace("clipper", _tone(-6.0), reduction_db=4.0, knee=0.0, oversample=oversample)
    assert t.min_gain_db == pytest.approx(-4.0, abs=0.3)
    assert float(np.max(t.level_db)) == pytest.approx(-6.0, abs=0.1)


def test_clipper_trace_ignores_the_band_limiting_around_a_clip() -> None:
    """Oversampled, the clip's band limiting moves the samples near zero around each clipped
    peak; read sample by sample, they would show tens of dB of reduction that never happened."""
    x = np.asarray(np.random.default_rng(3).normal(0.0, 0.1, (2, SR)), np.float32)
    t = _trace("clipper", x, reduction_db=6.0, knee=0.0, oversample=True)
    assert -7.0 < t.min_gain_db < -4.0


def test_clipper_trace_with_nothing_to_clip() -> None:
    t = _trace("clipper", _tone(-6.0), reduction_db=0.0)
    assert t.min_gain_db == pytest.approx(0.0, abs=0.01)


# ----- De-esser -----


def test_deesser_split_is_the_filters_own() -> None:
    """With the split's low part recomputed, the output's highs are the input's highs divided by
    a ratio of at least 1 and at most the max reduction, sample by sample."""
    x = _sibilant(SR)
    p = DeEsserParams(intensity_pct=80.0, max_reduction_db=18.0)
    y = _rendered("de_esser", x, intensity_pct=80.0, max_reduction_db=18.0)
    low = deesser_split_low(x, deess_frequency_option(p.frequency_hz, SR)[0] ** 2)
    highs = x - low
    kept = y - low
    loud = np.abs(highs) > 1e-3
    ratio = np.abs(highs[loud]) / np.abs(kept[loud])
    assert ratio.min() > 1 - 1e-3
    assert ratio.max() < 10 ** (18.0 / 20) * 1.01
    assert ratio.max() > 2  # it did turn something down


@pytest.mark.parametrize("sr", [44100, 96000])
def test_deesser_trace_follows_the_sibilance(sr: int) -> None:
    x = _sibilant(sr)
    t = _trace("de_esser", x, sr, intensity_pct=80.0, max_reduction_db=12.0)
    assert t.min_gain_db == pytest.approx(-12.0, abs=0.1)
    bursts = (np.sin(2 * math.pi * 1.5 * np.arange(len(t.gain_db)) * t.hop / sr) > 0.6)[:-1]
    assert float(np.median(t.gain_db[:-1][bursts])) < -3
    # The buzz alone, well away from the bursts.
    calm = (np.sin(2 * math.pi * 1.5 * np.arange(len(t.gain_db)) * t.hop / sr) < -0.6)[:-1]
    assert float(np.median(t.gain_db[:-1][calm])) > -0.5
    assert _trace("de_esser", x, sr, intensity_pct=0.0).min_gain_db == pytest.approx(0.0, abs=0.01)


def test_deesser_trace_above_full_scale() -> None:
    """Hot input (a Gain before it) moves the filter's split pole past 1; the trace follows."""
    rng = np.random.default_rng(5)
    hot = np.asarray(rng.standard_normal((1, SR)) * 1.5, np.float32)
    assert _trace("de_esser", hot, intensity_pct=0.0).min_gain_db == pytest.approx(0.0, abs=0.01)
    t = _trace("de_esser", _sibilant(SR) * 6, intensity_pct=80.0, max_reduction_db=12.0)
    assert t.min_gain_db == pytest.approx(-12.0, abs=0.1)


# ----- chain, route, command -----


def test_module_trace_needs_a_dynamics_module_that_is_on() -> None:
    store = FxStore(1 << 30)
    src = store.add_source(_tone(-6.0), SR)
    gain = ModuleSpec(id="g", type="gain", version=1)
    off = ModuleSpec(id="c", type="compressor", version=1, enabled=False)
    with pytest.raises(ValueError, match="no gain-reduction trace"):
        module_trace(store, src, ChainSpec(modules=[gain], stop_after="g"))
    with pytest.raises(ValueError, match="is off"):
        module_trace(store, src, ChainSpec(modules=[off], stop_after="c"))
    with pytest.raises(ValueError, match="stop_after"):
        module_trace(store, src, ChainSpec(modules=[gain]))


def test_module_trace_measures_the_input_the_module_gets() -> None:
    """Behind a Gain, the trace's levels are of the Gain's output, and the input is the cached
    stage before the module."""
    store = FxStore(1 << 30)
    src = store.add_source(_tone(-6.0), SR)
    mods = [
        ModuleSpec(id="g", type="gain", version=1, params={"gain_db": -20.0}),
        ModuleSpec(id="c", type="compressor", version=1, params={"detection": "peak"}),
    ]
    t = module_trace(store, src, ChainSpec(modules=mods, stop_after="c")).trace
    assert float(np.max(t.level_db)) == pytest.approx(-26.0, abs=0.1)
    assert t.min_gain_db == pytest.approx(0.0, abs=0.01)  # -26 dB is under -18 dB


def test_api_trace(tmp_path: Path) -> None:
    client, fid = _client(tmp_path)
    src = client.post("/api/fx/sources/library", json={"file_id": fid}).json()
    sid = src["source_id"]
    comp = {"id": "c", "type": "compressor", "version": 1, "params": {"threshold_db": -30}}
    chain = {"modules": [comp], "stop_after": "c"}
    r = client.post("/api/fx/trace", json={"source_id": sid, "chain": chain})
    assert r.status_code == 200, r.text
    count, hop = int(r.headers["X-Fx-Trace-Count"]), int(r.headers["X-Fx-Trace-Hop"])
    assert hop == 22 and count == math.ceil(22050 / 22)
    body = np.frombuffer(r.content, dtype="<f4")
    level, gain = body[:count], body[count:]
    assert len(gain) == count and gain.max() <= 0.0
    assert float(r.headers["X-Fx-Trace-Min-Db"]) == pytest.approx(float(gain.min()), abs=1e-4)
    assert int(r.headers["X-Fx-Trace-Min-At"]) == int(np.argmin(gain))
    assert gain.min() < -6 and level.max() > -13

    gain_mod = {"id": "g", "type": "gain", "version": 1, "params": {}}
    bad = {"modules": [gain_mod], "stop_after": "g"}
    assert client.post("/api/fx/trace", json={"source_id": sid, "chain": bad}).status_code == 422
    missing = {"source_id": "nope", "chain": chain}
    assert client.post("/api/fx/trace", json=missing).status_code == 404


def test_api_trace_carries_each_band_of_a_multiband_module(tmp_path: Path) -> None:
    client, fid = _client(tmp_path)
    sid = client.post("/api/fx/sources/library", json={"file_id": fid}).json()["source_id"]
    mod = {
        "id": "m",
        "type": "multiband_compressor",
        "version": 1,
        "params": {"high_up_pct": 0, "high_down_pct": 0},
    }
    body = {"source_id": sid, "chain": {"modules": [mod], "stop_after": "m"}}
    r = client.post("/api/fx/trace", json=body)
    assert r.status_code == 200, r.text
    count = int(r.headers["X-Fx-Trace-Count"])
    assert int(r.headers["X-Fx-Trace-Bands"]) == 3
    series = np.frombuffer(r.content, dtype="<f4").reshape(-1, count)
    assert len(series) == 5
    np.testing.assert_allclose(series[1], np.minimum(series[2:].min(axis=0), 0), atol=1e-5)
    assert not series[4].any()


def test_fx_trace_command(run: Any, library: dict[str, Any], tmp_path: Path) -> None:
    chain = tmp_path / "chain.json"
    gate = {"id": "gate1", "type": "gate", "version": 1, "params": {"threshold_db": -3}}
    chain.write_text(json.dumps({"version": 1, "modules": [gate]}), encoding="utf-8")
    fid = compute_file_id(library["wind"])
    res = run("fx", "trace", str(chain), fid, "-m", "gate1", "--step", "100", "--json")
    assert res.exit_code == 0, res.output
    out = json.loads(res.stdout)
    assert (out["module"], out["type"]) == ("gate1", "gate")
    assert out["duration_s"] == pytest.approx(2.0)
    assert out["step_s"] == pytest.approx(0.1)
    assert len(out["reduction_db"]) == len(out["level_db"]) == 20
    # A -6 dBFS tone under a -3 dB threshold: the gate turns it down.
    assert out["most_reduction_db"] < -5
    assert min(out["reduction_db"]) == pytest.approx(out["most_reduction_db"], abs=0.01)

    # Behind a Reverse, times still run along the sound: a fade-in's quiet start is uncompressed.
    fade = {"id": "f", "type": "fades", "version": 1, "params": {"fade_in_ms": 1500.0}}
    rev = {"id": "r", "type": "reverse", "version": 1, "params": {}}
    comp = {"id": "c", "type": "compressor", "version": 1, "params": {"threshold_db": -20}}
    for mods, name in (([fade, comp], "plain.json"), ([fade, rev, comp], "rev.json")):
        path = tmp_path / name
        path.write_text(json.dumps({"version": 1, "modules": mods}), encoding="utf-8")
        got = json.loads(run("fx", "trace", str(path), fid, "-m", "c", "--json").stdout)
        assert got["reduction_db"][0] == 0.0 and got["reduction_db"][-1] < -3, name
        assert got["most_reduction_at_s"] > 1.5, name

    res = run("fx", "trace", str(chain), fid, "-m", "nope", "--json")
    assert res.exit_code == 2, res.output


def test_fx_trace_command_reports_the_multiband_s_bands(
    run: Any, library: dict[str, Any], tmp_path: Path
) -> None:
    fade = {"id": "f", "type": "fades", "version": 1, "params": {"fade_in_ms": 1500.0}}
    rev = {"id": "r", "type": "reverse", "version": 1, "params": {}}
    mb = {"id": "m", "type": "multiband_compressor", "version": 1, "params": {"mid_up_pct": 100}}
    fid = compute_file_id(library["wind"])
    for mods, name in (([fade, mb], "plain.json"), ([fade, rev, mb], "rev.json")):
        path = tmp_path / name
        path.write_text(json.dumps({"version": 1, "modules": mods}), encoding="utf-8")
        res = run("fx", "trace", str(path), fid, "-m", "m", "--json")
        assert res.exit_code == 0, res.output
        out = json.loads(res.stdout)
        assert [b["band"] for b in out["bands"]] == ["low", "mid", "high"]
        for b in out["bands"]:
            assert len(b["gain_db"]) == len(out["reduction_db"])
            assert b["most_down_db"] <= 0 <= b["most_up_db"]
        # The faded-in start is lifted, at the start of the sound whichever way it is read.
        gains = [g for b in out["bands"] for g in b["gain_db"][5:15]]
        assert max(gains) > 3, name
    shown = run("fx", "trace", str(tmp_path / "plain.json"), fid, "-m", "m", "--no-json")
    assert "mid:" in shown.output
