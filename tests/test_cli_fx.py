"""CLI4: audio commands (fx modules, render, apply) and indexing their outputs."""

# ruff: noqa: F811  (test arguments named after the imported fixtures)

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import soundfile as sf
from featherfoley.commands import COMMANDS
from featherfoley.scan import compute_file_id

from .conftest import FakeEmbedder, write_sine_wav

# The server tests' library, server and CLI fixtures, shared: pytest finds them by name here.
from .test_cli_server import library, run, server  # noqa: F401


def _ok(res: Any) -> Any:
    assert res.exit_code == 0, res.output
    return json.loads(res.stdout)


def _chain(tmp_path: Path, modules: list[dict[str, Any]], name: str = "chain.json") -> Path:
    path = tmp_path / name
    path.write_text(json.dumps({"version": 1, "modules": modules}), encoding="utf-8")
    return path


GAIN_DOWN = [{"id": "g", "type": "gain", "version": 1, "params": {"gain_db": -6.0}}]


def _peak(path: Path) -> float:
    data, _ = sf.read(str(path), always_2d=True)
    return float(np.max(np.abs(data)))


def test_fx_modules_lists_the_registry_and_the_chain_format(run: Any) -> None:
    out = _ok(run("fx", "modules"))
    types = {m["type"] for m in out["modules"]}
    assert {"gain", "normalize"} <= types
    gain = next(m for m in out["modules"] if m["type"] == "gain")
    assert gain["params"]["properties"]["gain_db"]["maximum"] == 24.0
    assert "region" not in out["chain_schema"]["properties"]
    assert "modules" in out["chain_schema"]["properties"]


def test_fx_render_applies_the_chain(run: Any, library: dict[str, Any], tmp_path: Path) -> None:
    out_path = tmp_path / "out" / "wind_quiet.wav"
    out_path.parent.mkdir()
    res = _ok(
        run(
            "fx",
            "render",
            str(_chain(tmp_path, GAIN_DOWN)),
            compute_file_id(library["wind"]),
            "-o",
            str(out_path),
        )
    )
    assert res["execution"] == "in-process"
    assert res["file"]["source_file_id"] == compute_file_id(library["wind"])
    assert res["in_library"] is False and res["indexed"] is None
    assert _peak(out_path) == pytest.approx(_peak(library["wind"]) * 10 ** (-6 / 20), rel=1e-3)

    again = run(
        "fx", "render", str(_chain(tmp_path, GAIN_DOWN)), str(library["wind"]), "-o", str(out_path)
    )
    assert again.exit_code == 2  # never overwrites


def test_fx_render_keeps_the_source_bit_depth_by_default(run: Any, tmp_path: Path) -> None:
    src = tmp_path / "in16.wav"
    sf.write(src, np.full((4800, 1), 0.25), 48000, subtype="PCM_16")
    out = tmp_path / "out.wav"
    _ok(run("fx", "render", str(_chain(tmp_path, GAIN_DOWN)), str(src), "-o", str(out)))
    assert sf.info(str(out)).subtype == "PCM_16"
    flac = tmp_path / "out.flac"
    _ok(
        run(
            "fx",
            "render",
            str(_chain(tmp_path, GAIN_DOWN)),
            str(src),
            "-o",
            str(flac),
            "--bit-depth",
            "24",
        )
    )
    assert sf.info(str(flac)).subtype == "PCM_24"


@pytest.mark.parametrize(
    ("args", "code"),
    [
        (["-o", "x.mp3", "--bit-depth", "16"], 2),
        (["-o", "x.flac", "--bitrate", "192"], 2),
        (["-o", "x.wav", "--format", "flac"], 2),  # name and format disagree
        (["-o", "x.mp3", "--sample-rate", "96000"], 2),
        (["-o", "missing-dir/x.wav"], 3),
    ],
)
def test_fx_render_output_options_are_checked(
    run: Any,
    library: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    args: list[str],
    code: int,
) -> None:
    monkeypatch.chdir(tmp_path)
    res = run("fx", "render", str(_chain(tmp_path, GAIN_DOWN)), str(library["wind"]), *args)
    assert res.exit_code == code, res.output


