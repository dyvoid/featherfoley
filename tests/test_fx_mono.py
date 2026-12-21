"""The output's mono downmix (ADR 0039): a setting of the chain's output, after the fader."""

# ruff: noqa: F811  (test arguments named after the imported fixtures)

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt
import pytest
import soundfile as sf
from featherfoley.fx import dsp
from featherfoley.fx.chain import MONO_CANCEL_WARN_DB, ChainSpec, ModuleSpec, render
from featherfoley.fx.modules import describe_registry
from featherfoley.fx.store import FxStore
from pydantic import ValidationError

# The server tests' library, server and CLI fixtures, shared: pytest finds them by name here.
from .test_cli_server import library, run, server  # noqa: F401

SR = 48000
F32 = npt.NDArray[np.float32]


def _stereo(left: F32, right: F32) -> F32:
    return np.stack([left, right]).astype(np.float32)


def _noise(frames: int = 9600, seed: int = 0) -> F32:
    rng = np.random.default_rng(seed)
    return (rng.standard_normal(frames) * 0.2).astype(np.float32)


def _render(audio: F32, **chain: Any) -> Any:
    store = FxStore(1 << 30)
    return render(store, store.add_source(audio, SR), ChainSpec(**chain))


def test_mono_modes_fold_to_one_channel() -> None:
    left, right = _noise(seed=1), _noise(seed=2)
    x = _stereo(left, right)
    assert _render(x).audio.shape == (2, x.shape[1])
    mixed = _render(x, mono="mix").audio
    assert mixed.shape == (1, x.shape[1])
    np.testing.assert_allclose(mixed[0], (left + right) / 2, atol=1e-6)
    np.testing.assert_array_equal(_render(x, mono="left").audio[0], left)
    np.testing.assert_array_equal(_render(x, mono="right").audio[0], right)
    with pytest.raises(ValidationError):
        ChainSpec.model_validate({"mono": "sum"})


def test_a_mono_source_is_left_as_it_is() -> None:
    x = _noise()[None, :]
    for mode in ("mix", "left", "right"):
        res = _render(x, mono=mode)
        np.testing.assert_array_equal(res.audio, x)
        assert res.output_info is None and res.warnings == []


def test_mono_comes_after_the_fader_and_not_in_a_module_view() -> None:
    left = _noise(seed=3)
    x = _stereo(left, left)
    mods = [ModuleSpec(id="g", type="gain", version=1, params={"gain_db": -6.0})]
    res = _render(x, modules=mods, output_gain_db=-6.0, mono="mix")
    assert res.audio.shape[0] == 1
    assert dsp.peak_of(res.audio) == pytest.approx(dsp.peak_of(x) * 10 ** (-12 / 20), rel=1e-5)
    # The module view renders through a module, without the output stage: the channels stay.
    view = _render(x, modules=mods, mono="mix", stop_after="g")
    assert view.audio.shape[0] == 2


def test_out_of_phase_content_is_flagged_and_related_content_is_not() -> None:
    a = _noise(seed=4)
    same = _render(_stereo(a, a), mono="mix")
    assert same.output_info == {"mono_loss_db": pytest.approx(0.0, abs=1e-6), "mono_cancels": 0.0}
    # Unrelated channels lose about 3 dB: normal for a wide sound, not cancellation.
    wide = _render(_stereo(a, _noise(seed=5)), mono="mix")
    assert wide.output_info is not None
    assert wide.output_info["mono_loss_db"] == pytest.approx(-3.0, abs=0.3)
    assert wide.output_info["mono_cancels"] == 0.0 and wide.warnings == []
    # Mostly opposite channels cancel.
    b = 0.3 * _noise(seed=6)
    flipped = _render(_stereo(a + b, -a + b), mono="mix")
    assert flipped.output_info is not None
    assert flipped.output_info["mono_loss_db"] < -MONO_CANCEL_WARN_DB
    assert flipped.output_info["mono_cancels"] == 1.0
    assert "out-of-phase" in flipped.warnings[0]
    # One channel only is not a mix: nothing to cancel.
    assert _render(_stereo(a, -a), mono="left").output_info is None


def test_silence_reports_no_loss() -> None:
    x = np.zeros((2, 4800), dtype=np.float32)
    res = _render(x, mono="mix")
    assert res.output_info == {"mono_loss_db": 0.0, "mono_cancels": 0.0}


def test_the_registry_serves_the_modes() -> None:
    modes = describe_registry()["mono_modes"]
    assert [m["value"] for m in modes] == ["off", "mix", "left", "right"]
    assert all(m["label"] and m["description"] for m in modes)


def test_fx_render_writes_mono_and_warns_on_cancellation(run: Any, tmp_path: Path) -> None:
    a = _noise(SR // 2, seed=7)
    src = tmp_path / "phase.wav"
    sf.write(str(src), np.stack([a, -a], axis=1), SR, subtype="FLOAT")
    chain = tmp_path / "mono.json"
    chain.write_text(json.dumps({"version": 1, "modules": [], "mono": "mix"}), encoding="utf-8")
    out = tmp_path / "mono.wav"
    res = run("fx", "render", str(chain), str(src), "-o", str(out))
    assert res.exit_code == 0, res.output
    body = json.loads(res.stdout)
    assert sf.info(str(out)).channels == 1
    assert any("out-of-phase" in w for w in body["warnings"])
