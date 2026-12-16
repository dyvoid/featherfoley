"""Tests for FastAPI endpoints (including HTTP Range streaming and transcoding), MCP tools, and real CLAP GPU determinism/fp16 parity."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import soundfile as sf
import torch
from fastapi.testclient import TestClient
from featherfoley.api import create_app
from featherfoley.config import Config, LibraryConfig, PathsConfig
from featherfoley.embed import ClapEmbedder
from featherfoley.ffmpeg import bundled_ffmpeg
from featherfoley.indexer import run_indexer
from featherfoley.scan import compute_file_id
from featherfoley.store import SfxStore

from .conftest import FakeEmbedder, set_user_data, write_sine_wav


def test_health_endpoint(tmp_path: Path) -> None:
    cfg = Config(
        library=LibraryConfig(roots=[str(tmp_path / "sfx")]),
        paths=PathsConfig(data_dir=str(tmp_path / "data")),
    )
    store = SfxStore(cfg.db_dir)
    app = create_app(config=cfg, store=store, embedder=FakeEmbedder(embedding_dim=16))
    client = TestClient(app)
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_fastapi_endpoints_range_and_transcode(tmp_path: Path) -> None:
    lib_root = tmp_path / "sfx"
    data_dir = tmp_path / "data"

    wav1 = write_sine_wav(lib_root / "SciFi" / "laser_zap_01.wav", freq_hz=660.0, duration_s=1.5)
    # Create an AIFF file with the bundled ffmpeg to test on-the-fly browser transcode fallback
    aiff_path = lib_root / "Foley" / "door_creak_02.aiff"
    aiff_path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            bundled_ffmpeg(),
            "-nostdin",
            "-y",
            "-v",
            "error",
            "-i",
            str(wav1),
            "-acodec",
            "pcm_s16be",
            str(aiff_path),
        ],
        check=True,
    )

    cfg = Config(
        library=LibraryConfig(roots=[str(lib_root)]),
        paths=PathsConfig(data_dir=str(data_dir)),
    )
    store = SfxStore(cfg.db_dir)
    embedder = FakeEmbedder(embedding_dim=16)
    run_indexer(config=cfg, store=store, embedder=embedder)

    app = create_app(config=cfg, store=store, embedder=embedder)
    # Library-root management is host-machine-only, so this client is loopback.
    client = TestClient(app, client=("127.0.0.1", 50000))

    # 1. Stats & Filters
    r_stats = client.post("/api/commands/stats")
    assert r_stats.status_code == 200
    assert r_stats.json()["stats"]["ok_files"] == 2

    r_filters = client.get("/api/filters")
    assert r_filters.status_code == 200
    assert "wav" in r_filters.json()["formats"]

    # 2. Search GET & POST
    r_search = client.get("/api/search", params={"q": "laser zap", "mode": "keyword_only"})
    assert r_search.status_code == 200
    results = r_search.json()["results"]
    assert len(results) >= 1
    wav1_id = compute_file_id(wav1)
    assert results[0]["file_id"] == wav1_id

    r_post = client.post("/api/search", json={"query": "laser", "k": 5, "mode": "hybrid"})
    assert r_post.status_code == 200
    assert r_post.json()["count"] >= 1

    # 3. File detail & user data update
    r_file = client.get(f"/api/files/{wav1_id}")
    assert r_file.status_code == 200
    assert r_file.json()["filename"] == "laser_zap_01.wav"

    set_user_data(client, wav1_id, True, ["laser", "weapon"], "Punchy")
    r_detail = client.get(f"/api/files/{wav1_id}").json()
    assert (r_detail["favorite"], r_detail["user_tags"], r_detail["note"]) == (
        True,
        ["laser", "weapon"],
        "Punchy",
    )

    # 4. Waveform peaks
    r_peaks = client.get(f"/api/peaks/{wav1_id}")
    assert r_peaks.status_code == 200
    assert len(r_peaks.json()["peaks"]) == 200

    # 5. Audio streaming with HTTP Range request
    r_range = client.get(f"/api/audio/{wav1_id}", headers={"Range": "bytes=0-1023"})
    assert r_range.status_code == 206
    assert r_range.headers["Accept-Ranges"] == "bytes"
    assert r_range.headers["Content-Range"].startswith("bytes 0-1023/")
    assert len(r_range.content) == 1024

    # 6. Audio streaming for AIFF triggers on-the-fly WAV transcoding + Range support
    aiff_id = compute_file_id(aiff_path)
    r_trans = client.get(f"/api/audio/{aiff_id}", headers={"Range": "bytes=0-511"})
    assert r_trans.status_code == 206
    assert r_trans.headers["content-type"].startswith("audio/wav")
    assert r_trans.content[:4] == b"RIFF"

    # 7. Find similar & upload reference
    r_sim = client.get(f"/api/similar/{wav1_id}")
    assert r_sim.status_code == 200
    assert r_sim.json()["count"] == 1

    with wav1.open("rb") as f_up:
        r_up = client.post(
            "/api/similar/upload",
            files={"file": ("ref.wav", f_up, "audio/wav")},
        )
    assert r_up.status_code == 200
    assert r_up.json()["count"] == 2

    # 8. Empty-query browse pagination & sort modes
    r_browse_p1 = client.post(
        "/api/search",
        json={"query": "", "k": 1, "offset": 0, "sort": "duration_asc"},
    )
    assert r_browse_p1.status_code == 200
    b1 = r_browse_p1.json()
    assert b1["total"] == 2
    assert b1["count"] == 1

    r_browse_p2 = client.post(
        "/api/search",
        json={"query": "", "k": 1, "offset": 1, "sort": "duration_asc"},
    )
    assert r_browse_p2.status_code == 200
    b2 = r_browse_p2.json()
    assert b2["total"] == 2
    assert b2["count"] == 1
    assert b1["results"][0]["file_id"] != b2["results"][0]["file_id"]
    assert b1["results"][0]["duration_s"] <= b2["results"][0]["duration_s"]

    # 9. Library root management & background indexing endpoints
    r_lib = client.get("/api/library")
    assert r_lib.status_code == 200
    assert len(r_lib.json()["roots"]) == 1
    assert r_lib.json()["missing_roots"] == []

    # Configured roots that no longer exist on disk are reported as missing.
    cfg.library.roots.append(str(tmp_path / "gone_sfx"))
    r_lib2 = client.get("/api/library")
    assert r_lib2.status_code == 200
    assert r_lib2.json()["missing_roots"] == [str(tmp_path / "gone_sfx").replace("\\", "/")]
    cfg.library.roots.pop()

    extra_root = tmp_path / "extra_sfx"
    write_sine_wav(extra_root / "UI" / "button_pop.wav", freq_hz=500.0, duration_s=0.4)
    r_add = client.post("/api/commands/roots_add", json={"path": str(extra_root)})
    assert r_add.status_code == 200
    assert len(r_add.json()["roots"]) == 2
    assert cfg.settings_file.is_file()

    r_rem = client.post("/api/commands/roots_remove", json={"path": str(extra_root)})
    assert r_rem.status_code == 200
    assert len(r_rem.json()["roots"]) == 1

    # 10. Save a loop of a library sound next to it, indexed right away
    looped_wav_tmp = tmp_path / "looped_export.wav"
    write_sine_wav(looped_wav_tmp, freq_hz=660.0, duration_s=1.0)
    save_params = {
        "folder": str(lib_root / "SciFi"),
        "name": "laser_zap_01.loop",
        "source_file_id": wav1_id,
        "loop": "true",
    }
    with looped_wav_tmp.open("rb") as f_loop:
        r_save = client.post(
            "/api/library/save",
            params=save_params,
            files={"file": ("laser_zap_01.loop.wav", f_loop, "audio/wav")},
        )
    assert r_save.status_code == 200
    saved_payload = r_save.json()
    assert saved_payload["saved"] is True
    saved_hit = saved_payload["hit"]
    assert saved_hit["filename"] == "laser_zap_01.loop.wav"
    # A re-lengthened save is a different sound: no favorite or user tags, only "loop".
    assert saved_hit["favorite"] is False
    assert saved_hit["user_tags"] == ["loop"]
    assert (lib_root / "SciFi" / "laser_zap_01.loop.wav").is_file()

    # A second save under the same name is numbered (_2) instead of colliding
    with looped_wav_tmp.open("rb") as f_loop2:
        r_save2 = client.post(
            "/api/library/save",
            params=save_params,
            files={"file": ("laser_zap_01.loop.wav", f_loop2, "audio/wav")},
        )
    assert r_save2.status_code == 200
    assert r_save2.json()["hit"]["filename"] == "laser_zap_01.loop_2.wav"


def _save_client(tmp_path: Path) -> tuple[TestClient, Path, Path, str, str]:
    lib_root = tmp_path / "sfx"
    wav = write_sine_wav(lib_root / "SciFi" / "zap.wav", freq_hz=660.0, duration_s=1.0)
    aiff = lib_root / "SciFi" / "door.aiff"
    subprocess.run(
        [bundled_ffmpeg(), "-nostdin", "-y", "-v", "error", "-i", str(wav), "-acodec", "pcm_s16be"]
        + [str(aiff)],
        check=True,
    )
    cfg = Config(
        library=LibraryConfig(roots=[str(lib_root)]),
        paths=PathsConfig(data_dir=str(tmp_path / "data")),
    )
    store = SfxStore(cfg.db_dir)
    embedder = FakeEmbedder(embedding_dim=16)
    run_indexer(config=cfg, store=store, embedder=embedder)
    client = TestClient(
        create_app(config=cfg, store=store, embedder=embedder), client=("127.0.0.1", 50000)
    )
    return client, wav, aiff, compute_file_id(wav), compute_file_id(aiff)


def _post_save(client: TestClient, folder: Path, tmp_path: Path, **params: str) -> Any:
    payload = tmp_path / "payload.wav"
    write_sine_wav(payload, freq_hz=440.0, duration_s=0.5)
    with payload.open("rb") as f:
        return client.post(
            "/api/library/save",
            params={"folder": str(folder), **params},
            files={"file": ("x.wav", f, "audio/wav")},
        )


def test_audio_range_header_edge_cases(tmp_path: Path) -> None:
    lib_root = tmp_path / "sfx"
    wav = write_sine_wav(lib_root / "tone.wav", duration_s=1.0)
    cfg = Config(
        library=LibraryConfig(roots=[str(lib_root)]),
        paths=PathsConfig(data_dir=str(tmp_path / "data")),
    )
    store = SfxStore(cfg.db_dir)
    embedder = FakeEmbedder(embedding_dim=16)
    run_indexer(config=cfg, store=store, embedder=embedder)
    client = TestClient(
        create_app(config=cfg, store=store, embedder=embedder), client=("127.0.0.1", 50000)
    )
    fid = compute_file_id(wav)
    size = wav.stat().st_size
    url = f"/api/audio/{fid}"

    for bad in ("bytes=-0", "bytes=5-2", "bytes=abc", "bytes=-abc", f"bytes={size}-"):
        assert client.get(url, headers={"Range": bad}).status_code == 416, bad

    r_suffix = client.get(url, headers={"Range": "bytes=-100"})
    assert r_suffix.status_code == 206
    assert r_suffix.headers["Content-Range"] == f"bytes {size - 100}-{size - 1}/{size}"
    assert len(r_suffix.content) == 100

    r_open = client.get(url, headers={"Range": "bytes=10-"})
    assert r_open.status_code == 206
    assert len(r_open.content) == size - 10

    r_past_end = client.get(url, headers={"Range": f"bytes=0-{size * 10}"})
    assert r_past_end.status_code == 206
    assert len(r_past_end.content) == size

    # Multi-range requests are served as the first range only.
    r_multi = client.get(url, headers={"Range": "bytes=0-9,20-29"})
    assert r_multi.status_code == 206
    assert len(r_multi.content) == 10


def test_library_save_custom_name(tmp_path: Path) -> None:
    client, wav, _aiff, wid, _aid = _save_client(tmp_path)
    d = wav.parent

    r = _post_save(client, wav.parent, tmp_path, name="My Take.WAV")
    assert r.status_code == 200
    assert r.json()["hit"]["filename"] == "My Take.wav"
    # Collision without overwrite auto-increments, and never touches the source.
    r = _post_save(client, wav.parent, tmp_path, name="My Take")
    assert r.json()["hit"]["filename"] == "My Take_2.wav"
    src_bytes = wav.read_bytes()
    r = _post_save(client, wav.parent, tmp_path, name="zap")
    assert r.json()["hit"]["filename"] == "zap_2.wav"
    assert wav.read_bytes() == src_bytes
    # Overwrite replaces the named file in place.
    r = _post_save(client, wav.parent, tmp_path, name="My Take", overwrite="true")
    assert r.json()["hit"]["filename"] == "My Take.wav"
    assert not (d / "My Take_3.wav").exists()

    # Traversal / junk is flattened into the source directory or rejected.
    r = _post_save(client, wav.parent, tmp_path, name="../../evil")
    assert r.status_code == 200
    assert Path(r.json()["hit"]["path"]).parent == d
    assert not (tmp_path / "evil.wav").exists()
    assert _post_save(client, wav.parent, tmp_path, name="..  ").status_code == 400
    assert _post_save(client, wav.parent, tmp_path, name="///").status_code == 400


@pytest.mark.parametrize("bad", ["CON", "nul", "COM1", "lpt9", "con.take", "Aux ", "COM\u00b9"])
def test_library_save_windows_reserved_names(tmp_path: Path, bad: str) -> None:
    client, wav, _aiff, wid, _aid = _save_client(tmp_path)
    r = _post_save(client, wav.parent, tmp_path, name=bad)
    assert r.status_code == 200
    stem = Path(r.json()["hit"]["filename"]).stem
    assert stem.split(".")[0].strip().upper() not in {
        "CON",
        "NUL",
        "COM1",
        "LPT9",
        "AUX",
        "COM\u00b9",
    }


def test_library_save_overwrite_never_writes_wav_into_non_wav_source(tmp_path: Path) -> None:
    client, _wav, aiff, _wid, aid = _save_client(tmp_path)
    before = aiff.read_bytes()
    # Overwriting under the AIFF's name writes a sibling .wav, never into the AIFF.
    r = _post_save(client, aiff.parent, tmp_path, overwrite="true", name="door", source_file_id=aid)
    assert r.status_code == 200
    assert r.json()["hit"]["filename"] == "door.wav"
    assert aiff.read_bytes() == before


def test_library_save_rejects_non_wav_payload(tmp_path: Path) -> None:
    client, wav, _aiff, wid, _aid = _save_client(tmp_path)
    before = wav.read_bytes()
    junk = {"file": ("x.wav", b"garbage" * 50, "audio/wav")}
    url = "/api/library/save"
    folder = str(wav.parent)
    r = client.post(url, params={"folder": folder, "name": "zap", "overwrite": "true"}, files=junk)
    assert r.status_code == 400
    assert wav.read_bytes() == before
    r = client.post(url, params={"folder": folder, "name": "junk"}, files=junk)
    assert r.status_code == 400
    assert not (wav.parent / "junk.wav").exists()
    assert not list(wav.parent.glob("*.tmp"))


def test_library_save_overwrite_keeps_target_user_data(tmp_path: Path) -> None:
    client, wav, _aiff, wid, _aid = _save_client(tmp_path)
    oid = _post_save(client, wav.parent, tmp_path, name="other").json()["hit"]["file_id"]
    set_user_data(client, oid, True, ["keep"], "mine")
    hit = _post_save(
        client,
        wav.parent,
        tmp_path,
        name="other",
        overwrite="true",
        source_file_id=wid,
        loop="true",
    ).json()["hit"]
    assert hit["file_id"] == oid
    assert hit["favorite"] is True
    assert hit["note"] == "mine"
    assert hit["user_tags"] == ["keep", "loop"]


def test_library_save_rejects_riff_header_with_junk_body(tmp_path: Path) -> None:
    client, wav, _aiff, wid, _aid = _save_client(tmp_path)
    before = wav.read_bytes()
    junk = b"RIFF\x00\x00\x00\x00WAVE" + b"x" * 100
    r = client.post(
        "/api/library/save",
        params={"folder": str(wav.parent), "name": "zap", "overwrite": "true"},
        files={"file": ("x.wav", junk, "audio/wav")},
    )
    assert r.status_code == 400
    assert wav.read_bytes() == before
    assert not list(wav.parent.glob("*.tmp"))


def test_library_save_ignores_orphan_target_user_data(tmp_path: Path) -> None:
    client, wav, _aiff, wid, _aid = _save_client(tmp_path)
    set_user_data(client, wid, False, ["src"], "srcnote")
    oid = _post_save(client, wav.parent, tmp_path, name="other").json()["hit"]["file_id"]
    set_user_data(client, oid, True, ["stale"], "stale")
    (wav.parent / "other.wav").unlink()
    hit = _post_save(
        client, wav.parent, tmp_path, name="other", source_file_id=wid, loop="true"
    ).json()["hit"]
    assert hit["note"] == ""
    assert hit["favorite"] is False
    assert hit["user_tags"] == ["loop"]


def test_library_save_long_name_is_bounded(tmp_path: Path) -> None:
    client, wav, _aiff, wid, _aid = _save_client(tmp_path)
    r = _post_save(client, wav.parent, tmp_path, name="a" * 600)
    assert r.status_code == 200
    assert len(Path(r.json()["hit"]["filename"]).name) <= 255


def test_library_save_refuses_folders_outside_the_library(tmp_path: Path) -> None:
    client, wav, _aiff, _wid, _aid = _save_client(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    assert _post_save(client, outside, tmp_path, name="x").status_code == 400
    assert not (outside / "x.wav").exists()
    assert _post_save(client, wav.parent / "nope", tmp_path, name="x").status_code == 404
    escape = wav.parent / ".." / ".." / "outside"
    assert _post_save(client, escape, tmp_path, name="x").status_code == 400


def _post_library_save(client: TestClient, tmp_path: Path, **params: str) -> Any:
    payload = tmp_path / "payload.wav"
    write_sine_wav(payload, freq_hz=440.0, duration_s=0.5)
    with payload.open("rb") as f:
        return client.post(
            "/api/library/save",
            params=params,
            files={"file": ("x.wav", f, "audio/wav")},
        )


def test_library_save_without_library_source(tmp_path: Path) -> None:
    client, wav, _aiff, wid, _aid = _save_client(tmp_path)
    folder = str(wav.parent)
    r = _post_library_save(client, tmp_path, folder=folder, name="fresh.wav")
    assert r.status_code == 200
    hit = r.json()["hit"]
    assert hit["filename"] == "fresh.wav"
    assert hit["user_tags"] == []
    # Collisions are numbered unless overwriting.
    r = _post_library_save(client, tmp_path, folder=folder, name="fresh")
    assert r.json()["hit"]["filename"] == "fresh_2.wav"
    r = _post_library_save(client, tmp_path, folder=folder, name="fresh", overwrite="true")
    assert r.json()["hit"]["filename"] == "fresh.wav"
    # A loop gets the "loop" tag but not the source's user data.
    set_user_data(client, wid, True, ["src"], "n")
    r = _post_library_save(
        client, tmp_path, folder=folder, name="zl", source_file_id=wid, loop="true"
    )
    hit = r.json()["hit"]
    assert hit["favorite"] is False
    assert hit["user_tags"] == ["loop"]
    assert _post_library_save(client, tmp_path, folder=folder, name="  ").status_code == 400
    outside = tmp_path / "outside"
    outside.mkdir()
    assert _post_library_save(client, tmp_path, folder=str(outside), name="x").status_code == 400


@pytest.mark.skipif(
    not torch.cuda.is_available(),
    reason="Real CLAP fp16 vs fp32 parity check requires CUDA GPU",
)
def test_real_clap_determinism_and_fp16_vs_fp32_agreement() -> None:
    sr = 48000
    t = np.arange(sr * 4, dtype=np.float32) / float(sr)
    window = (0.4 * np.sin(2.0 * np.pi * 220.0 * t) + 0.2 * np.cos(2.0 * np.pi * 550.0 * t)).astype(
        np.float32
    )

    emb_fp16 = ClapEmbedder(model_id="laion/larger_clap_general", precision="fp16", batch_size=4)
    assert emb_fp16.embedding_dim == 512

    # 1. Determinism check: embedding the same window twice returns identical vectors
    v1 = emb_fp16.embed_windows([window])[0]
    v2 = emb_fp16.embed_windows([window])[0]
    assert np.allclose(v1, v2, atol=1e-6), f"Max diff: {np.max(np.abs(v1 - v2))}"
    assert pytest.approx(float(np.linalg.norm(v1)), rel=1e-4) == 1.0

    # 2. Query embedding determinism & LRU cache
    q1 = emb_fp16.embed_text("slow wooden floor creak")
    q2 = emb_fp16.embed_text("slow wooden floor creak")
    assert np.array_equal(q1, q2)
    assert pytest.approx(float(np.linalg.norm(q1)), rel=1e-4) == 1.0

    # 3. fp16 vs fp32 cosine similarity check (Section 12 item 2)
    emb_fp32 = ClapEmbedder(model_id="laion/larger_clap_general", precision="fp32", batch_size=4)
    v_fp32 = emb_fp32.embed_windows([window])[0]
    q_fp32 = emb_fp32.embed_text("slow wooden floor creak")

    audio_cos = float(np.dot(v1, v_fp32))
    text_cos = float(np.dot(q1, q_fp32))
    assert audio_cos > 0.999, f"fp16 vs fp32 audio cosine similarity too low: {audio_cos}"
    assert text_cos > 0.999, f"fp16 vs fp32 text cosine similarity too low: {text_cos}"


@pytest.mark.parametrize(
    ("params", "ext", "sf_format"),
    [
        ({"format": "flac", "bit_depth": "24"}, ".flac", "FLAC"),
        ({"format": "mp3", "bitrate": "192"}, ".mp3", "MP3"),
        ({"format": "ogg", "bitrate": "128"}, ".ogg", "OGG"),
        ({"format": "wav", "bit_depth": "16"}, ".wav", "WAV"),
    ],
)
def test_library_save_encodes_requested_format(
    tmp_path: Path, params: dict[str, str], ext: str, sf_format: str
) -> None:
    client, wav, _aiff, wid, _aid = _save_client(tmp_path)
    r = _post_save(client, wav.parent, tmp_path, name="take.wav", **params)
    assert r.status_code == 200, r.text
    hit = r.json()["hit"]
    assert hit["filename"] == f"take{ext}"
    out = wav.parent / f"take{ext}"
    info = sf.info(str(out))
    assert info.format == sf_format
    if params.get("bit_depth") == "16":
        assert info.subtype == "PCM_16"
    assert not list(wav.parent.glob("*.tmp"))


def test_library_save_rejects_unknown_format_options(tmp_path: Path) -> None:
    client, wav, _aiff, wid, _aid = _save_client(tmp_path)
    assert _post_save(client, wav.parent, tmp_path, name="x", format="aac").status_code == 400
    assert (
        _post_save(
            client, wav.parent, tmp_path, name="x", format="flac", bit_depth="32"
        ).status_code
        == 400
    )
    assert (
        _post_save(client, wav.parent, tmp_path, name="x", format="mp3", bitrate="999").status_code
        == 400
    )
    assert not (wav.parent / "x.wav").exists()


def test_transcode_endpoint_returns_encoded_audio(tmp_path: Path) -> None:
    client, _wav, _aiff, _wid, _aid = _save_client(tmp_path)
    payload = write_sine_wav(tmp_path / "p.wav", freq_hz=440.0, duration_s=0.5)
    with payload.open("rb") as f:
        r = client.post(
            "/api/transcode",
            params={"format": "flac", "bit_depth": "16"},
            files={"file": ("x.wav", f, "audio/wav")},
        )
    assert r.status_code == 200
    assert r.headers["content-type"] == "audio/flac"
    assert r.content[:4] == b"fLaC"
    junk = client.post(
        "/api/transcode",
        params={"format": "mp3"},
        files={"file": ("x.wav", b"garbage" * 50, "audio/wav")},
    )
    assert junk.status_code == 400


def test_removing_a_nested_root_keeps_files_of_the_remaining_root(tmp_path: Path) -> None:
    lib_root = tmp_path / "sfx"
    nested = lib_root / "Trains"
    outer_wav = write_sine_wav(lib_root / "rain_on_roof.wav")
    nested_wav = write_sine_wav(nested / "train_pass_by.wav", freq_hz=300.0)
    cfg = Config(
        library=LibraryConfig(roots=[str(lib_root), str(nested)]),
        paths=PathsConfig(data_dir=str(tmp_path / "data")),
    )
    store = SfxStore(cfg.db_dir)
    embedder = FakeEmbedder(embedding_dim=16)
    run_indexer(config=cfg, store=store, embedder=embedder)
    client = TestClient(
        create_app(config=cfg, store=store, embedder=embedder), client=("127.0.0.1", 50000)
    )

    # The outer root still covers the nested folder: nothing may be dropped.
    r = client.post("/api/commands/roots_remove", json={"path": str(nested)})
    assert r.status_code == 200
    assert r.json()["removed_files"] == 0
    assert client.get("/api/library").json()["stats"]["ok_files"] == 2

    # Removing the outer root while the nested one stays keeps only the nested files.
    cfg.save_library_roots([str(lib_root), str(nested)])
    r = client.post("/api/commands/roots_remove", json={"path": str(lib_root)})
    assert r.json()["removed_files"] == 1
    assert client.get(f"/api/files/{compute_file_id(nested_wav)}").status_code == 200
    assert client.get(f"/api/files/{compute_file_id(outer_wav)}").status_code == 404


def _remote_app_clients(tmp_path: Path) -> tuple[TestClient, TestClient]:
    """(host-machine client, LAN client) for the same app."""
    lib_root = tmp_path / "sfx"
    write_sine_wav(lib_root / "a.wav", freq_hz=440.0, duration_s=0.5)
    cfg = Config(
        library=LibraryConfig(roots=[str(lib_root)]),
        paths=PathsConfig(data_dir=str(tmp_path / "data")),
    )
    store = SfxStore(cfg.db_dir)
    app = create_app(config=cfg, store=store, embedder=FakeEmbedder(embedding_dim=16))
    return (
        TestClient(app, client=("127.0.0.1", 50000)),
        TestClient(app, client=("192.168.1.50", 50000)),
    )


def test_library_reports_is_local(tmp_path: Path) -> None:
    local, lan = _remote_app_clients(tmp_path)
    assert local.get("/api/library").json()["is_local"] is True
    assert lan.get("/api/library").json()["is_local"] is False


def test_host_only_endpoints_refuse_lan_clients(tmp_path: Path) -> None:
    local, lan = _remote_app_clients(tmp_path)
    extra = tmp_path / "other"
    extra.mkdir()
    # Library changes go through the command endpoint, which is host-only as a whole.
    for name, params in (
        ("roots_add", {"path": str(extra)}),
        ("roots_remove", {"path": str(extra)}),
        ("rescan", {}),
        ("favorite", {"sounds": ["whatever"]}),
        ("tag", {"sounds": ["whatever"], "add": ["x"]}),
        ("note", {"sound": "whatever", "note": "x"}),
    ):
        assert lan.post(f"/api/commands/{name}", json=params).status_code == 403
    assert lan.post("/api/library/pick-folder").status_code == 403
    assert lan.post("/api/files/whatever/reveal").status_code == 403
    # Writes to the library (saved audio, favorites, tags, notes) are host-only too.
    wav = {"file": ("x.wav", b"RIFF", "audio/wav")}
    assert lan.post("/api/library/save?folder=x&name=y", files=wav).status_code == 403
    # Nothing was changed by the refused calls, and the host machine still can.
    assert len(local.get("/api/library").json()["roots"]) == 1
    assert local.post("/api/commands/roots_add", json={"path": str(extra)}).status_code == 200


def test_lan_clients_can_still_search_and_stream(tmp_path: Path) -> None:
    local, lan = _remote_app_clients(tmp_path)
    run_indexer(
        config=local.app.state.config,  # type: ignore[attr-defined]
        store=local.app.state.store,  # type: ignore[attr-defined]
        embedder=FakeEmbedder(embedding_dim=16),
    )
    hits = lan.post(
        "/api/search",
        json={"query": "tone"},
        headers={"Origin": "http://192.168.1.10:8765", "Host": "192.168.1.10:8765"},
    )
    assert hits.status_code == 200
    fid = hits.json()["results"][0]["file_id"]
    assert lan.get(f"/api/audio/{fid}", headers={"Range": "bytes=0-99"}).status_code == 206


def test_origin_guard_allows_own_origin_and_blocks_cross_site(tmp_path: Path) -> None:
    _, lan = _remote_app_clients(tmp_path)
    body = {"query": "x"}
    own = lan.post(
        "/api/search",
        json=body,
        headers={"Origin": "http://192.168.1.10:8765", "Host": "192.168.1.10:8765"},
    )
    assert own.status_code != 403
    loopback = lan.post("/api/search", json=body, headers={"Origin": "http://localhost:8765"})
    assert loopback.status_code != 403
    cross = lan.post(
        "/api/search",
        json=body,
        headers={"Origin": "https://evil.example", "Host": "192.168.1.10:8765"},
    )
    assert cross.status_code == 403
    # Same host, different port is a different origin.
    other_port = lan.post(
        "/api/search",
        json=body,
        headers={"Origin": "http://192.168.1.10:9999", "Host": "192.168.1.10:8765"},
    )
    assert other_port.status_code == 403
    # Non-browser callers send no Origin and are unaffected.
    assert lan.post("/api/search", json=body).status_code != 403
    # IPv6 LAN address, as the browser writes it (brackets in both headers).
    ipv6 = lan.post(
        "/api/search",
        json=body,
        headers={"Origin": "http://[fd00::10]:8765", "Host": "[fd00::10]:8765"},
    )
    assert ipv6.status_code != 403


def test_dns_rebinding_can_neither_read_nor_write(tmp_path: Path) -> None:
    """A rebound page names its own domain in Host: nothing answers it, reads included (ADR 0037).
    The Origin rule still holds on its own: only IP-addressed pages may mutate."""
    local, lan = _remote_app_clients(tmp_path)
    extra = tmp_path / "other"
    extra.mkdir()
    rebound = {"Origin": "http://evil.example:8765", "Host": "evil.example:8765"}
    # From the host machine (the browser's TCP peer is loopback) and over the LAN.
    r = local.post("/api/commands/roots_add", json={"path": str(extra)}, headers=rebound)
    assert r.status_code == 421
    assert lan.post("/api/search", json={"query": "x"}, headers=rebound).status_code == 421
    for path in ("/api/library", "/api/search?q=x", "/api/health", "/api/folders"):
        assert local.get(path, headers={"Host": "evil.example:8765"}).status_code == 421, path
    assert local.get("/api/library", headers={"Host": "evil.example."}).status_code == 421
    assert len(local.get("/api/library").json()["roots"]) == 1
    # Loopback names, IP addresses and the machine's own name still answer.
    for host in ("localhost:8765", "127.0.0.1:8765", "[::1]:8765", "192.168.1.10:8765"):
        assert local.get("/api/library", headers={"Host": host}).status_code == 200, host
    # A rebound Origin with an allowed Host is still no same-origin page.
    by_ip = {"Origin": "http://evil.example:8765", "Host": "192.168.1.10:8765"}
    assert lan.post("/api/search", json={"query": "x"}, headers=by_ip).status_code == 403


def test_other_localhost_pages_cannot_drive_the_api(tmp_path: Path) -> None:
    """Another web app on some localhost port may read audio (CORS GET) but not change anything;
    this server's own page and the dev server's proxy may."""
    local, _ = _remote_app_clients(tmp_path)
    extra = tmp_path / "other"
    extra.mkdir()
    add = {"path": str(extra)}
    other = {"Origin": "http://localhost:3000"}
    assert local.post("/api/commands/roots_add", json=add, headers=other).status_code == 403
    pre = local.options(
        "/api/commands/roots_add",
        headers={**other, "Access-Control-Request-Method": "POST"},
    )
    assert pre.status_code == 400  # the browser never sends the POST
    read = local.get("/api/library", headers=other)
    assert read.headers.get("access-control-allow-origin") == "http://localhost:3000"
    own = {"Origin": "http://127.0.0.1:8765"}
    assert local.post("/api/commands/stats", json={}, headers=own).status_code == 200
    # Vite's default port is any project's: the dev server's proxy presents its page as ours.
    dev = {"Origin": "http://localhost:5173"}
    assert local.post("/api/commands/stats", json={}, headers=dev).status_code == 403


def test_read_routes_answer_like_the_commands(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Sound detail, find-similar and the library panel come from the shared commands."""
    local, lan = _remote_app_clients(tmp_path)
    run_indexer(
        config=local.app.state.config,  # type: ignore[attr-defined]
        store=local.app.state.store,  # type: ignore[attr-defined]
        embedder=FakeEmbedder(embedding_dim=16),
    )
    fid = compute_file_id(tmp_path / "sfx" / "a.wav")
    detail = lan.get(f"/api/files/{fid}")
    assert detail.status_code == 200
    assert detail.json() == local.post("/api/commands/detail", json={"sound": fid}).json()
    assert lan.get("/api/files/nope").json()["detail"] == "Sound not found: nope"

    assert lan.get(f"/api/similar/{fid}").status_code == 200
    # Any audio file on the host's disk works for the CLI, but the route takes library sounds:
    # a one-segment reference that names a file next to the server's working folder.
    write_sine_wav(tmp_path / "elsewhere" / "b.wav")
    monkeypatch.chdir(tmp_path / "elsewhere")
    r = lan.get("/api/similar/b.wav")
    assert r.status_code == 404
    assert r.json()["detail"] == "Sound not found: b.wav"


