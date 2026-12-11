"""Audio and peaks responses revalidate: a file saved over keeps its URL (file_id hashes the path)."""

from __future__ import annotations

import os
from pathlib import Path

from fastapi.testclient import TestClient
from featherfoley.api import create_app
from featherfoley.config import Config, LibraryConfig, PathsConfig
from featherfoley.indexer import index_single_file, run_indexer
from featherfoley.scan import compute_file_id
from featherfoley.store import SfxStore

from .conftest import FakeEmbedder, write_sine_wav


def _setup(tmp_path: Path) -> tuple[TestClient, Config, SfxStore, FakeEmbedder, Path, str]:
    lib = tmp_path / "sfx"
    wav = write_sine_wav(lib / "laser_zap.wav", freq_hz=660.0, duration_s=1.0)
    cfg = Config(
        library=LibraryConfig(roots=[str(lib)]),
        paths=PathsConfig(data_dir=str(tmp_path / "data")),
    )
    store = SfxStore(cfg.db_dir)
    emb = FakeEmbedder(embedding_dim=16)
    run_indexer(config=cfg, store=store, embedder=emb)
    client = TestClient(create_app(config=cfg, store=store, embedder=emb))
    return client, cfg, store, emb, wav, compute_file_id(wav)


def test_audio_revalidates_and_answers_304(tmp_path: Path) -> None:
    client, _cfg, _store, _emb, wav, fid = _setup(tmp_path)
    r = client.get(f"/api/audio/{fid}")
    assert r.status_code == 200
    assert r.headers["cache-control"] == "no-cache"
    assert r.headers["accept-ranges"] == "bytes"
    etag = r.headers["etag"]
    last_modified = r.headers["last-modified"]
    assert etag and last_modified

    r304 = client.get(f"/api/audio/{fid}", headers={"If-None-Match": etag})
    assert r304.status_code == 304
    assert r304.content == b""
    assert r304.headers["accept-ranges"] == "bytes"

    r304_date = client.get(f"/api/audio/{fid}", headers={"If-Modified-Since": last_modified})
    assert r304_date.status_code == 304

    # The file is saved over: same URL, new content, the old validators no longer match.
    before = r.content
    write_sine_wav(wav, freq_hz=220.0, duration_s=1.5)
    st = wav.stat()
    os.utime(wav, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
    r2 = client.get(f"/api/audio/{fid}", headers={"If-None-Match": etag})
    assert r2.status_code == 200
    assert r2.content != before
    assert r2.headers["etag"] != etag
    old_date = client.get(f"/api/audio/{fid}", headers={"If-Modified-Since": last_modified})
    assert old_date.status_code == 200


def test_peaks_revalidate_after_reindex(tmp_path: Path) -> None:
    client, cfg, store, emb, wav, fid = _setup(tmp_path)
    r = client.get(f"/api/peaks/{fid}")
    assert r.status_code == 200
    assert r.headers["cache-control"] == "no-cache"
    etag = r.headers["etag"]

    again = client.get(f"/api/peaks/{fid}", headers={"If-None-Match": etag})
    assert again.status_code == 304
    assert again.content == b""

    write_sine_wav(wav, freq_hz=220.0, duration_s=1.5, amplitude=0.9)
    st = wav.stat()
    os.utime(wav, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
    index_single_file(wav, cfg.library.roots[0], cfg, store, emb)

    r2 = client.get(f"/api/peaks/{fid}", headers={"If-None-Match": etag})
    assert r2.status_code == 200
    assert r2.headers["etag"] != etag
    assert r2.json()["peaks"] != r.json()["peaks"]


def test_old_or_odd_if_modified_since_dates_are_ignored(tmp_path: Path) -> None:
    client, _cfg, _store, _emb, _wav, fid = _setup(tmp_path)
    for date in ("Sun Nov  6 08:49:37 1900", "Sunday, 06-Nov-1900 08:49:37 GMT", "garbage"):
        assert (
            client.get(f"/api/audio/{fid}", headers={"If-Modified-Since": date}).status_code == 200
        )
