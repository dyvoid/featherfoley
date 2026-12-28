"""Tests for the Studio effects chain (backend/fx, ADR 0011)."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt
import pytest
import soundfile as sf
from fastapi.testclient import TestClient
from featherfoley.api import create_app
from featherfoley.config import Config, LibraryConfig, PathsConfig, StudioConfig
from featherfoley.fx import dsp
from featherfoley.fx.chain import ChainSpec, ModuleSpec, Superseded, clamp_region, render
from featherfoley.fx.modules import MODULES, EqParams, eq_stages
from featherfoley.fx.routes import encode_audio
from featherfoley.fx.store import FxStore
from featherfoley.indexer import run_indexer
from featherfoley.scan import compute_file_id
from featherfoley.store import SfxStore
from pydantic import ValidationError

from .conftest import FakeEmbedder

FIXTURES = Path(__file__).parent / "fixtures" / "fx"
SR = 48000
F32 = npt.NDArray[np.float32]


def _mod(module_id: str, type_: str, enabled: bool = True, **params: Any) -> ModuleSpec:
    return ModuleSpec(id=module_id, type=type_, version=1, enabled=enabled, params=params)


def _chain(*mods: ModuleSpec, region: tuple[int, int] | None = None) -> ChainSpec:
    return ChainSpec(region=region, modules=list(mods))


def _render(audio: F32, chain: ChainSpec, sr: int = SR) -> F32:
    store = FxStore(1 << 30)
    return render(store, store.add_source(audio, sr), chain).audio


def _noise(channels: int = 2, frames: int = 4800, seed: int = 0) -> F32:
    rng = np.random.default_rng(seed)
    return (rng.standard_normal((channels, frames)) * 0.2).astype(np.float32)


def _sine(freq: float, frames: int = SR, amp: float = 0.5) -> F32:
    t = np.arange(frames) / SR
    return (amp * np.sin(2 * math.pi * freq * t)).astype(np.float32)[None, :]


# ----- Parity with the client chain this replaces -----


def _load_planar(name: str, channels: int) -> F32:
    return np.fromfile(FIXTURES / name, dtype="<f4").reshape(channels, -1)


def legacy_chain(shaper: dict[str, Any], eq: dict[str, Any], frames: int, sr: int) -> ChainSpec:
    """The client chain's fixed order (ADR 0010) as a chain: DC, reverse, EQ, clip, gain or
    normalize, fades, over the trimmed region."""
    mods: list[ModuleSpec] = []
    if shaper["dcOffsetRemove"]:
        mods.append(_mod("dc", "utility", dc_remove=True))
    if shaper["reverse"]:
        mods.append(_mod("rev", "reverse"))
    if eq["on"]:

        def cut(b: dict[str, Any]) -> dict[str, Any]:
            return {"on": b["on"], "freq_hz": b["freqHz"], "slope": b["slope"]}

        def tone(b: dict[str, Any], typed: bool) -> dict[str, Any]:
            out = {"on": b["on"], "freq_hz": b["freqHz"], "gain_db": b["gainDb"], "q": b["q"]}
            return {**out, "type": b["type"]} if typed else out

        params = {
            "hp": cut(eq["hp"]),
            "low": tone(eq["low"], True),
            "mid": tone(eq["mid"], False),
            "high": tone(eq["high"], True),
            "lp": cut(eq["lp"]),
        }
        mods.append(ModuleSpec(id="eq", type="eq", version=1, params=params))
    if shaper["clipReductionDb"] > 0.01:
        mods.append(
            _mod(
                "clip",
                "clipper",
                reduction_db=shaper["clipReductionDb"],
                knee=shaper["clipKnee"],
                oversample=shaper["clipOversample"],
            )
        )
    if shaper["normalizePeakDbfs"] is not None:
        mods.append(_mod("norm", "normalize", peak_dbfs=shaper["normalizePeakDbfs"]))
    else:
        mods.append(_mod("gain", "gain", gain_db=shaper["gainDb"]))
    mods.append(
        _mod(
            "fades",
            "fades",
            fade_in_ms=shaper["fadeInMs"],
            fade_out_ms=shaper["fadeOutMs"],
            curve=shaper["fadeCurve"],
        )
    )
    start = dsp.ms_to_samples(shaper["trimStartMs"], sr)
    end = frames - dsp.ms_to_samples(shaper["trimEndMs"], sr)
    return _chain(*mods, region=(start, end))


MANIFEST = json.loads((FIXTURES / "manifest.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", MANIFEST["cases"], ids=lambda c: str(c["name"]))
def test_matches_client_chain(case: dict[str, Any]) -> None:
    inp = MANIFEST["inputs"][case["input"]]
    source = _load_planar(inp["file"], inp["channels"])
    expected = _load_planar(case["file"], inp["channels"])
    chain = legacy_chain(case["shaper"], case["eq"], inp["frames"], inp["sampleRate"])
    got = _render(source, chain, inp["sampleRate"])
    assert got.shape == expected.shape
    # About -120 dB; the port lands at -135 dB or better (float32 rounding order). The cases
    # with a 4x oversampled clip were re-recorded from the backend when that clip stopped
    # filtering the samples it leaves alone (ADR 0034); the rest are still the client's.
    assert float(np.max(np.abs(got - expected))) < 1e-6


def test_fixture_clip_cases_really_clip() -> None:
    inp = MANIFEST["inputs"]["stereo48"]
    source = _load_planar(inp["file"], inp["channels"])
    for name in ("clip_6db_soft", "clip_3db_hard", "clip_6db_draft"):
        assert float(np.max(np.abs(_load_planar(f"{name}.f32", 2) - source))) > 0.05


# ----- Modules -----


def test_gain_is_exact_and_tiny_gains_are_identity() -> None:
    x = _noise()
    y = _render(x, _chain(_mod("g", "gain", gain_db=6.0)))
    assert np.allclose(y, x.astype(np.float64) * 10 ** (6 / 20), atol=1e-7)
    assert np.array_equal(_render(x, _chain(_mod("g", "gain", gain_db=0.0005))), x)


def test_normalize_hits_target_peak() -> None:
    y = _render(_noise(), _chain(_mod("n", "normalize", peak_dbfs=-3.0)))
    assert dsp.peak_of(y) == pytest.approx(10 ** (-3 / 20), rel=1e-6)
    silent = np.zeros((1, 100), dtype=np.float32)
    assert np.array_equal(_render(silent, _chain(_mod("n", "normalize"))), silent)


def test_normalize_to_loudness_hits_the_target_and_keeps_the_length() -> None:
    from featherfoley.analysis import integrated_lufs

    chain = _chain(
        ModuleSpec(
            id="n",
            type="normalize",
            version=2,
            params={"mode": "loudness", "target_lufs": -20.0},
        )
    )
    for x in (_noise(frames=SR * 3), _sine(1000.0, SR * 2, 0.05), _noise(1, frames=SR // 10)):
        y = _render(x, chain)
        assert y.shape == x.shape
        assert integrated_lufs(y, SR) == pytest.approx(-20.0, abs=0.01)
    # Silence (below the loudness gate) is left alone, as in peak mode.
    quiet = (_noise(frames=SR) * 1e-5).astype(np.float32)
    assert np.array_equal(_render(quiet, chain), quiet)
    # A version-1 chain still normalizes the peak.
    v1 = _render(_noise(), _chain(_mod("n", "normalize", peak_dbfs=-3.0)))
    assert dsp.peak_of(v1) == pytest.approx(10 ** (-3 / 20), rel=1e-6)


def test_fades_shape_the_ends_only() -> None:
    x = np.ones((1, SR), dtype=np.float32)
    y = _render(x, _chain(_mod("f", "fades", fade_in_ms=100, fade_out_ms=200, curve="linear")))
    n_in, n_out = 4800, 9600
    assert y[0, 0] == pytest.approx(0.5 / n_in)
    assert y[0, n_in - 1] == pytest.approx(1 - 0.5 / n_in)
    assert np.all(y[0, n_in : SR - n_out] == 1.0)
    assert y[0, -1] == pytest.approx(0.5 / n_out)


def test_reverse_and_dc_remove() -> None:
    x = _noise() + np.float32(0.3)
    assert np.array_equal(_render(x, _chain(_mod("r", "reverse"))), x[:, ::-1])
    y = _render(x, _chain(_mod("d", "utility", dc_remove=True)))
    assert np.all(np.abs(y.mean(axis=1)) < 1e-6)


@pytest.mark.parametrize("slope", [12, 24, 36, 48])
def test_eq_cuts_are_butterworth(slope: int) -> None:
    p = EqParams.model_validate({"hp": {"on": True, "freq_hz": 1000.0, "slope": slope}})
    stages = eq_stages(p, SR)
    assert len(stages) == slope // 12
    assert dsp.response_db(stages, 1000.0, SR) == pytest.approx(-3.01, abs=0.05)
    # An octave below the corner is down by about the slope.
    assert dsp.response_db(stages, 500.0, SR) == pytest.approx(-slope, abs=1.5)


def test_eq_bell_gain_at_center_and_filtered_sine_level() -> None:
    p = EqParams.model_validate({"mid": {"freq_hz": 1000.0, "gain_db": 6.0, "q": 2.0}})
    assert dsp.response_db(eq_stages(p, SR), 1000.0, SR) == pytest.approx(6.0, abs=1e-6)
    x = _sine(1000.0, amp=0.25)
    y = _render(x, _chain(_mod("e", "eq", mid={"freq_hz": 1000.0, "gain_db": 6.0, "q": 2.0})))
    settled = y[0, SR // 2 :]
    assert dsp.peak_of(settled[None, :]) == pytest.approx(0.25 * 10 ** (6 / 20), rel=0.01)


def test_flat_eq_adds_no_stage() -> None:
    assert eq_stages(EqParams(), SR) == []
    x = _noise()
    assert np.array_equal(_render(x, _chain(_mod("e", "eq"))), x)


def test_clipper_reports_threshold_and_stays_under_it() -> None:
    # Band-limited input: on full-band material (noise, single-sample spikes) the 4x
    # down-filter rings past the threshold by up to ~2 dB, in the client clipper as much as here.
    x = np.concatenate([_sine(997.0), _sine(150.0, amp=0.3)]) + _sine(4000.0, amp=0.1)
    store = FxStore(1 << 30)
    src = store.add_source(x, SR)
    for oversample, tolerance in ((False, 1.0), (True, 1.05)):
        chain = _chain(_mod("c", "clipper", reduction_db=6.0, knee=0.5, oversample=oversample))
        res = render(store, src, chain)
        t = res.info["c"]["threshold"]
        assert t == pytest.approx(dsp.peak_of(x) * 10 ** (-6 / 20))
        assert dsp.peak_of(res.audio) <= t * tolerance


def test_clipper_below_knee_is_untouched() -> None:
    x = np.full((1, 1000), 0.1, dtype=np.float32)
    x[0, 500] = 0.11
    store = FxStore(1 << 30)
    res = render(store, store.add_source(x, SR), _chain(_mod("c", "clipper", reduction_db=0.0)))
    assert np.array_equal(res.audio, x)
    assert "threshold" not in res.info["c"]


# ----- Parameters and chain validation -----


@pytest.mark.parametrize(
    ("type_", "params"),
    [
        ("gain", {"gain_db": 30.0}),
        ("normalize", {"peak_dbfs": 1.0}),
        ("normalize", {"mode": "lufs"}),
        ("normalize", {"target_lufs": 0.0}),
        ("clipper", {"reduction_db": 13.0}),
        ("fades", {"curve": "exponential"}),
        ("eq", {"low": {"type": "shelf", "q": 3.0}}),
        ("eq", {"hp": {"slope": 18}}),
        ("eq", {"mid": {"type": "shelf"}}),
        ("reverse", {"amount": 1}),
        ("pitch", {"semitones": 25.0}),
        ("pitch", {"cents": -101.0}),
    ],
)
def test_bad_params_are_rejected(type_: str, params: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        _render(_noise(), _chain(_mod("m", type_, **params)))


def test_chain_spec_validation() -> None:
    with pytest.raises(ValidationError):
        ModuleSpec(id="a", type="no_such_effect", version=1)
    with pytest.raises(ValidationError):
        _chain(_mod("a", "gain"), _mod("a", "reverse"))
    with pytest.raises(ValueError, match="unsupported version"):
        _render(_noise(), _chain(ModuleSpec(id="a", type="gain", version=2)))


def test_disabled_modules_are_skipped_without_validation() -> None:
    x = _noise()
    chain = _chain(_mod("g", "gain", enabled=False, gain_db=99.0))
    assert np.array_equal(_render(x, chain), x)


def test_order_matters() -> None:
    x = _noise()
    fade = _mod("f", "fades", fade_in_ms=10, curve="linear")
    a = _render(x, _chain(fade, _mod("r", "reverse")))
    b = _render(x, _chain(_mod("r", "reverse"), fade))
    assert not np.allclose(a, b)
    assert np.allclose(a[:, ::-1], _render(x, _chain(fade)))


def test_region_is_clamped_and_rendered() -> None:
    assert clamp_region(None, 100) == (0, 100)
    assert clamp_region((10, 50), 100) == (10, 50)
    assert clamp_region((99, 99), 100) == (96, 100)
    assert clamp_region((-5, 500), 100) == (0, 100)
    assert clamp_region((5, 6), 3) == (0, 3)
    x = _noise()
    assert np.array_equal(_render(x, _chain(region=(100, 300))), x[:, 100:300])


# ----- Pitch -----


def _peak_hz(x: npt.NDArray[np.float32], sr: int) -> float:
    """The strongest frequency in the middle of channel 0 (zero-padded FFT, 0.1 Hz bins)."""
    seg = x[0, sr // 2 : sr // 2 + sr].astype(np.float64)
    n = sr * 10
    spec = np.abs(np.fft.rfft(seg * np.hanning(seg.size), n))
    return float(np.argmax(spec) * sr / n)


def _harmonics_share(x: npt.NDArray[np.float32], sr: int, f0: float) -> float:
    """Share of the energy within 1% of f0's first five harmonics: 1.0 is a clean shift."""
    seg = x[0, sr // 2 : sr // 2 + sr].astype(np.float64)
    spec = np.abs(np.fft.rfft(seg * np.hanning(seg.size))) ** 2
    freqs = np.fft.rfftfreq(seg.size, 1 / sr)
    on = np.zeros(freqs.size, dtype=bool)
    for k in range(1, 6):
        on |= np.abs(freqs - f0 * k) < f0 * k * 0.01
    return float(spec[on].sum()) / float(spec.sum())


@pytest.mark.parametrize(("semitones", "cents"), [(12, 0), (-12, 0), (7, 0), (-5, 0), (0, 50)])
def test_pitch_shifts_and_keeps_the_length(semitones: float, cents: float) -> None:
    sr = 48_000
    t = np.arange(sr * 2) / sr
    tone = sum((0.3 / k) * np.sin(2 * np.pi * 440 * k * t) for k in range(1, 6))
    x = np.stack([tone, tone]).astype(np.float32)
    out = _render(x, _chain(_mod("p", "pitch", semitones=semitones, cents=cents)), sr=sr)
    want = 440 * 2 ** ((semitones + cents / 100) / 12)
    assert out.shape == x.shape
    assert abs(_peak_hz(out, sr) - want) < 0.5
    assert _harmonics_share(out, sr, want) > 0.98
    np.testing.assert_array_equal(out[0], out[1])  # one set of offsets for both channels


def test_pitch_keeps_clicks_short_and_in_place() -> None:
    sr = 48_000
    rng = np.random.default_rng(1)
    x = np.zeros((1, sr * 2), dtype=np.float32)
    burst = int(0.03 * sr)
    decay = np.exp(-np.arange(burst) / (0.004 * sr))
    for at in (0.3, 0.9, 1.5):
        i = int(at * sr)
        x[0, i : i + burst] += (rng.standard_normal(burst) * decay).astype(np.float32)
    for semitones in (12, -12, 5, -5):
        out = _render(x, _chain(_mod("p", "pitch", semitones=semitones)), sr=sr)
        env = np.convolve(np.abs(out[0]), np.ones(48) / 48, "same")
        for at in (0.3, 0.9, 1.5):
            lo, hi = int((at - 0.06) * sr), int((at + 0.08) * sr)
            seg = env[lo:hi]
            onset_ms = ((lo + int(np.argmax(seg > seg.max() * 0.5))) / sr - at) * 1000
            above_ms = int((seg > seg.max() * 0.1).sum()) / sr * 1000
            assert -2 <= onset_ms <= 12, (semitones, at, onset_ms)
            assert above_ms < 20, (semitones, at, above_ms)  # the input's burst: ~11 ms


def test_pitch_at_zero_is_the_input() -> None:
    x = _noise()
    out = _render(x, _chain(_mod("p", "pitch", semitones=0, cents=0)))
    np.testing.assert_array_equal(out, x)


def test_registry_describes_every_module() -> None:
    for m in MODULES.values():
        d = m.describe()
        assert d["type"] == m.kind
        assert d["params"]["additionalProperties"] is False
        m.params()  # every module has usable defaults


# ----- Stage cache and superseding -----


def test_stage_cache_renders_from_the_change_on() -> None:
    store = FxStore(1 << 30)
    src = store.add_source(_noise(), SR)
    mods = [
        _mod("a", "eq", mid={"gain_db": 3.0}),
        _mod("b", "clipper", reduction_db=4.0),
        _mod("c", "gain", gain_db=2.0),
    ]
    assert render(store, src, _chain(*mods)).rendered_modules == 3
    again = render(store, src, _chain(*mods))
    assert again.rendered_modules == 0
    assert "threshold" in again.info["b"]  # cached stages keep their display info
    mods[2] = _mod("c", "gain", gain_db=-2.0)
    assert render(store, src, _chain(*mods)).rendered_modules == 1
    mods[0] = _mod("a", "eq", mid={"gain_db": -3.0})
    assert render(store, src, _chain(*mods)).rendered_modules == 3
    # Disabling a module changes the keys from there on; the region changes all of them.
    mods[1] = _mod("b", "clipper", enabled=False, reduction_db=4.0)
    assert render(store, src, _chain(*mods)).rendered_modules == 1
    assert render(store, src, _chain(*mods, region=(0, 1000))).rendered_modules == 2


def test_cache_key_ignores_module_ids_but_not_params() -> None:
    store = FxStore(1 << 30)
    src = store.add_source(_noise(), SR)
    render(store, src, _chain(_mod("x", "gain", gain_db=1.0)))
    assert render(store, src, _chain(_mod("y", "gain", gain_db=1.0))).rendered_modules == 0
    assert render(store, src, _chain(_mod("y", "gain", gain_db=1.5))).rendered_modules == 1


def test_eviction_is_lru_over_sources_and_stages() -> None:
    x = _noise(frames=1000)  # 8000 bytes per source or stage
    store = FxStore(30_000)
    a = store.add_source(x, SR)
    b = store.add_source(x, SR)
    render(store, a, _chain(_mod("g", "gain", gain_db=1.0)))
    # b is now the least recently used entry; rendering a again keeps a and its stages.
    store.add_source(x, SR)
    assert store.get_source(b.id) is None
    assert store.get_source(a.id) is not None
    assert store.used_bytes <= 30_000


def test_abandoned_sources_do_not_starve_the_cache() -> None:
    x = _noise(frames=1000)
    store = FxStore(32_000)
    stale = [store.add_source(x, SR) for _ in range(3)]  # never deleted
    active = store.add_source(x, SR)
    chain = _chain(_mod("g", "gain", gain_db=1.0), _mod("r", "reverse"))
    render(store, active, chain)
    assert render(store, active, chain).rendered_modules == 0
    assert sum(store.get_source(s.id) is not None for s in stale) <= 1


def test_rendered_source_is_never_evicted_by_its_own_stages() -> None:
    store = FxStore(20_000)
    src = store.add_source(_noise(frames=1000), SR)
    chain = _chain(*(_mod(f"g{i}", "gain", gain_db=float(i + 1)) for i in range(4)))
    render(store, src, chain)
    assert store.get_source(src.id) is not None
    assert store.used_bytes <= 20_000


def test_stage_bigger_than_budget_is_not_cached() -> None:
    store = FxStore(10_000)
    src = store.add_source(_noise(frames=1000), SR)
    chain = _chain(_mod("g", "gain", gain_db=1.0), _mod("r", "reverse"))
    render(store, src, chain)
    store.budget_bytes = 4_000
    assert render(store, src, _chain(_mod("g", "gain", gain_db=2.0))).rendered_modules == 1


def test_newer_render_supersedes_older() -> None:
    store = FxStore(1 << 30)
    src = store.add_source(_noise(), SR)
    old = store.next_generation(src.id)
    store.next_generation(src.id)
    with pytest.raises(Superseded):
        render(store, src, _chain(_mod("g", "gain", gain_db=1.0)), old)


def test_i16_encoding_keeps_levels_over_full_scale() -> None:
    x = np.array([[0.0, 1.8, -0.9, 0.45]], dtype=np.float32)
    body, s = encode_audio(x, "i16")
    back = np.frombuffer(body, dtype="<i2").astype(np.float64) * s / 32767
    assert s == pytest.approx(1.8)
    assert np.allclose(back, x, atol=s / 32767)
    body32, s32 = encode_audio(x, "f32")
    assert s32 == 1.0 and np.array_equal(np.frombuffer(body32, dtype="<f4"), x[0])


# ----- HTTP -----


def _client(tmp_path: Path, cache_mb: int = 64) -> tuple[TestClient, str]:
    lib = tmp_path / "sfx"
    lib.mkdir()
    wav = lib / "stereo.wav"
    t = np.arange(22050) / 22050
    data = np.stack([0.5 * np.sin(2 * np.pi * 440 * t), 0.25 * np.sin(2 * np.pi * 220 * t)])
    sf.write(wav, data.T, 22050, subtype="FLOAT")
    cfg = Config(
        library=LibraryConfig(roots=[str(lib)]),
        paths=PathsConfig(data_dir=str(tmp_path / "data")),
        studio=StudioConfig(fx_cache_mb=cache_mb),
    )
    store = SfxStore(cfg.db_dir)
    embedder = FakeEmbedder(embedding_dim=16)
    run_indexer(config=cfg, store=store, embedder=embedder)
    return (
        TestClient(
            create_app(config=cfg, store=store, embedder=embedder), client=("127.0.0.1", 50000)
        ),
        compute_file_id(wav),
    )


def _decode(r: Any) -> F32:
    ch, frames = int(r.headers["X-Fx-Channels"]), int(r.headers["X-Fx-Frames"])
    if r.headers["X-Fx-Format"] == "i16":
        ints = np.frombuffer(r.content, dtype="<i2").astype(np.float64)
        return (
            (ints * float(r.headers["X-Fx-Scale"]) / 32767).astype(np.float32).reshape(ch, frames)
        )
    return np.frombuffer(r.content, dtype="<f4").reshape(ch, frames)


def test_api_library_source_and_render(tmp_path: Path) -> None:
    client, fid = _client(tmp_path)
    r = client.post("/api/fx/sources/library", json={"file_id": fid})
    assert r.status_code == 200, r.text
    src = r.json()
    assert (src["channels"], src["frames"], src["sample_rate"]) == (2, 22050, 22050)

    dry = client.post("/api/fx/render", json={"source_id": src["source_id"], "chain": {}})
    assert dry.status_code == 200
    audio = _decode(dry)
    assert audio[0].max() == pytest.approx(0.5, abs=1e-3)
    assert audio[1].max() == pytest.approx(0.25, abs=1e-3)

    chain = {"modules": [{"id": "n", "type": "normalize", "version": 1, "params": {}}]}
    r = client.post(
        "/api/fx/render",
        params={"format": "i16"},
        json={"source_id": src["source_id"], "chain": chain},
    )
    assert r.status_code == 200
    assert len(r.content) == 2 * 2 * 22050
    assert dsp.peak_of(_decode(r)) == pytest.approx(10 ** (-1 / 20), rel=1e-3)
    assert r.headers["X-Fx-Rendered-Modules"] == "1"
    assert set(json.loads(r.headers["X-Fx-Info"])) == {"n"}  # normalize reports its scale

    assert client.post("/api/fx/sources/library", json={"file_id": "nope"}).status_code == 404


def test_api_upload_errors_and_delete(tmp_path: Path) -> None:
    client, _ = _client(tmp_path, cache_mb=64)
    x = _noise(channels=2, frames=1000)
    r = client.post(
        "/api/fx/sources/upload",
        params={"channels": 2, "sample_rate": 44100},
        content=x.astype("<f4").tobytes(),
    )
    assert r.status_code == 200, r.text
    sid = r.json()["source_id"]
    assert r.json()["frames"] == 1000

    chain = {
        "modules": [
            {"id": "c", "type": "clipper", "version": 1, "params": {"reduction_db": 3}},
            {"id": "r", "type": "reverse", "version": 1},
        ],
        "region": [100, 900],
    }
    r = client.post("/api/fx/render", json={"source_id": sid, "chain": chain})
    assert r.status_code == 200
    assert int(r.headers["X-Fx-Frames"]) == 800
    assert "threshold" in json.loads(r.headers["X-Fx-Info"])["c"]

    bad = {"modules": [{"id": "g", "type": "gain", "version": 1, "params": {"gain_db": 99}}]}
    assert client.post("/api/fx/render", json={"source_id": sid, "chain": bad}).status_code == 422
    unknown = {"modules": [{"id": "g", "type": "flanger", "version": 1}]}
    assert (
        client.post("/api/fx/render", json={"source_id": sid, "chain": unknown}).status_code == 422
    )

    odd = client.post(
        "/api/fx/sources/upload", params={"channels": 2, "sample_rate": 44100}, content=b"\0" * 12
    )
    assert odd.status_code == 400
    nan = np.full((1, 4), np.nan, dtype="<f4").tobytes()
    r = client.post(
        "/api/fx/sources/upload", params={"channels": 1, "sample_rate": 44100}, content=nan
    )
    assert r.status_code == 400

    assert client.delete(f"/api/fx/sources/{sid}").json() == {"removed": True}
    r = client.post("/api/fx/render", json={"source_id": sid, "chain": {}})
    assert r.status_code == 404


def test_api_modules_and_cors_headers(tmp_path: Path) -> None:
    client, _ = _client(tmp_path)
    mods = client.get("/api/fx/modules").json()["modules"]
    assert {m["type"] for m in mods} == set(MODULES)
    gain = next(m for m in mods if m["type"] == "gain")
    assert gain["params"]["properties"]["gain_db"]["unit"] == "dB"
    # Cross-origin pages may read but never post: the dev server reaches the API by its proxy.
    r = client.options(
        "/api/fx/render",
        headers={"Origin": "http://localhost:3000", "Access-Control-Request-Method": "POST"},
    )
    assert r.status_code == 400
    x = _noise(channels=1, frames=10)
    up = client.post(
        "/api/fx/sources/upload",
        params={"channels": 1, "sample_rate": 48000},
        content=x.astype("<f4").tobytes(),
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    assert up.status_code == 200
    r = client.post(
        "/api/fx/render",
        json={"source_id": up.json()["source_id"], "chain": {}},
        headers={"Origin": "http://127.0.0.1:8765"},
    )
    assert "X-Fx-Info" in r.headers.get("access-control-expose-headers", "")


def test_gain_and_normalize_report_their_scale() -> None:
    store = FxStore(1 << 30)
    x = _noise()
    src = store.add_source(x, SR)
    chain = _chain(
        _mod("c", "clipper", reduction_db=6.0, oversample=False),  # peak just under it
        _mod("g", "gain", gain_db=6.0),
        _mod("n", "normalize", peak_dbfs=-1.0),
    )
    res = render(store, src, chain)
    assert res.info["g"]["scale"] == pytest.approx(10 ** (6 / 20))
    clipped_peak = res.info["c"]["threshold"] * res.info["g"]["scale"]
    assert res.info["n"]["scale"] == pytest.approx(10 ** (-1 / 20) / clipped_peak, rel=1e-3)
    flat = render(store, src, _chain(_mod("g", "gain", gain_db=0.0)))
    assert flat.info["g"]["scale"] == 1.0


def test_api_file_source_is_decoded_by_ffmpeg(tmp_path: Path) -> None:
    client, _ = _client(tmp_path)
    t = np.arange(8000) / 16000
    stereo = np.stack([0.5 * np.sin(2 * np.pi * 300 * t), 0.2 * np.sin(2 * np.pi * 600 * t)])
    wav = tmp_path / "drop.wav"
    sf.write(wav, stereo.T, 16000, subtype="PCM_24")
    aiff = tmp_path / "drop.aiff"
    sf.write(aiff, stereo.T, 16000, subtype="PCM_16", format="AIFF")
    for path in (wav, aiff):
        r = client.post(
            "/api/fx/sources/file", params={"name": path.name}, content=path.read_bytes()
        )
        assert r.status_code == 200, r.text
        assert (r.json()["channels"], r.json()["frames"], r.json()["sample_rate"]) == (
            2,
            8000,
            16000,
        )
        dry = client.post("/api/fx/render", json={"source_id": r.json()["source_id"], "chain": {}})
        audio = _decode(dry)
        assert float(audio[0].max()) == pytest.approx(0.5, abs=1e-3)
        assert float(audio[1].max()) == pytest.approx(0.2, abs=1e-3)

    # What each file was stored as, and what "Source" becomes per export format.
    def stored(path: Path) -> dict[str, Any]:
        r = client.post(
            "/api/fx/sources/file", params={"name": path.name}, content=path.read_bytes()
        )
        return dict(r.json()["stored_as"])

    s24 = stored(wav)
    assert (s24["kind"], s24["sample_rate"], s24["bit_depth"]) == ("WAV", 16000, 24)
    assert s24["float"] is False
    assert s24["outputs"]["flac"] == {"bit_depth": 24, "sample_rate": 16000}
    assert s24["outputs"]["mp3"] == {"bit_depth": None, "sample_rate": 16000}
    assert (stored(aiff)["kind"], stored(aiff)["outputs"]["wav"]["bit_depth"]) == ("AIFF", 16)
    flt = tmp_path / "float.wav"
    sf.write(flt, stereo.T, 44100, subtype="FLOAT")
    f32 = stored(flt)
    assert (f32["bit_depth"], f32["float"]) == (32, True)
    assert f32["outputs"]["wav"]["bit_depth"] == 32 and f32["outputs"]["flac"]["bit_depth"] == 24
    assert f32["outputs"]["opus"]["sample_rate"] == 48000  # Opus has no 44.1 kHz
    ogg = tmp_path / "lossy.ogg"
    sf.write(ogg, stereo.T, 16000, format="OGG", subtype="VORBIS")
    lossy = stored(ogg)
    assert (lossy["kind"], lossy["bit_depth"]) == ("OGG", None)
    assert lossy["outputs"]["wav"]["bit_depth"] == 24  # no depth to keep: the default

    junk = client.post("/api/fx/sources/file", params={"name": "x.wav"}, content=b"not audio" * 50)
    assert junk.status_code == 422
    assert (
        client.post("/api/fx/sources/file", params={"name": "x.wav"}, content=b"").status_code
        == 400
    )
    # An odd name is never used as a path; the file still decodes.
    odd = client.post(
        "/api/fx/sources/file", params={"name": "../../evil.w@v"}, content=wav.read_bytes()
    )
    assert odd.status_code == 200


def test_utility_polarity_swap_and_width() -> None:
    x = _noise(channels=2)
    left, right = x[0], x[1]
    assert np.array_equal(_render(x, _chain(_mod("u", "utility"))), x)
    y = _render(x, _chain(_mod("u", "utility", invert_left=True, invert_right=True)))
    assert np.array_equal(y, -x)
    y = _render(x, _chain(_mod("u", "utility", swap=True)))
    assert np.array_equal(y[0], right) and np.array_equal(y[1], left)
    mono = _render(x, _chain(_mod("u", "utility", width_pct=0.0)))
    assert np.allclose(mono[0], (left + right) / 2, atol=1e-7)
    assert np.array_equal(mono[0], mono[1])
    wide = _render(x, _chain(_mod("u", "utility", width_pct=200.0)))
    assert np.allclose(wide[0] - wide[1], 2 * (left - right), atol=1e-6)
    # Mono files: "left" is the channel; the stereo-only settings do nothing.
    m = _noise(channels=1)
    assert np.array_equal(_render(m, _chain(_mod("u", "utility", invert_left=True))), -m)
    assert np.array_equal(_render(m, _chain(_mod("u", "utility", swap=True, width_pct=0.0))), m)


def test_output_gain_applies_after_every_module() -> None:
    x = _noise()
    store = FxStore(1 << 30)
    src = store.add_source(x, SR)
    chain = ChainSpec(modules=[_mod("n", "normalize", peak_dbfs=-6.0)], output_gain_db=3.0)
    res = render(store, src, chain)
    assert dsp.peak_of(res.audio) == pytest.approx(10 ** (-3 / 20), rel=1e-5)
    # The fader is not a stage: changing it renders no module again.
    again = render(store, src, chain.model_copy(update={"output_gain_db": -2.0}))
    assert again.rendered_modules == 0
    assert dsp.peak_of(again.audio) == pytest.approx(10 ** (-8 / 20), rel=1e-5)
    with pytest.raises(ValidationError):
        ChainSpec(output_gain_db=6.5)
    with pytest.raises(ValidationError):
        ChainSpec(output_gain_db=-90.5)


def test_output_gain_floor_is_silence() -> None:
    store = FxStore(1 << 30)
    src = store.add_source(_noise(), SR)
    res = render(store, src, ChainSpec(output_gain_db=-90.0))
    assert dsp.peak_of(res.audio) == 0.0
    top = render(store, src, ChainSpec(output_gain_db=6.0))
    assert dsp.peak_of(top.audio) == pytest.approx(dsp.peak_of(_noise()) * 10 ** (6 / 20), rel=1e-5)


def test_e2e_registry_snapshot_is_current() -> None:
    from featherfoley.fx.snapshot import snapshot_text

    path = Path(__file__).parent.parent / "web" / "e2e" / "fxModules.json"
    assert path.read_text(encoding="utf-8") == snapshot_text(), (
        "web/e2e/fxModules.json is stale: "
        "uv run python -m featherfoley.fx.snapshot web/e2e/fxModules.json"
    )


def test_delta_modules_keep_the_length() -> None:
    # The Studio's delta is the module's input minus its output, sample by sample.
    for m in MODULES.values():
        if m.delta:
            assert not m.changes_length, m.kind


def test_every_module_reports_its_level_in_and_out() -> None:
    x = _noise()
    store = FxStore(1 << 30)
    res = render(
        store,
        store.add_source(x, SR),
        _chain(_mod("g", "gain", gain_db=6.0), _mod("r", "reverse")),
    )
    g = res.info["g"]
    assert g["in_peak"] == pytest.approx(dsp.peak_of(x))
    assert g["out_peak"] == pytest.approx(dsp.peak_of(x) * 10 ** (6 / 20), rel=1e-5)
    assert res.info["r"]["in_peak"] == pytest.approx(g["out_peak"])


def test_utility_reports_stereo_correlation_and_width() -> None:
    rng = np.random.default_rng(3)
    left = rng.standard_normal(SR).astype(np.float32) * 0.1
    right = (0.5 * left + 0.5 * rng.standard_normal(SR).astype(np.float32) * 0.1).astype(np.float32)
    x = np.stack([left, right])
    store = FxStore(1 << 30)
    src = store.add_source(x, SR)
    info = render(store, src, _chain(_mod("u", "utility", width_pct=0.0))).info["u"]
    assert 0.3 < info["correlation_in"] < 0.9
    assert info["correlation_out"] == pytest.approx(1.0, abs=1e-6)  # mono
    assert info["side_mid_out"] == pytest.approx(0.0, abs=1e-6)
    mono = store.add_source(x[:1], SR)
    assert "correlation_in" not in render(store, mono, _chain(_mod("u", "utility"))).info["u"]


def test_every_parameter_has_a_tooltip() -> None:
    for m in MODULES.values():
        if m.kind == "eq":
            continue  # the EQ's bands are a hand-built card
        for key, prop in m.params.model_json_schema()["properties"].items():
            assert prop.get("description"), f"{m.kind}.{key} has no description"


def test_stop_after_renders_through_one_module_from_the_cache() -> None:
    x = _noise()
    store = FxStore(1 << 30)
    src = store.add_source(x, SR)
    mods = [_mod("g", "gain", gain_db=6.0), _mod("r", "reverse"), _mod("n", "normalize")]
    full = render(store, src, ChainSpec(modules=mods, output_gain_db=-3.0))
    stage = render(store, src, ChainSpec(modules=mods, output_gain_db=-3.0, stop_after="g"))
    assert stage.rendered_modules == 0  # its stage was cached by the full render
    assert np.allclose(stage.audio, x.astype(np.float64) * 10 ** (6 / 20), atol=1e-6)
    assert set(stage.info) == {"g"}
    after_reverse = render(store, src, ChainSpec(modules=mods, stop_after="r"))
    assert np.array_equal(after_reverse.audio, stage.audio[:, ::-1])
    assert not np.array_equal(full.audio, after_reverse.audio)
    # A bypassed module's output is its input.
    mods[1] = _mod("r", "reverse", enabled=False)
    assert np.array_equal(
        render(store, src, ChainSpec(modules=mods, stop_after="r")).audio, stage.audio
    )
    with pytest.raises(ValidationError):
        ChainSpec(modules=mods, stop_after="nope")


def test_every_module_has_a_known_category() -> None:
    from featherfoley.fx.modules import CATEGORIES, describe_registry

    reg = describe_registry()
    assert reg["categories"] == list(CATEGORIES)
    assert {m["category"] for m in reg["modules"]} <= set(CATEGORIES)


def test_presets_are_whole_valid_and_distinct() -> None:
    from featherfoley.fx.modules import describe_registry

    with_presets = set()
    for m in describe_registry()["modules"]:
        mod = MODULES[m["type"]]
        names = [p["name"] for p in m["presets"]]
        assert len(set(names)) == len(names)
        sent = [json.dumps(p["params"], sort_keys=True) for p in m["presets"]]
        assert len(set(sent)) == len(sent), f"{m['type']}: two presets with the same settings"
        for p in m["presets"]:
            # Every parameter is sent, so picking one sets the whole module.
            assert set(p["params"]) == set(m["params"]["properties"])
            assert mod.params.model_validate(p["params"]).model_dump(mode="json") == p["params"]
        if names:
            with_presets.add(m["type"])
    assert {"compressor", "gate", "de_esser", "limiter", "eq"} <= with_presets


def test_preset_left_out_params_take_defaults() -> None:
    from featherfoley.fx.moduledef import Preset

    comp = MODULES["compressor"]
    full = comp.preset_params(Preset("x", {"ratio": 2.0}))
    assert full["ratio"] == 2.0
    assert full["threshold_db"] == comp.params().threshold_db


def test_out_of_range_preset_fails_at_definition() -> None:
    import dataclasses

    from featherfoley.fx.moduledef import Preset

    gate = MODULES["gate"]
    with pytest.raises(ValidationError):
        dataclasses.replace(gate, presets=(Preset("Too far", {"range_db": 500.0}),))
    with pytest.raises(ValueError, match="duplicate"):
        dataclasses.replace(gate, presets=(Preset("A"), Preset("A")))


def test_eq_presets_keep_band_defaults() -> None:
    eq = MODULES["eq"]
    by_name = {p.name: eq.preset_params(p) for p in eq.presets}
    rumble = by_name["De-Rumble"]
    assert rumble["hp"] == {"on": True, "freq_hz": 110.0, "slope": 24}
    # The low band keeps the EQ's own corner and Q, not the band model's class defaults.
    assert rumble["low"]["freq_hz"] == EqParams().low.freq_hz
    assert rumble["low"]["q"] == EqParams().low.q
    assert rumble["low"]["gain_db"] == -3.0


def test_api_source_silence_is_found_and_unknown_source_is_404(tmp_path: Path) -> None:
    client, _ = _client(tmp_path)
    sr = 48000
    tone = 0.5 * np.sin(2 * np.pi * 440 * np.arange(sr) / sr)
    body = np.concatenate([np.zeros(sr), tone, np.zeros(sr)]).astype("<f4").tobytes()
    r = client.post(f"/api/fx/sources/upload?channels=1&sample_rate={sr}", content=body)
    assert r.status_code == 200, r.text
    sid = r.json()["source_id"]
    found = client.post(f"/api/fx/sources/{sid}/silence")
    assert found.status_code == 200
    out = found.json()
    assert out["frames"] == 3 * sr
    assert out["start_frame"] == pytest.approx(sr - 288, abs=2)  # a 6 ms pad before the onset
    assert out["end_frame"] == pytest.approx(2 * sr + 288, abs=2)
    assert client.post("/api/fx/sources/nope/silence").status_code == 404


def test_mix_is_declared_with_its_parameter() -> None:
    from featherfoley.fx.moduledef import MixParams

    mixed = {k for k, m in MODULES.items() if m.mix}
    assert mixed == {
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
    }
    for m in MODULES.values():
        assert m.mix == issubclass(m.params, MixParams), m.kind
        assert not (m.mix and m.changes_length), m.kind


def test_mix_delays_the_dry_sound_by_the_module_latency() -> None:
    dry = np.zeros((1, 10), dtype=np.float32)
    dry[0, 2] = 1.0
    wet = np.zeros((1, 10), dtype=np.float32)
    wet[0, 5] = 1.0  # the same impulse, 3 frames late
    out = dsp.mix_dry_wet(dry, wet, 0.5, latency_frames=3)
    assert out.shape == wet.shape
    assert out[0, 5] == pytest.approx(1.0)
    assert np.count_nonzero(out) == 1
    assert dsp.mix_dry_wet(dry, wet, 1.0) is wet


def test_level_change_is_rms_over_the_non_silent_parts() -> None:
    x = _sine(440, SR, 0.5).repeat(2, axis=0)
    # Half a second of silence after the tone: it must not water the number down.
    x = np.concatenate([x, np.zeros((2, SR // 2), dtype=np.float32)], axis=1)
    quieter = (x * 0.5).astype(np.float32)
    assert dsp.level_change_db(x, quieter, SR) == pytest.approx(-6.02, abs=0.01)
    # Noise added only where the input was silent does not count.
    noisy = quieter.copy()
    noisy[:, SR + 2400 :] = 0.01
    assert dsp.level_change_db(x, noisy, SR) == pytest.approx(-6.02, abs=0.05)
    silent = np.zeros_like(x)
    assert dsp.level_change_db(silent, x, SR) is None
    assert dsp.level_change_db(x, silent, SR) < -200


def test_only_modules_with_a_mix_report_the_level_change() -> None:
    x = _noise()
    store = FxStore(1 << 30)
    res = render(
        store,
        store.add_source(x, SR),
        _chain(_mod("g", "gain", gain_db=-6.0), _mod("c", "clipper", reduction_db=6.0)),
    )
    assert "level_change_db" not in res.info["g"]
    c = res.info["c"]
    expected = 20 * math.log10(c["out_peak"] / c["in_peak"])
    assert c["level_change_db"] < 0 and c["level_change_db"] > expected - 0.01


def test_run_module_lines_the_dry_sound_up_with_a_lagging_module() -> None:
    from featherfoley.fx.chain import PreparedModule, run_module
    from featherfoley.fx.moduledef import MixParams, ModuleDef, Processed

    def late(x: F32, sr: int, p: MixParams) -> Processed:
        out = np.zeros_like(x)
        out[:, 3:] = x[:, :-3]
        return Processed(out, latency_frames=3)

    d = ModuleDef("late", 1, "Late", "", MixParams, late, category="Tone", mix=True)
    x = np.zeros((2, 16), dtype=np.float32)
    x[:, 4] = 1.0
    out, info = run_module(PreparedModule(_mod("l", "eq"), d, MixParams(mix_pct=50)), x, SR)
    assert out.shape == x.shape
    assert np.allclose(out[:, 7], 1.0) and np.count_nonzero(out) == 2
    assert info["level_change_db"] == pytest.approx(0.0, abs=1e-6)


def test_the_output_gain_follows_the_mix() -> None:
    from featherfoley.fx.chain import PreparedModule, run_module
    from featherfoley.fx.moduledef import MixParams, ModuleDef, Processed

    def silence(x: F32, sr: int, p: MixParams) -> Processed:
        return Processed(np.zeros_like(x))

    d = ModuleDef("mute", 1, "Mute", "", MixParams, silence, category="Tone", mix=True)
    x = np.full((2, 4800), 0.25, dtype=np.float32)
    params = MixParams(mix_pct=50, output_gain_db=6.0)
    out, info = run_module(PreparedModule(_mod("m", "eq"), d, params), x, SR)
    # Half of the dry sound (the wet one is silent), then 6 dB up: the gain reaches both.
    factor = 0.5 * 10 ** (6 / 20)
    assert np.allclose(out, 0.25 * factor)
    assert info["out_peak"] == pytest.approx(0.25 * factor)
    assert info["level_change_db"] == pytest.approx(20 * math.log10(factor), abs=1e-3)


def test_a_module_cannot_declare_mix_without_its_parameter() -> None:
    from featherfoley.fx.moduledef import ModuleDef

    with pytest.raises(ValueError, match="mix"):
        ModuleDef(
            "x", 1, "X", "", MODULES["gain"].params, MODULES["gain"].process, "Level", mix=True
        )


def test_cached_stage_rekeys_info_to_new_module_ids() -> None:
    x = _noise()
    store = FxStore(1 << 30)
    src = store.add_source(x, SR)
    first = render(
        store,
        src,
        _chain(_mod("a", "gain", gain_db=3.0), _mod("b", "clipper", reduction_db=6.0)),
    )
    second = render(
        store,
        src,
        _chain(_mod("x", "gain", gain_db=3.0), _mod("y", "clipper", reduction_db=6.0)),
    )
    assert second.rendered_modules == 0
    assert set(second.info) == {"x", "y"}
    assert second.info["x"] == first.info["a"]
    assert second.info["y"] == first.info["b"]


def test_short_sound_pitch_shift_up_does_not_zero_pad() -> None:
    from featherfoley.fx.pitch import shift

    n = int(SR * 0.1)  # 100 ms; resampled at +12 st is 50 ms (< 80 ms default 2*frame)
    t = np.arange(n, dtype=np.float32) / SR
    x = (0.5 * np.sin(2 * np.pi * 440.0 * t))[None, :].astype(np.float32)
    y = shift(x, SR, 12.0)
    assert y.shape == x.shape
    # The tail half must still contain signal instead of zero-padding.
    assert float(np.max(np.abs(y[:, n // 2 :]))) > 0.1


def test_chained_gain_overflow_raises_render_error() -> None:
    from featherfoley.fx.chain import RenderError

    x = np.full((1, 64), 0.5, dtype=np.float32)
    store = FxStore(1 << 30)
    src = store.add_source(x, SR)
    mods = [_mod(f"g{i}", "gain", gain_db=24.0) for i in range(40)]
    with pytest.raises(RenderError, match="overflow"):
        render(store, src, ChainSpec(modules=mods))