def test_root_commands_refuse_blank_and_unknown_paths(tmp_path: Path) -> None:
    local, _ = _remote_app_clients(tmp_path)
    assert local.post("/api/commands/roots_add", json={"path": "   "}).status_code == 400
    r = local.post("/api/commands/roots_remove", json={"path": str(tmp_path / "nowhere")})
    assert r.status_code == 404
    assert len(local.get("/api/library").json()["roots"]) == 1


def test_search_route_pages_and_filters_like_the_search_command(tmp_path: Path) -> None:
    """The web search route and the `search` command share one implementation: the same hits,
    paging, sort, folder filter and argument checks."""
    local, lan = _remote_app_clients(tmp_path)
    lib = tmp_path / "sfx"
    write_sine_wav(lib / "Doors" / "door_tone.wav", freq_hz=220.0, duration_s=1.0)
    write_sine_wav(lib / "Doors" / "door_tone_long.wav", freq_hz=330.0, duration_s=2.0)
    run_indexer(
        config=local.app.state.config,  # type: ignore[attr-defined]
        store=local.app.state.store,  # type: ignore[attr-defined]
        embedder=FakeEmbedder(embedding_dim=16),
    )
    params = {"k": 1, "offset": 1, "mode": "keyword_only", "sort": "duration_desc"}
    route = lan.post("/api/search", json={"query": "door", **params}).json()
    cmd = local.post("/api/commands/search", json={"queries": ["door"], **params}).json()
    page = cmd["searches"][0]
    assert (route["offset"], route["count"], route["total"]) == (1, 1, 2)
    assert (page["offset"], page["count"], page["total"]) == (1, 1, 2)
    assert route["results"][0]["file_id"] == page["results"][0]["file_id"]
    assert route["results"][0]["filename"] == "door_tone.wav"  # the shorter one, second

    # A folder filter, a format written the CLI's way (".WAV") and a blank query (filters alone).
    folder = (lib / "Doors").as_posix()
    by_folder = lan.post("/api/search", json={"folders": [folder], "format": ".WAV"}).json()
    assert by_folder["total"] == 2
    assert lan.get("/api/search", params={"folder": folder}).json()["total"] == 2

    # Arguments the command refuses, the route refuses too, with the command's message.
    bad = lan.post("/api/search", json={"query": "x", "min_duration": 3, "max_duration": 1})
    assert bad.status_code == 400
    assert "min_duration is above max_duration" in bad.json()["detail"]
    assert lan.post("/api/search", json={"query": "x", "k": 0}).status_code == 400
    assert lan.get("/api/search", params={"q": "x", "min_loop": 2}).status_code == 400
    # A field name the command does not have is refused rather than silently dropped.
    assert lan.post("/api/search", json={"query": "x", "formats": ["wav"]}).status_code == 400