def test_fx_render_encodes_other_formats(run: Any, library: dict[str, Any], tmp_path: Path) -> None:
    out = tmp_path / "w.flac"
    chain = str(_chain(tmp_path, GAIN_DOWN))
    _ok(run("fx", "render", chain, str(library["wind"]), "-o", str(out), "--sample-rate", "22050"))
    info = sf.info(str(out))
    assert (info.format, info.samplerate) == ("FLAC", 22050)


@pytest.mark.parametrize(
    ("chain", "needle"),
    [
        ({"version": 1, "modules": [{"id": "a", "type": "nope", "version": 1}]}, "unknown module"),
        ({"version": 1, "region": [0, 10], "modules": []}, "cannot set region"),
        (
            {
                "version": 1,
                "modules": [{"id": "g", "type": "gain", "version": 1, "params": {"gain_db": 99}}],
            },
            "gain",
        ),
        ([], "JSON object"),
    ],
)
def test_bad_chain_files_exit_2(
    run: Any, library: dict[str, Any], tmp_path: Path, chain: Any, needle: str
) -> None:
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(chain), encoding="utf-8")
    res = run("fx", "render", str(path), str(library["wind"]), "-o", str(tmp_path / "o.wav"))
    assert res.exit_code == 2, res.output
    assert needle in json.loads(res.stdout)["error"]["message"]
    assert not (tmp_path / "o.wav").exists()


def test_fx_apply_over_a_folder_keeps_going_past_a_bad_file(
    run: Any, library: dict[str, Any], tmp_path: Path
) -> None:
    folder = library["root"] / "Ambience"
    (folder / "broken.wav").write_bytes(b"not audio")
    dest = tmp_path / "processed"
    out = _ok(
        run(
            "fx",
            "apply",
            str(_chain(tmp_path, GAIN_DOWN)),
            str(folder),
            "--to",
            str(dest),
            "--suffix",
            "_quiet",
            "--format",
            "flac",
        )
    )
    assert (out["count"], out["failed"]) == (2, 1)
    assert out["warnings"]
    names = sorted(p.name for p in dest.iterdir())
    assert names == ["forest_wind_quiet.flac", "rain_roof_quiet.flac"]
    bad = next(f for f in out["files"] if f["error"])
    assert bad["target"] is None and "broken.wav" in bad["source"]

    again = _ok(
        run(
            "fx",
            "apply",
            str(_chain(tmp_path, GAIN_DOWN)),
            str(library["wind"]),
            "--to",
            str(dest),
            "--suffix",
            "_quiet",
            "--format",
            "flac",
        )
    )
    assert Path(again["files"][0]["target"]).name == "forest_wind_quiet (2).flac"


def test_fx_apply_with_nothing_written_is_an_error(
    run: Any, library: dict[str, Any], tmp_path: Path
) -> None:
    res = run("fx", "apply", str(_chain(tmp_path, GAIN_DOWN)), "nope-id", "--to", str(tmp_path))
    assert res.exit_code == 1
    assert json.loads(res.stdout)["error"]["code"] == "failed"


def test_outputs_inside_the_library_are_indexed(
    run: Any, library: dict[str, Any], tmp_path: Path
) -> None:
    dest = library["root"] / "Processed"
    out = _ok(
        run(
            "fx", "apply", str(_chain(tmp_path, GAIN_DOWN)), str(library["wind"]), "--to", str(dest)
        )
    )
    assert out["in_library"] is True
    assert out["indexed"]["files"][0]["status"] == "ok"
    new_id = out["indexed"]["files"][0]["file_id"]
    assert _ok(run("detail", new_id))["filename"] == "forest_wind.wav"

    skipped = _ok(
        run(
            "fx",
            "apply",
            str(_chain(tmp_path, GAIN_DOWN)),
            str(library["wind"]),
            "--to",
            str(dest),
            "--no-index",
        )
    )
    assert skipped["indexed"] is None


