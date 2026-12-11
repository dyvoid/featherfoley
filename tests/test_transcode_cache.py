"""The transcode cache evicts least-recently-used files by count and by bytes."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from featherfoley import api


def _make(d: Path, name: str, size: int, mtime: float) -> Path:
    p = d / name
    p.write_bytes(b"x" * size)
    os.utime(p, (mtime, mtime))
    return p


def test_prune_by_count_evicts_oldest_used(tmp_path: Path) -> None:
    files = [_make(tmp_path, f"f{i}.wav", 10, 1000 + i) for i in range(5)]
    api._prune_transcode_cache(tmp_path, max_files=3)
    assert [p.exists() for p in files] == [False, False, True, True, True]


def test_prune_by_bytes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(api, "TRANSCODE_CACHE_MAX_BYTES", 250)
    files = [_make(tmp_path, f"f{i}.wav", 100, 1000 + i) for i in range(4)]
    api._prune_transcode_cache(tmp_path, max_files=100)
    assert [p.exists() for p in files] == [False, False, True, True]


def test_prune_never_deletes_the_served_file(tmp_path: Path) -> None:
    old = _make(tmp_path, "served.wav", 10, 1000)
    others = [_make(tmp_path, f"f{i}.wav", 10, 2000 + i) for i in range(3)]
    api._prune_transcode_cache(tmp_path, max_files=2, keep=old)
    assert old.exists()
    assert [p.exists() for p in others] == [False, False, True]


def test_prune_tolerates_a_file_vanishing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    files = [_make(tmp_path, f"f{i}.wav", 10, 1000 + i) for i in range(4)]
    real_stat = Path.stat
    gone = files[1]

    def flaky(self: Path, *a: object, **k: object) -> os.stat_result:
        if self == gone:
            raise FileNotFoundError(str(self))
        return real_stat(self, *a, **k)  # type: ignore[arg-type]

    monkeypatch.setattr(Path, "stat", flaky)
    api._prune_transcode_cache(tmp_path, max_files=2)
    monkeypatch.undo()
    assert files[3].exists() and files[2].exists()
    assert not files[0].exists()


def test_cache_hit_touches_the_file(tmp_path: Path) -> None:
    row = {"file_id": "abc", "mtime_ns": 7, "path": "x", "channels": 1}
    cached = tmp_path / "abc_7.wav"
    cached.write_bytes(b"x" * 100)
    os.utime(cached, (1000, 1000))
    assert api._ensure_transcoded_wav(row, tmp_path) == cached
    assert cached.stat().st_mtime > 1_000_000


def test_cache_hit_keeps_a_recent_mtime_so_the_etag_holds(tmp_path: Path) -> None:
    row = {"file_id": "abc", "mtime_ns": 7, "path": "x", "channels": 1}
    cached = tmp_path / "abc_7.wav"
    cached.write_bytes(b"x" * 100)
    before = cached.stat().st_mtime_ns
    assert api._ensure_transcoded_wav(row, tmp_path) == cached
    assert cached.stat().st_mtime_ns == before
