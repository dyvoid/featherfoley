"""Export encoding: every reduction to 16-bit is dithered in the backend (ADR 0026)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from featherfoley.ffmpeg import bundled_ffmpeg
from featherfoley.transcode import DitherMode, EncodeSpec, transcode_file

SR = 48000


def _quiet_tone(path: Path, dbfs: float = -100.0) -> np.ndarray:
    """A 1 kHz tone below half an LSB of 16-bit: plain rounding turns it into silence."""
    t = np.arange(SR) / SR
    x = (10 ** (dbfs / 20)) * np.sin(2 * np.pi * 1000 * t)
    sf.write(path, x, SR, subtype="FLOAT")
    return x


def _tone_to_noise(y: np.ndarray, sr: int) -> float:
    spec = np.abs(np.fft.rfft(y))
    bin_1k = round(1000 * len(y) / sr)
    return float(spec[bin_1k] / np.median(spec))


def test_without_dither_the_tone_rounds_to_silence(tmp_path: Path) -> None:
    """The baseline the dither fixes: ffmpeg's own 16-bit conversion does not dither."""
    _quiet_tone(tmp_path / "in.wav")
    out = tmp_path / "plain.wav"
    cmd = [bundled_ffmpeg(), "-v", "error", "-y", "-i", str(tmp_path / "in.wav")]
    subprocess.run([*cmd, "-c:a", "pcm_s16le", str(out)], check=True)
    assert not np.any(sf.read(out, dtype="int16")[0])


@pytest.mark.parametrize("fmt", ["wav", "flac"])
@pytest.mark.parametrize("dither", ["tpdf", "noise_shaped"])
def test_16_bit_output_is_dithered(tmp_path: Path, fmt: str, dither: DitherMode) -> None:
    x = _quiet_tone(tmp_path / "in.wav")
    out = tmp_path / f"out.{fmt}"
    transcode_file(tmp_path / "in.wav", out, EncodeSpec(format=fmt, bit_depth=16), dither=dither)  # type: ignore[arg-type]
    info = sf.info(out)
    assert info.subtype == "PCM_16" and info.samplerate == SR
    y = sf.read(out, dtype="float64")[0]
    assert len(y) == len(x)
    # The tone survives as a clear line above the dither noise.
    assert _tone_to_noise(y, SR) > 20
    if dither == "tpdf":
        # Plain TPDF: total error close to the textbook -96 dBFS RMS for 16-bit.
        err_db = 20 * np.log10(np.sqrt(np.mean((y - x) ** 2)))
        assert -99 < err_db < -93


def test_noise_shaping_moves_the_noise_up(tmp_path: Path) -> None:
    sf.write(tmp_path / "in.wav", np.zeros(SR), SR, subtype="FLOAT")
    bands: dict[str, float] = {}
    for dither in ("tpdf", "noise_shaped"):
        out = tmp_path / f"{dither}.wav"
        transcode_file(tmp_path / "in.wav", out, EncodeSpec(bit_depth=16), dither=dither)  # type: ignore[arg-type]
        y = sf.read(out, dtype="float64")[0]
        power = np.abs(np.fft.rfft(y)) ** 2
        f = np.fft.rfftfreq(len(y), 1 / SR)
        bands[dither] = float(power[(f > 200) & (f < 4000)].mean() / power[f > 16000].mean())
    assert bands["noise_shaped"] < bands["tpdf"] / 10


def test_dither_with_a_rate_change(tmp_path: Path) -> None:
    _quiet_tone(tmp_path / "in.wav")
    out = tmp_path / "out.wav"
    transcode_file(tmp_path / "in.wav", out, EncodeSpec(bit_depth=16, sample_rate=44100))
    info = sf.info(out)
    assert (info.samplerate, info.subtype) == (44100, "PCM_16")
    assert _tone_to_noise(sf.read(out, dtype="float64")[0], 44100) > 20


@pytest.mark.parametrize("spec", [EncodeSpec(bit_depth=24), EncodeSpec(bit_depth=32)])
def test_24_bit_and_float_are_not_dithered(tmp_path: Path, spec: EncodeSpec) -> None:
    sf.write(tmp_path / "in.wav", np.zeros(SR), SR, subtype="FLOAT")
    out = tmp_path / "out.wav"
    transcode_file(tmp_path / "in.wav", out, spec)
    assert not np.any(sf.read(out, dtype="float64")[0])


