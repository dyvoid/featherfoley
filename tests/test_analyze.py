"""`analyze`: the measurements in `backend/analysis.py` and the command around them."""

# ruff: noqa: F811  (test arguments named after the imported fixtures)

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import soundfile as sf
from featherfoley import analysis
from featherfoley.scan import compute_file_id

# The server tests' library and CLI fixtures, shared: pytest finds them by name here.
from .test_cli_server import library, run  # noqa: F401

SR = 48000


def _sine(freq: float, seconds: float, amp: float, sr: int = SR) -> np.ndarray:
    t = np.arange(round(seconds * sr)) / sr
    return (amp * np.sin(2 * np.pi * freq * t)).astype(np.float32)


def _ok(res: Any) -> Any:
    assert res.exit_code == 0, res.output
    return json.loads(res.stdout)


def _one(res: Any) -> Any:
    """The one sound's entry of an `analyze` result."""
    out = _ok(res)
    assert out["count"] == 1 and out["sounds"][0]["error"] is None
    return out["sounds"][0]


# --- Measurements -------------------------------------------------------------------------------


def test_a_1k_sine_measures_as_the_standards_say() -> None:
    # BS.1770: a 1 kHz sine of a given RMS in one channel reads that RMS in LUFS.
    tone = _sine(1000.0, 10.0, 10 ** (-15 / 20))[None]
    lv, ld = analysis.levels(tone, SR), analysis.loudness(tone, SR)
    assert lv.peak_dbfs == pytest.approx(-15.0, abs=0.01)
    assert lv.rms_dbfs == pytest.approx(-18.01, abs=0.01)
    assert lv.crest_factor_db == pytest.approx(3.01, abs=0.01)
    assert ld.integrated_lufs == pytest.approx(-18.0, abs=0.05)
    assert ld.short_term_max_lufs == pytest.approx(-18.0, abs=0.05)
    assert ld.loudness_range_lu == pytest.approx(0.0, abs=0.1)


def test_true_peak_finds_the_level_between_samples() -> None:
    n = np.arange(SR)
    # A quarter-rate sine sampled at 45 degrees: every sample is at 0.707 of the real peak.
    x = np.sin(2 * np.pi * (SR / 4) * n / SR + np.pi / 4).astype(np.float32)[None]
    lv = analysis.levels(x, SR)
    assert lv.peak_dbfs == pytest.approx(-3.01, abs=0.01)
    assert lv.true_peak_dbtp == pytest.approx(0.0, abs=0.5)


def test_clipping_counts_runs_at_full_scale_only() -> None:
    x = np.zeros((1, 1000), dtype=np.float32)
    x[0, 10] = 1.0  # one normalized peak: not clipping
    x[0, 100:105] = 1.0  # a flattened top of five samples
    x[0, 200:203] = -1.0
    assert analysis.levels(x, SR).clipped_samples == 8


def test_loudness_range_follows_the_level_changes() -> None:
    quiet, loud = _sine(1000.0, 10.0, 0.05), _sine(1000.0, 10.0, 0.5)
    ld = analysis.loudness(np.concatenate([quiet, loud])[None], SR)
    assert ld.loudness_range_lu == pytest.approx(20.0, abs=1.5)


