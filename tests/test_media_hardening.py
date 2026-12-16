"""Untrusted audio: no container tricks, no unbounded decodes, no tool output to clients."""

from __future__ import annotations

import struct
import tempfile
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient
from featherfoley.api import create_app
from featherfoley.config import Config, LibraryConfig, PathsConfig
from featherfoley.decode import DecodeError, decode_audio_planar_probed, probe_audio

from .conftest import FakeEmbedder, write_sine_wav


def _lan_client(tmp_path: Path) -> TestClient:
    cfg = Config(library=LibraryConfig(roots=[]), paths=PathsConfig(data_dir=str(tmp_path / "d")))
    app = create_app(config=cfg, embedder=FakeEmbedder(embedding_dim=16))
    return TestClient(app, client=("192.168.1.50", 5000))


def _wav_at(rate: int, frames: int = 1024) -> bytes:
    """An 8-bit mono WAV declaring `rate`."""
    data = bytes([128]) * frames
    fmt = struct.pack("<IHHIIHH", 16, 1, 1, rate, rate, 1, 8)
    return (
        b"RIFF"
        + struct.pack("<I", 36 + frames)
        + b"WAVEfmt "
        + fmt
        + b"data"
        + struct.pack("<I", frames)
        + data
    )


def test_a_concat_list_disguised_as_audio_opens_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # ffmpeg would follow a path relative to the list itself: the upload's temp folder.
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    write_sine_wav(tmp_path / "private" / "take.wav", duration_s=0.5)
    client = _lan_client(tmp_path)
    listing = b"ffconcat version 1.0\nfile private/take.wav\n"
    r = client.post("/api/fx/sources/file?name=x.mp3", content=listing)
    assert r.status_code == 422, r.text
    r = client.post("/api/similar/upload?k=1", files={"file": ("x.mp3", listing, "audio/mpeg")})
    assert r.status_code == 400, r.text


def test_a_tiny_file_declaring_a_tiny_rate_is_refused_not_expanded(tmp_path: Path) -> None:
    client = _lan_client(tmp_path)
    wav = _wav_at(1)
    assert client.post("/api/fx/sources/file?name=x.wav", content=wav).status_code == 422
    files = {"file": ("x.wav", wav, "audio/wav")}
    assert client.post("/api/similar/upload?k=1", files=files).status_code == 400
    r = client.post("/api/transcode?format=wav&bit_depth=24&sample_rate=48000", files=files)
    assert r.status_code == 400 and len(r.content) < 1000
    # A real low rate still works.
    ok = client.post(
        "/api/transcode?format=wav&bit_depth=16", files={"file": ("x.wav", _wav_at(8000))}
    )
    assert ok.status_code == 200 and ok.content[:4] == b"RIFF"


def test_a_decode_stops_at_its_cap(tmp_path: Path) -> None:
    path = write_sine_wav(tmp_path / "long.wav", duration_s=2.0)
    with pytest.raises(DecodeError, match="more data"):
        decode_audio_planar_probed(path, max_bytes=1000)
    audio, probe = decode_audio_planar_probed(path)
    assert audio.shape[1] == 96000 and probe.sample_rate == 48000


def test_decode_errors_name_no_paths_to_clients(tmp_path: Path) -> None:
    client = _lan_client(tmp_path)
    r = client.post("/api/fx/sources/file?name=x.wav", content=b"RIFF" + b"\0" * 200)
    assert r.status_code == 422
    assert "sfx-fx-" not in r.text and "/tmp" not in r.text and "ffmpeg" not in r.text.lower()


def test_probe_refuses_impossible_shapes(tmp_path: Path) -> None:
    bad = tmp_path / "bad.wav"
    bad.write_bytes(_wav_at(1))
    with pytest.raises(DecodeError, match="sample rate"):
        probe_audio(bad)
    assert np.isfinite(probe_audio(write_sine_wav(tmp_path / "ok.wav")).duration_s)