def _loop_error(tmp_path: Path, loop: bool) -> tuple[int, float]:
    """A 1 s loop of a 441 Hz sine at 44.1 kHz (whole cycles: seamless) resampled to 48 kHz;
    the frame count and the worst error against the ideal sine, near the ends included."""
    from featherfoley.export_metadata import SourceLink

    n = 44100
    x = 0.5 * np.sin(2 * np.pi * 441 * np.arange(n) / n)
    sf.write(tmp_path / "loop.wav", x, n, subtype="FLOAT")
    out = tmp_path / f"out{loop}.wav"
    link = SourceLink(path=None, start_s=None, loop=loop)
    transcode_file(
        tmp_path / "loop.wav", out, EncodeSpec(bit_depth=32, sample_rate=48000), source=link
    )
    y = sf.read(out, dtype="float64")[0]
    ideal = 0.5 * np.sin(2 * np.pi * 441 * np.arange(len(y)) / 48000)
    return len(y), float(np.abs(y - ideal).max())


def test_a_loop_is_resampled_circularly(tmp_path: Path) -> None:
    frames, err = _loop_error(tmp_path, loop=True)
    assert frames == 48000
    assert err < 1e-4  # clean to the last frame: the seam has no edge
    _, plain_err = _loop_error(tmp_path, loop=False)
    assert plain_err > 10 * err  # what a plain resample does at the ends


def test_a_loop_the_format_cannot_hold_at_its_rate_is_resampled_circularly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import featherfoley.transcode as transcode
    from featherfoley.export_metadata import SourceLink

    calls: list[int] = []
    real = transcode._resample_loop

    def spy(src: str | Path, dst: str, rate: int, *args: object) -> None:
        calls.append(rate)
        real(src, dst, rate, *args)  # type: ignore[arg-type]

    monkeypatch.setattr(transcode, "_resample_loop", spy)
    sf.write(tmp_path / "loop.wav", np.zeros((4410, 1), dtype="float32"), 44100)
    link = SourceLink(path=None, start_s=None, loop=True)
    transcode_file(
        tmp_path / "loop.wav", tmp_path / "o.opus", EncodeSpec("opus", bitrate_kbps=96), source=link
    )
    assert calls == [48000]  # Opus has no 44.1 kHz: the loop moves to 48 kHz, circularly
    transcode_file(
        tmp_path / "loop.wav", tmp_path / "o.ogg", EncodeSpec("ogg", bitrate_kbps=128), source=link
    )
    assert calls == [48000]  # Ogg keeps 44.1 kHz: nothing to resample


def test_output_formats_are_served_from_the_backend_tables(tmp_path: Path) -> None:
    from featherfoley.commands import CommandContext, run_command
    from featherfoley.config import Config, PathsConfig
    from featherfoley.transcode import BIT_DEPTHS, BITRATES, FORMAT_SAMPLE_RATES, SAMPLE_RATES

    ctx = CommandContext(config=Config(paths=PathsConfig(data_dir=str(tmp_path))))
    res = run_command("output_formats", ctx, {}).model_dump()
    by_fmt = {f["format"]: f for f in res["formats"]}
    assert list(by_fmt) == ["wav", "flac", "mp3", "ogg", "opus"]
    assert by_fmt["wav"]["bit_depths"] == list(BIT_DEPTHS["wav"]) and by_fmt["wav"]["lossless"]
    assert by_fmt["mp3"]["bitrates_kbps"] == list(BITRATES["mp3"])
    assert by_fmt["opus"]["sample_rates"] == list(FORMAT_SAMPLE_RATES["opus"])
    assert by_fmt["flac"]["sample_rates"] == list(SAMPLE_RATES)
    assert (res["default_bit_depth"], res["default_bitrate_kbps"]) == (24, 192)


@pytest.mark.parametrize(
    ("fmt", "depth", "is_float", "expected"),
    [
        ("wav", 16, False, 16),
        ("wav", 24, False, 24),
        ("wav", 8, False, 16),
        ("wav", 20, False, 24),
        ("wav", 32, False, 32),
        ("wav", 32, True, 32),
        ("wav", 64, True, 32),
        ("flac", 32, True, 24),
        ("flac", 16, False, 16),
        ("wav", None, False, 24),
        ("mp3", 24, False, None),
    ],
)
def test_source_bit_depth_is_the_nearest_the_format_takes(
    fmt: str, depth: int | None, is_float: bool, expected: int | None
) -> None:
    from featherfoley.transcode import source_bit_depth

    assert source_bit_depth(fmt, depth, is_float) == expected
