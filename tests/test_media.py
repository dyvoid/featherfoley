"""Bundled ffmpeg and the in-process probe (ADR 0012)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from featherfoley.decode import DecodeError, decode_audio_planar, probe_audio
from featherfoley.ffmpeg import AUTO, bundled_ffmpeg, resolve_ffmpeg, resolve_ffprobe
from featherfoley.transcode import EncodeSpec, transcode_file

TAGS = {
    "title": "Big Door Slam",
    "artist": "Foley Co",
    "comment": "wood creak",
    "genre": "SFX",
    "date": "2021",
}


def _make(path: Path, *codec_args: str, channels: int = 2, tags: bool = True) -> Path:
    meta: list[str] = []
    if tags:
        for k, v in TAGS.items():
            meta += ["-metadata", f"{k}={v}"]
    cmd = [bundled_ffmpeg(), "-nostdin", "-v", "error", "-y", "-f", "lavfi"]
    cmd += ["-i", "sine=frequency=440:sample_rate=44100:duration=1", "-ac", str(channels)]
    subprocess.run(cmd + list(codec_args) + meta + [str(path)], check=True)
    return path


def test_resolver_defaults_to_the_bundled_build(tmp_path: Path) -> None:
    exe = bundled_ffmpeg()
    assert Path(exe).is_file()
    assert resolve_ffmpeg(AUTO) == exe
    assert resolve_ffmpeg("") == exe
    # A configured executable that does not exist falls back to the bundled one.
    assert resolve_ffmpeg(str(tmp_path / "no-ffmpeg.exe")) == exe
    # One that exists is used as given.
    assert resolve_ffmpeg(exe) == exe
    # No ffprobe ships with it: "auto" means the in-process probe.
    assert resolve_ffprobe(AUTO) is None
    assert resolve_ffprobe(str(tmp_path / "no-ffprobe")) is None


def test_bundled_build_has_every_encoder_we_use() -> None:
    out = subprocess.run(
        [bundled_ffmpeg(), "-hide_banner", "-encoders"], capture_output=True, check=True
    ).stdout.decode()
    for enc in ("pcm_s16le", "pcm_s24le", "pcm_f32le", "flac", "libmp3lame", "libvorbis"):
        assert f" {enc} " in out, enc
    assert " libopus " in out


@pytest.mark.parametrize(
    ("name", "args", "codec"),
    [
        ("a.wav", ["-c:a", "pcm_s16le"], "pcm_s16le"),
        ("b.wav", ["-c:a", "pcm_s24le"], "pcm_s24le"),
        ("c.wav", ["-c:a", "pcm_f32le"], "pcm_f32le"),
        ("d.aiff", ["-c:a", "pcm_s16be"], "pcm_s16be"),
        ("e.flac", [], "flac"),
        ("f.mp3", [], "mp3"),
        ("g.ogg", ["-c:a", "libvorbis"], "vorbis"),
        ("h.opus", [], "opus"),
        ("i.m4a", [], "aac"),
        ("j.wma", [], "wmav2"),
    ],
)
def test_probe_reads_every_library_format(
    tmp_path: Path, name: str, args: list[str], codec: str
) -> None:
    path = _make(tmp_path / name, *args)
    info = probe_audio(path)
    ext = name.rsplit(".", 1)[1]
    assert info.codec_name == codec
    assert info.format_name == (ext if codec == ext else f"{ext}/{codec}")
    assert info.channels == 2
    # Opus decodes at 48 kHz whatever went in, as ffprobe reports it too.
    assert info.sample_rate == (48000 if ext == "opus" else 44100)
    assert info.duration_s == pytest.approx(1.0, abs=0.06)
    # Tags under ffprobe's names, so stored tags and search text do not change.
    expected = dict(TAGS)
    if ext == "aiff":  # ffmpeg writes only title and comment into AIFF
        expected = {k: TAGS[k] for k in ("title", "comment")}
    for k, v in expected.items():
        assert info.tags.get(k) == v, (k, info.tags)
    assert not {"filename", "filesize", "duration", "samplerate"} & set(info.tags)


def test_probe_rejects_non_audio(tmp_path: Path) -> None:
    junk = tmp_path / "x.wav"
    junk.write_bytes(b"not audio" * 50)
    with pytest.raises(DecodeError):
        probe_audio(junk)


@pytest.mark.skipif(shutil.which("ffprobe") is None, reason="no ffprobe on PATH")
def test_probe_matches_ffprobe_override(tmp_path: Path) -> None:
    for name, args in (("a.wav", ["-c:a", "pcm_s24le"]), ("b.mp3", []), ("c.m4a", [])):
        path = _make(tmp_path / name, *args)
        ours = probe_audio(path)
        theirs = probe_audio(path, ffprobe_bin="ffprobe")
        assert (ours.codec_name, ours.format_name, ours.channels, ours.sample_rate) == (
            theirs.codec_name,
            theirs.format_name,
            theirs.channels,
            theirs.sample_rate,
        )
        for k in TAGS:
            assert ours.tags.get(k) == theirs.tags.get(k), k


def test_planar_decode_and_encode_with_the_bundled_build(tmp_path: Path) -> None:
    src = _make(tmp_path / "s.m4a", channels=2, tags=False)
    audio, sr = decode_audio_planar(src)
    assert sr == 44100 and audio.shape[0] == 2
    assert float(np.abs(audio).max()) > 0.05

    wav = tmp_path / "w.wav"
    sf.write(wav, audio.T, sr, subtype="FLOAT")
    for fmt, codec in (("flac", "flac"), ("mp3", "mp3"), ("ogg", "vorbis"), ("opus", "opus")):
        out = tmp_path / f"out.{fmt}"
        transcode_file(wav, out, EncodeSpec(format=fmt))  # type: ignore[arg-type]
        assert probe_audio(out).codec_name == codec


@pytest.mark.parametrize(
    ("stream", "codec", "expected"),
    [
        ({}, "pcm_s16le", (16, False)),
        ({}, "pcm_s24be", (24, False)),
        ({}, "pcm_f32le", (32, True)),
        ({}, "pcm_u8", (8, False)),
        ({"bits_per_raw_sample": "24"}, "flac", (24, False)),
        ({}, "flac", None),
        ({"bits_per_raw_sample": "16"}, "mp3", None),
    ],
)
def test_ffprobe_bit_depth(stream: dict[str, str], codec: str, expected: object) -> None:
    from featherfoley.decode import _ffprobe_depth

    assert _ffprobe_depth(stream, codec) == expected


def test_an_alac_m4a_reports_its_bit_depth(tmp_path: Path) -> None:
    from featherfoley.decode import _probe_in_process
    from featherfoley.ffmpeg import bundled_ffmpeg

    ff = bundled_ffmpeg()
    if ff is None:
        pytest.skip("no bundled ffmpeg")
    out = tmp_path / "a.m4a"
    cmd = [ff, "-v", "error", "-f", "lavfi", "-i", "sine=d=0.2", "-c:a", "alac"]
    subprocess.run([*cmd, "-sample_fmt", "s16p", str(out)], check=True)
    assert _probe_in_process(out).bit_depth == 16
