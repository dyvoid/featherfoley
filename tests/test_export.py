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