def test_outputs_are_indexed_by_the_running_server(
    run: Any, server: FakeEmbedder, library: dict[str, Any], tmp_path: Path
) -> None:
    out_path = library["root"] / "Processed" / "wind_fx.wav"
    out_path.parent.mkdir()
    res = run(
        "fx", "render", str(_chain(tmp_path, GAIN_DOWN)), str(library["wind"]), "-o", str(out_path)
    )
    out = _ok(res)
    assert out["indexed"]["count"] == 1
    assert "(server)" in res.stderr


def test_index_files_refuses_paths_outside_the_library(
    run: Any, library: dict[str, Any], tmp_path: Path
) -> None:
    from featherfoley.commands import CommandContext, CommandError, run_command

    outside = write_sine_wav(tmp_path / "x.wav", 300.0, 0.5)
    with pytest.raises(CommandError) as exc_info:
        run_command("index_files", CommandContext(config=library["cfg"]), {"paths": [str(outside)]})
    assert exc_info.value.code == "invalid_argument"
    assert COMMANDS["index_files"].writes and COMMANDS["index_files"].server


def test_fx_apply_reports_unexpected_failures_per_file(
    run: Any, library: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from featherfoley import commands_fx

    real = commands_fx._render_to
    calls: list[str] = []

    def flaky(ctx: Any, chain: Any, source: str, target: str, *rest: Any) -> Any:
        calls.append(source)
        if len(calls) == 1:
            raise OSError("disk full")
        return real(ctx, chain, source, target, *rest)

    monkeypatch.setattr(commands_fx, "_render_to", flaky)
    rain = library["root"] / "Ambience" / "rain_roof.wav"
    out = _ok(
        run(
            "fx",
            "apply",
            str(_chain(tmp_path, GAIN_DOWN)),
            str(library["wind"]),
            str(rain),
            "--to",
            str(tmp_path / "o"),
        )
    )
    assert (out["count"], out["failed"]) == (1, 1)
    assert "OSError: disk full" in out["files"][0]["error"]


def test_a_target_that_appears_while_rendering_is_kept(
    run: Any, library: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from featherfoley import transcode

    target = tmp_path / "out.wav"
    real = transcode.transcode_file

    def encode_then_someone_writes(src: Any, dst: Any, spec: Any, *a: Any, **k: Any) -> None:
        real(src, dst, spec, *a, **k)
        target.write_bytes(b"theirs")

    monkeypatch.setattr(transcode, "transcode_file", encode_then_someone_writes)
    res = run(
        "fx", "render", str(_chain(tmp_path, GAIN_DOWN)), str(library["wind"]), "-o", str(target)
    )
    assert res.exit_code == 2, res.output
    assert target.read_bytes() == b"theirs"
    assert not [p.name for p in tmp_path.iterdir() if p.name.startswith("out.wav.")]  # no temps


def _padded_tone(path: Path) -> Path:
    """1 s of silence, 1 s of 0.5-amplitude tone, 1 s of silence at 48 kHz."""
    sr = 48000
    tone = 0.5 * np.sin(2 * np.pi * 440 * np.arange(sr) / sr)
    sf.write(str(path), np.concatenate([np.zeros(sr), tone, np.zeros(sr)]), sr, subtype="FLOAT")
    return path


def test_fx_render_takes_a_start_and_end(run: Any, tmp_path: Path) -> None:
    src = _padded_tone(tmp_path / "padded.wav")
    out = tmp_path / "part.wav"
    res = _ok(
        run(
            "fx", "render", str(_chain(tmp_path, GAIN_DOWN)), str(src),
            "-o", str(out), "--start", "0.5", "--end", "1.5",
        )  # fmt: skip
    )
    assert res["file"]["duration_s"] == pytest.approx(1.0)
    assert sf.info(str(out)).frames == 48000


def test_fx_render_trim_silence_keeps_the_sound_and_a_short_pad(run: Any, tmp_path: Path) -> None:
    src = _padded_tone(tmp_path / "padded.wav")
    out = tmp_path / "trimmed.wav"
    res = _ok(
        run("fx", "render", str(_chain(tmp_path, [])), str(src), "-o", str(out), "--trim-silence")
    )
    assert res["file"]["duration_s"] == pytest.approx(1.012, abs=0.002)


def test_fx_render_trim_silence_works_inside_a_start_end_window(run: Any, tmp_path: Path) -> None:
    src = _padded_tone(tmp_path / "padded.wav")
    out = tmp_path / "window.wav"
    res = _ok(
        run(
            "fx", "render", str(_chain(tmp_path, [])), str(src),
            "-o", str(out), "--start", "0.5", "--end", "1.5", "--trim-silence",
        )  # fmt: skip
    )
    # 0.5 s of silence cut from the start, a 6 ms pad kept; the window ends inside the tone.
    assert res["file"]["duration_s"] == pytest.approx(0.506, abs=0.002)


def test_fx_render_refuses_an_empty_region(run: Any, tmp_path: Path) -> None:
    src = _padded_tone(tmp_path / "padded.wav")
    bad = run(
        "fx", "render", str(_chain(tmp_path, [])), str(src),
        "-o", str(tmp_path / "x.wav"), "--start", "5",
    )  # fmt: skip
    assert bad.exit_code == 2
    swapped = run(
        "fx", "render", str(_chain(tmp_path, [])), str(src),
        "-o", str(tmp_path / "y.wav"), "--start", "2", "--end", "1",
    )  # fmt: skip
    assert swapped.exit_code == 2


def test_fx_apply_trim_silence(run: Any, tmp_path: Path) -> None:
    (tmp_path / "in").mkdir()
    src = _padded_tone(tmp_path / "in" / "padded.wav")
    dest = tmp_path / "out"
    res = _ok(
        run("fx", "apply", str(_chain(tmp_path, [])), str(src), "--to", str(dest), "--trim-silence")
    )
    assert res["files"][0]["duration_s"] == pytest.approx(1.012, abs=0.002)


def test_silence_threshold_sets_what_trim_silence_cuts(run: Any, tmp_path: Path) -> None:
    # A tone at -20 dBFS between two seconds of -45 dBFS noise: above the default -50 (kept),
    # below a -40 threshold (cut).
    sr = 48000
    rng = np.random.default_rng(5)
    hiss = (rng.uniform(-1, 1, sr * 2) * 10 ** (-45 / 20)).astype(np.float32)
    tone = (0.1 * np.sin(2 * np.pi * 440 * np.arange(sr) / sr)).astype(np.float32)
    src = tmp_path / "hiss.wav"
    sf.write(str(src), np.concatenate([hiss, tone, hiss]), sr, subtype="FLOAT")
    chain = str(_chain(tmp_path, []))

    def trimmed(*extra: str) -> float:
        out = tmp_path / f"t{len(list(tmp_path.glob('t*.wav')))}.wav"
        res = _ok(run("fx", "render", chain, str(src), "-o", str(out), "--trim-silence", *extra))
        return float(res["file"]["duration_s"])

    assert trimmed() == pytest.approx(5.0, abs=0.002)  # the hiss is not silence at -50
    assert trimmed("--silence-threshold", "-40") == pytest.approx(1.012, abs=0.002)
    measured = _ok(run("analyze", str(src), "--trim-silence", "--silence-threshold", "-40"))
    assert measured["sounds"][0]["duration_s"] == pytest.approx(1.012, abs=0.002)
    applied = _ok(
        run(
            "fx", "apply", chain, str(src), "--to", str(tmp_path / "out"),
            "--trim-silence", "--silence-threshold", "-40",
        )  # fmt: skip
    )
    assert applied["files"][0]["duration_s"] == pytest.approx(1.012, abs=0.002)
    # Without --trim-silence it would do nothing, so it is refused; and it stays below 0 dBFS.
    alone = run("fx", "render", chain, str(src), "-o", str(tmp_path / "x.wav"),
                "--silence-threshold", "-40")  # fmt: skip
    assert alone.exit_code == 2 and "needs trim_silence" in alone.output
    loud = run("analyze", str(src), "--trim-silence", "--silence-threshold", "3")
    assert loud.exit_code == 2


def test_detect_silence_leaves_silent_and_tiny_sounds_whole() -> None:
    from featherfoley.fx.region import detect_silence

    assert detect_silence(np.zeros((1, 48000), dtype=np.float32), 48000) == (0, 48000)
    assert detect_silence(np.ones((1, 8), dtype=np.float32), 48000) == (0, 8)