def test_responses_cannot_be_framed_or_sniffed(tmp_path: Path) -> None:
    local, lan = _remote_app_clients(tmp_path)
    for r in (local.get("/api/library"), lan.get("/api/files/nope")):
        assert r.headers["x-frame-options"] == "DENY"
        assert r.headers["content-security-policy"] == "frame-ancestors 'none'"
        assert r.headers["x-content-type-options"] == "nosniff"


def test_only_the_ui_peaks_size_is_cached(tmp_path: Path) -> None:
    local, lan = _remote_app_clients(tmp_path)
    run_indexer(
        config=local.app.state.config,  # type: ignore[attr-defined]
        store=local.app.state.store,  # type: ignore[attr-defined]
        embedder=FakeEmbedder(embedding_dim=16),
    )
    fid = compute_file_id(tmp_path / "sfx" / "a.wav")
    peaks_dir = tmp_path / "data" / "peaks"
    assert len(lan.get(f"/api/peaks/{fid}").json()["peaks"]) == 200
    assert [p.name for p in peaks_dir.glob("*.json")] == [f"{fid}.json"]
    for bins in (64, 300, 2000):
        r = lan.get(f"/api/peaks/{fid}?bins={bins}")
        assert r.status_code == 200 and len(r.json()["peaks"]) == bins
    assert [p.name for p in peaks_dir.glob("*.json")] == [f"{fid}.json"]


def test_refusals_carry_the_security_headers_too(tmp_path: Path) -> None:
    local, _ = _remote_app_clients(tmp_path)
    rebound = local.get("/api/library", headers={"Host": "evil.example:8765"})
    cross = local.post("/api/commands/stats", json={}, headers={"Origin": "https://evil.example"})
    for r in (rebound, cross):
        assert r.status_code in (403, 421)
        assert r.headers["x-frame-options"] == "DENY"