def test_silence_at_the_ends_and_the_noise_floor() -> None:
    rng = np.random.default_rng(1)
    noise = (rng.standard_normal(SR * 2) * 10 ** (-75 / 20)).astype(np.float32)
    x = noise.copy()
    x[SR // 2 : SR] += _sine(440.0, 0.5, 0.5)
    si = analysis.silence(x[None], SR)
    assert si.silent is False
    assert si.leading_silence_s == pytest.approx(0.5, abs=0.01)
    assert si.trailing_silence_s == pytest.approx(1.0, abs=0.01)
    assert si.noise_floor_dbfs == pytest.approx(-75.0, abs=1.5)
    digital = analysis.silence(np.zeros((2, SR), dtype=np.float32), SR)
    assert digital.silent is True and digital.noise_floor_dbfs is None


def test_stereo_alike_unrelated_and_out_of_phase() -> None:
    rng = np.random.default_rng(2)
    a = (rng.standard_normal(SR) * 0.1).astype(np.float32)
    b = (rng.standard_normal(SR) * 0.1).astype(np.float32)
    same = analysis.stereo(np.stack([a, a]))
    assert same is not None and same.identical_channels and same.correlation == 1.0
    assert same.mono_level_change_db == pytest.approx(0.0, abs=0.01)
    apart = analysis.stereo(np.stack([a, b]))
    assert apart is not None and abs(apart.correlation or 1) < 0.05
    assert apart.mono_level_change_db == pytest.approx(-3.0, abs=0.2)
    flipped = analysis.stereo(np.stack([a, -a]))
    assert flipped is not None and flipped.correlation == -1.0
    assert flipped.mono_level_change_db < -60
    louder_left = analysis.stereo(np.stack([a, a * 0.5]))
    assert louder_left is not None and louder_left.balance_db == pytest.approx(6.02, abs=0.01)
    assert analysis.stereo(a[None]) is None


def test_spectrum_puts_a_tone_in_its_band() -> None:
    sp = analysis.spectrum(_sine(1000.0, 2.0, 0.5)[None], SR)
    assert sp.centroid_hz == pytest.approx(1000.0, rel=0.02)
    assert sp.flatness is not None and sp.flatness < 0.01
    bands = {b.name: b.level_db for b in sp.bands}
    assert bands["mid"] == pytest.approx(0.0, abs=0.1)
    assert bands["bass"] < -30
    noise = np.random.default_rng(3).standard_normal(SR * 2).astype(np.float32)[None] * 0.1
    flat = analysis.spectrum(noise, SR)
    assert flat.flatness is not None and flat.flatness > 0.5
    # Bands above Nyquist are left out.
    low_rate = analysis.spectrum(_sine(1000.0, 1.0, 0.5, sr=16000)[None], 16000)
    assert {b.name for b in low_rate.bands} == {
        "infrasonic",
        "sub",
        "bass",
        "low_mid",
        "mid",
        "high_mid",
        "presence",
        "brilliance",
    }


def test_onsets_find_each_hit() -> None:
    x = np.zeros(SR * 3, dtype=np.float32)
    hits = [0.3, 0.8, 1.3, 1.8, 2.3]
    for i, t in enumerate(hits):
        burst = np.random.default_rng(i).uniform(-0.5, 0.5, 2000).astype(np.float32)
        x[round(t * SR) : round(t * SR) + 2000] = burst
    on = analysis.onsets(x[None], SR)
    assert on.count == len(hits)
    assert on.times_s == pytest.approx(hits, abs=0.03)
    assert analysis.onsets(np.zeros((1, SR), dtype=np.float32), SR).count == 0


@pytest.mark.parametrize(("hz", "note"), [(110.0, "A2"), (440.0, "A4"), (261.63, "C4")])
def test_pitch_names_the_note(hz: float, note: str) -> None:
    p = analysis.pitch(_sine(hz, 1.0, 0.5)[None], SR)
    assert p.pitch_hz == pytest.approx(hz, rel=0.005)
    assert p.note == note and p.pitched_share > 0.9


def test_noise_has_no_pitch() -> None:
    noise = np.random.default_rng(4).standard_normal(SR).astype(np.float32)[None] * 0.1
    p = analysis.pitch(noise, SR)
    assert p.pitch_hz is None and p.pitched_share < analysis.MIN_PITCHED_SHARE


def test_envelope_of_a_hit_a_swell_and_a_sustain() -> None:
    # A hit: instant rise at 0.2 s, then an exponential decay of 60 dB per second.
    x = np.zeros(SR * 2, dtype=np.float32)
    t = np.arange(SR * 2 - SR // 5) / SR
    x[SR // 5 :] = _sine(1000.0, t.size / SR, 0.8)[: t.size] * (10 ** (-60 * t / 20))
    hit = analysis.envelope(x[None], SR)
    assert hit.time_to_peak_s == pytest.approx(0.2, abs=0.006)
    assert hit.attack_s is not None and hit.attack_s <= 0.006  # the window's shortest reading
    assert hit.tail_s == pytest.approx(0.5, abs=0.01) and hit.tail_cut is False  # 30 dB at 60/s

    # A swell: a linear rise over 1 s, then a hold: attack from 10% to 90% is 0.8 s.
    ramp = np.concatenate([np.linspace(0, 1, SR), np.ones(SR // 2)])
    swell = analysis.envelope((_sine(1000.0, 1.5, 0.5) * ramp).astype(np.float32)[None], SR)
    assert swell.attack_s == pytest.approx(0.8, abs=0.01)
    assert swell.tail_cut is True  # still loud at the end: the tail is a minimum
    assert swell.tail_s is not None and swell.tail_s < 0.6

    # Several channels: the level of either counts; silence measures nothing.
    stereo = np.stack([np.zeros(SR // 2, dtype=np.float32), x[: SR // 2]])
    assert analysis.envelope(stereo, SR).time_to_peak_s == hit.time_to_peak_s
    quiet = analysis.envelope(np.zeros((2, SR), dtype=np.float32), SR)
    assert quiet.time_to_peak_s is None and quiet.tail_s is None and not quiet.tail_cut


def test_tiny_and_silent_sounds_do_not_fail() -> None:
    for x in (np.zeros((1, 10), dtype=np.float32), np.zeros((2, SR), dtype=np.float32)):
        assert analysis.levels(x, SR).peak_dbfs == analysis.FLOOR_DB
        assert analysis.loudness(x, SR).integrated_lufs is None
        assert analysis.spectrum(x, SR).centroid_hz is None
        assert analysis.onsets(x, SR).count == 0
        assert analysis.pitch(x, SR).pitch_hz is None
        assert analysis.envelope(x, SR).attack_s is None
    blip = analysis.envelope(np.full((1, 3), 0.5, dtype=np.float32), SR)  # under one hop
    assert blip.time_to_peak_s is not None and blip.tail_cut is True


# --- The command --------------------------------------------------------------------------------


def _chain(tmp_path: Path, gain_db: float) -> Path:
    path = tmp_path / "chain.json"
    module = {"id": "g", "type": "gain", "version": 1, "params": {"gain_db": gain_db}}
    path.write_text(json.dumps({"version": 1, "modules": [module]}), encoding="utf-8")
    return path


def test_analyze_a_library_sound(run: Any, library: dict[str, Any]) -> None:
    fid = compute_file_id(library["wind"])
    out = _one(run("analyze", fid))
    assert out["source_file_id"] == fid and out["chain_applied"] is False
    assert out["format"]["codec"].startswith("pcm") and out["format"]["sample_rate"] == 48000
    assert out["pitch"]["note"] == "D4"  # the fixture is a 300 Hz sine
    assert set(out) >= {"levels", "loudness", "silence", "spectrum", "onsets", "envelope", "pitch"}
    assert out["stereo"] is None  # mono


def test_analyze_picks_fields_and_a_region(run: Any, library: dict[str, Any]) -> None:
    out = _one(
        run("analyze", str(library["wind"]), "--field", "levels", "--start", "0.5", "--end", "1")
    )
    assert out["levels"] is not None and out["loudness"] is None and out["pitch"] is None
    assert out["start_s"] == 0.5 and out["duration_s"] == pytest.approx(0.5, abs=0.001)
    bad = run("analyze", str(library["wind"]), "--field", "colour")
    assert bad.exit_code == 2


def test_analyze_measures_a_chains_output_without_writing(
    run: Any, library: dict[str, Any], tmp_path: Path
) -> None:
    before = _one(run("analyze", str(library["wind"]), "--field", "levels"))
    files = set(tmp_path.rglob("*"))
    after = _one(
        run(
            "analyze",
            str(library["wind"]),
            "--chain",
            str(_chain(tmp_path, -6.0)),
            "--field",
            "levels",
        )
    )
    assert after["chain_applied"] is True
    assert after["levels"]["peak_dbfs"] == pytest.approx(
        before["levels"]["peak_dbfs"] - 6, abs=0.02
    )
    assert set(tmp_path.rglob("*")) == files | {tmp_path / "chain.json"}


def test_analyze_any_audio_file_and_stereo(run: Any, tmp_path: Path) -> None:
    src = tmp_path / "stereo.wav"
    left = _sine(440.0, 1.0, 0.5)
    sf.write(src, np.stack([left, left * 0.5], axis=1), SR, subtype="PCM_24")
    out = _one(run("analyze", str(src), "--field", "stereo", "--field", "format"))
    assert out["source_file_id"] is None
    assert out["format"]["bit_depth"] == 24
    assert out["stereo"]["balance_db"] == pytest.approx(6.02, abs=0.01)


def test_analyze_unknown_sound_is_not_found(run: Any, tmp_path: Path) -> None:
    assert run("analyze", str(tmp_path / "nope.wav")).exit_code == 3


def test_analyze_several_sounds_and_one_that_fails(
    run: Any, library: dict[str, Any], tmp_path: Path
) -> None:
    beep = tmp_path / "beep.wav"
    sf.write(beep, _sine(2000.0, 0.5, 0.3), SR)
    gone = tmp_path / "nope.wav"
    out = _ok(run("analyze", str(library["wind"]), str(gone), str(beep), "--field", "envelope"))
    assert out["count"] == 3
    wind, missing, other = out["sounds"]
    assert [wind["source"], missing["source"], other["source"]] == [
        str(library["wind"]),
        str(gone),
        str(beep),
    ]
    assert wind["source_file_id"] == compute_file_id(library["wind"])
    assert missing["error"] and missing["envelope"] is None and missing["duration_s"] is None
    assert other["error"] is None and other["source_file_id"] is None
    assert other["envelope"]["tail_cut"] is True and other["levels"] is None
    # Every sound failing fails the call, with the first one's exit code.
    failed = run("analyze", str(gone), str(tmp_path / "nope2.wav"))
    assert failed.exit_code == 3 and "and 1 more failed" in failed.output


# --- Compare and the render peak report ---------------------------------------------------------


def test_compare_reports_what_the_chain_changed(
    run: Any, library: dict[str, Any], tmp_path: Path
) -> None:
    out = _one(
        run(
            "analyze",
            str(library["wind"]),
            "--chain",
            str(_chain(tmp_path, -6.0)),
            "--compare",
            "--field",
            "levels",
        )
    )
    assert out["before"]["levels"] is not None and out["before"]["pitch"] is None
    assert out["loudness"] is None  # measured for the change, not returned
    ch = out["change"]
    assert ch["peak_change_db"] == pytest.approx(-6.0, abs=0.02)
    assert ch["rms_change_db"] == pytest.approx(-6.0, abs=0.02)
    assert ch["integrated_change_lu"] == pytest.approx(-6.0, abs=0.05)
    assert ch["duration_change_s"] == 0
    assert all(b["change_db"] == pytest.approx(-6.0, abs=0.1) for b in ch["bands"][2:5])
    assert out["warnings"] == []


def test_compare_needs_a_chain(run: Any, library: dict[str, Any]) -> None:
    assert run("analyze", str(library["wind"]), "--compare").exit_code == 2


def test_a_clipping_chain_is_reported(run: Any, library: dict[str, Any], tmp_path: Path) -> None:
    hot = _chain(tmp_path, 24.0)
    out = _one(run("analyze", str(library["wind"]), "--chain", str(hot), "--compare"))
    assert out["levels"]["peak_dbfs"] > 0
    assert out["warnings"] and "above full scale" in out["warnings"][0]
    assert out["change"]["peak_change_db"] == pytest.approx(24.0, abs=0.05)
    # Each sound's warnings reach stderr, named when there are several.
    two = run("analyze", str(library["wind"]), str(library["wind"]), "--chain", str(hot))
    assert two.exit_code == 0
    assert two.stderr.count(f"Warning: {library['wind'].name}: Peak") == 2

    target = tmp_path / "hot.wav"
    res = _ok(run("fx", "render", str(hot), str(library["wind"]), "-o", str(target)))
    assert res["file"]["peak_dbfs"] > 0 and res["file"]["true_peak_dbtp"] > 0
    assert "above full scale" in res["warnings"][0]

    calm = _ok(
        run(
            "fx",
            "render",
            str(_chain(tmp_path, -6.0)),
            str(library["wind"]),
            "-o",
            str(tmp_path / "c.wav"),
        )
    )
    assert calm["file"]["peak_dbfs"] < 0 and calm["warnings"] == []


def test_fx_apply_reports_each_outputs_peak(
    run: Any, library: dict[str, Any], tmp_path: Path
) -> None:
    res = _ok(
        run(
            "fx",
            "apply",
            str(_chain(tmp_path, 24.0)),
            str(library["root"]),
            "-r",
            "--to",
            str(tmp_path / "out"),
        )
    )
    assert res["count"] == 2
    assert all(f["peak_dbfs"] > 0 for f in res["files"])
    assert len([w for w in res["warnings"] if "above full scale" in w]) == 2


def test_level_warnings_say_what_is_wrong() -> None:
    assert analysis.level_warnings(-1.0, -0.5, 0) == []
    assert "True peak" in analysis.level_warnings(-0.1, 0.4, 0)[0]
    assert "clipped" in analysis.level_warnings(-0.0, 0.0, 12)[0]
    assert len(analysis.level_warnings(2.0, 2.5, 40)) == 1  # one warning for one problem


# --- text_match ---------------------------------------------------------------------------------


def test_text_match_scores_each_description(run: Any, library: dict[str, Any]) -> None:
    fid = compute_file_id(library["wind"])
    out = _ok(run("match", fid, "-d", "forest wind", "-d", "door slam", "--in-process"))
    assert out["count"] == 1
    sound = out["sounds"][0]
    assert sound["source_file_id"] == fid and sound["error"] is None
    assert [s["description"] for s in sound["scores"]] == ["forest wind", "door slam"]
    best = max(sound["scores"], key=lambda s: s["score"])
    assert sound["best_description"] == best["description"]
    for s in sound["scores"]:
        assert -1.0 <= s["score"] <= 1.0 and 0 <= s["match_level"] <= 4
        assert s["close_match"] == (s["match_level"] >= 2)


def test_text_match_of_the_index_and_a_fresh_embedding_agree(
    run: Any, library: dict[str, Any]
) -> None:
    fid = compute_file_id(library["wind"])
    stored = _ok(run("match", fid, "-d", "wind", "--in-process"))["sounds"][0]["scores"][0]
    # A region (the whole sound, given as one) is embedded fresh instead of read from the index.
    fresh = _ok(run("match", fid, "-d", "wind", "--end", "2", "--in-process"))["sounds"][0]
    assert fresh["scores"][0]["score"] == pytest.approx(stored["score"], abs=1e-3)


def test_text_match_scores_a_chains_output(
    run: Any, library: dict[str, Any], tmp_path: Path
) -> None:
    src = str(library["wind"])
    files = set(tmp_path.rglob("*"))
    plain = _ok(run("match", src, "-d", "wind", "--in-process"))["sounds"][0]["scores"][0]
    quiet = _ok(
        run("match", src, "-d", "wind", "--chain", str(_chain(tmp_path, -24.0)), "--in-process")
    )["sounds"][0]["scores"][0]
    assert quiet["score"] != pytest.approx(plain["score"], abs=1e-4)
    assert set(tmp_path.rglob("*")) == files | {tmp_path / "chain.json"}  # nothing written


def test_text_match_ranks_several_sounds_and_any_file(
    run: Any, library: dict[str, Any], tmp_path: Path
) -> None:
    other = tmp_path / "beep.wav"
    sf.write(other, _sine(2000.0, 0.5, 0.3), SR)
    out = _ok(run("match", str(library["wind"]), str(other), "-d", "beep", "--in-process"))
    assert [s["source_file_id"] is None for s in out["sounds"]] == [False, True]
    assert run("match", str(tmp_path / "nope.wav"), "-d", "x", "--in-process").exit_code == 3
    assert run("match", str(other), "-d", "  ", "--in-process").exit_code == 2


# --- picture ------------------------------------------------------------------------------------


def _png_size(data: bytes) -> tuple[int, int]:
    import io

    from PIL import Image

    with Image.open(io.BytesIO(data)) as img:
        assert img.format == "PNG"
        return img.size


@pytest.mark.parametrize("view", ["both", "waveform", "spectrogram"])
def test_render_png_draws_every_view_at_its_size(view: Any) -> None:
    from featherfoley.picture import render_png

    stereo_sound = np.stack([_sine(440.0, 1.0, 0.5), _sine(880.0, 1.0, 0.2)])
    png = render_png(stereo_sound, SR, 640, 320, view, start_s=2.0)
    assert _png_size(png) == (640, 320)


def test_render_png_takes_tiny_silent_and_low_rate_sounds() -> None:
    from featherfoley.picture import render_png

    for audio, sr in (
        (np.zeros((1, 10), dtype=np.float32), SR),
        (np.zeros((2, SR), dtype=np.float32), SR),
        (_sine(300.0, 0.5, 0.5, sr=8000)[None], 8000),
    ):
        assert _png_size(render_png(audio, sr, 200, 100)) == (200, 100)


def test_picture_writes_a_png(run: Any, library: dict[str, Any], tmp_path: Path) -> None:
    target = tmp_path / "wind.png"
    out = _ok(run("picture", compute_file_id(library["wind"]), "-o", str(target), "--width", "800"))
    assert out["output"] == str(target) and "png_base64" not in out
    assert _png_size(target.read_bytes()) == (800, 600)
    assert out["source_file_id"] == compute_file_id(library["wind"])
    again = run("picture", str(library["wind"]), "-o", str(target))
    assert again.exit_code == 2  # never overwrites
    assert run("picture", str(library["wind"]), "-o", str(tmp_path / "x.jpg")).exit_code == 2
    assert (
        run(
            "picture", str(library["wind"]), "-o", str(tmp_path / "x.png"), "--width", "5"
        ).exit_code
        == 2
    )


def test_picture_of_a_chains_output_and_a_part(
    run: Any, library: dict[str, Any], tmp_path: Path
) -> None:
    target = tmp_path / "part.png"
    out = _ok(
        run(
            "picture",
            str(library["wind"]),
            "-o",
            str(target),
            "--chain",
            str(_chain(tmp_path, -6.0)),
            "--start",
            "0.5",
            "--end",
            "1.5",
            "--view",
            "spectrogram",
        )
    )
    assert out["chain_applied"] is True and out["start_s"] == 0.5
    assert out["duration_s"] == pytest.approx(1.0, abs=0.001) and target.is_file()


def test_render_png_takes_more_channels_than_fit() -> None:
    from featherfoley.picture import render_png

    surround = np.tile(_sine(440.0, 0.5, 0.5)[None], (6, 1))
    assert _png_size(render_png(surround, SR, 300, 100)) == (300, 100)
