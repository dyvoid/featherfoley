"""A folder, linked folder or file that is offline keeps its sounds in the index; a deleted one
does not."""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any

import pytest
from featherfoley import indexer, scan
from featherfoley.config import Config, IndexingConfig, LibraryConfig, PathsConfig
from featherfoley.indexer import IndexStats, run_indexer
from featherfoley.scan import normalize_path
from featherfoley.store import SfxStore

from .conftest import FakeEmbedder, write_sine_wav


def _config(tmp_path: Path, *roots: Path) -> Config:
    return Config(
        library=LibraryConfig(roots=[str(r) for r in roots]),
        paths=PathsConfig(data_dir=str(tmp_path / "data")),
        indexing=IndexingConfig(decode_workers=1),
    )


class IndexedLibrary:
    """An indexed two-folder library: a.wav and b.wav in `near`, c.wav in `far`."""

    def __init__(self, tmp_path: Path) -> None:
        self.near, self.far = tmp_path / "near", tmp_path / "far"
        write_sine_wav(self.near / "a.wav", freq_hz=200.0, duration_s=0.5)
        write_sine_wav(self.near / "b.wav", freq_hz=300.0, duration_s=0.5)
        write_sine_wav(self.far / "c.wav", freq_hz=400.0, duration_s=0.5)
        self.cfg = _config(tmp_path, self.near, self.far)
        self.store = SfxStore(self.cfg.db_dir)
        self.index()

    def index(self, **kwargs: Any) -> IndexStats:
        return run_indexer(self.cfg, self.store, FakeEmbedder(), **kwargs)


@pytest.fixture(name="lib")
def lib_fixture(tmp_path: Path) -> IndexedLibrary:
    return IndexedLibrary(tmp_path)


def test_a_folder_that_comes_online_during_the_scan_is_not_indexed_again(
    lib: IndexedLibrary, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = os.path.isdir
    far = normalize_path(lib.far)
    monkeypatch.setattr(os.path, "isdir", lambda p: normalize_path(str(p)) != far and real(p))
    stats = lib.index()
    assert stats.offline_roots == [far]
    assert (stats.to_index_count, stats.marked_missing) == (0, 0)


def test_a_folder_that_drops_out_during_the_walk_keeps_its_sounds(
    lib: IndexedLibrary, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_sine_wav(lib.far / "sub" / "d.wav", freq_hz=450.0, duration_s=0.5)
    lib.index()
    real_walk = indexer.walk_roots

    def walk(*args: Any, **kwargs: Any) -> Any:
        found = [f for f in real_walk(*args, **kwargs) if not f.path.endswith("d.wav")]
        shutil.move(lib.far, lib.far.with_name("unplugged"))
        return found

    monkeypatch.setattr(indexer, "walk_roots", walk)
    assert lib.index().marked_missing == 0


def test_a_listed_file_that_cannot_be_read_is_kept(
    lib: IndexedLibrary, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = os.stat

    def stat(path: Any, *args: Any, **kwargs: Any) -> os.stat_result:
        if str(path).endswith("b.wav"):
            raise OSError("The device is not ready")
        return real(path, *args, **kwargs)

    monkeypatch.setattr(scan.os, "stat", stat)
    assert lib.index().marked_missing == 0


def test_a_linked_folder_on_an_offline_drive_keeps_its_sounds(
    tmp_path: Path, lib: IndexedLibrary
) -> None:
    drive = tmp_path / "drive"
    write_sine_wav(drive / "pack" / "e.wav", freq_hz=700.0, duration_s=0.5)
    try:
        (lib.near / "linked").symlink_to(drive, target_is_directory=True)
    except OSError:
        pytest.skip("no permission to make links")
    assert lib.index().indexed_ok == 1
    shutil.move(drive, tmp_path / "unplugged")
    assert lib.index().marked_missing == 0
    # Removing the link itself removes its sounds.
    (lib.near / "linked").unlink()
    assert lib.index().marked_missing == 1


def test_a_deleted_folder_is_still_missing(lib: IndexedLibrary) -> None:
    write_sine_wav(lib.near / "x" / "y" / "f.wav", freq_hz=700.0, duration_s=0.5)
    lib.index()
    shutil.rmtree(lib.near / "x")
    assert lib.index().marked_missing == 1
