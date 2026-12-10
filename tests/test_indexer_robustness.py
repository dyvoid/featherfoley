"""The index run against files saved while it scans, and against a model that fails on a file."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt
import pytest
from featherfoley import indexer
from featherfoley.config import Config, IndexingConfig, LibraryConfig, PathsConfig
from featherfoley.indexer import index_single_file, run_indexer
from featherfoley.model_worker import ModelProcessDied
from featherfoley.scan import normalize_path
from featherfoley.store import SfxStore

from .conftest import FakeEmbedder, write_sine_wav


def _config(tmp_path: Path, lib_root: Path) -> Config:
    return Config(
        library=LibraryConfig(roots=[str(lib_root)]),
        paths=PathsConfig(data_dir=str(tmp_path / "data")),
        indexing=IndexingConfig(decode_workers=1, commit_every_files=2),
    )


def test_file_saved_during_the_walk_is_not_marked_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lib_root = tmp_path / "library"
    write_sine_wav(lib_root / "a.wav", freq_hz=200.0, duration_s=1.0)
    cfg = _config(tmp_path, lib_root)
    store = SfxStore(cfg.db_dir)
    embedder = FakeEmbedder(embedding_dim=16)
    run_indexer(config=cfg, store=store, embedder=embedder)

    real_walk = indexer.walk_roots
    saved = lib_root / "saved.wav"

    def walk_then_save(*args: Any, **kwargs: Any) -> Any:
        # The walk has passed the folder when the Studio saves into it and indexes the file.
        found = real_walk(*args, **kwargs)
        write_sine_wav(saved, freq_hz=300.0, duration_s=1.0)
        index_single_file(
            path=normalize_path(saved),
            root=normalize_path(lib_root),
            config=cfg,
            store=store,
            embedder=embedder,
        )
        return found

    monkeypatch.setattr(indexer, "walk_roots", walk_then_save)
    stats = run_indexer(config=cfg, store=store, embedder=embedder)

    assert stats.marked_missing == 0
    assert store.get_library_stats()["ok_files"] == 2


class _FailingEmbedder(FakeEmbedder):
    """Fails on the calls listed in `fail_on` (counted from 1), with `error`."""

    def __init__(self, fail_on: set[int] | None, error: type[Exception]) -> None:
        super().__init__(embedding_dim=16)
        self.fail_on = fail_on
        self.error = error
        self.calls = 0

    def embed_windows(self, windows: Sequence[npt.NDArray[np.float32]]) -> npt.NDArray[np.float32]:
        self.calls += 1
        if self.fail_on is None or self.calls in self.fail_on:
            raise self.error("model failed")
        return super().embed_windows(windows)


def _three_files(tmp_path: Path) -> Config:
    lib_root = tmp_path / "library"
    for i in range(3):
        write_sine_wav(lib_root / f"s{i}.wav", freq_hz=200.0 + 100 * i, duration_s=1.0)
    return _config(tmp_path, lib_root)


def test_a_file_the_model_cannot_embed_is_an_error_row(tmp_path: Path) -> None:
    cfg = _three_files(tmp_path)
    store = SfxStore(cfg.db_dir)
    stats = run_indexer(config=cfg, store=store, embedder=_FailingEmbedder({2}, RuntimeError))
    assert stats.indexed_ok == 2
    assert stats.indexed_errors == 1
    library = store.get_library_stats()
    assert library["ok_files"] == 2


def test_a_model_process_that_dies_once_is_retried(tmp_path: Path) -> None:
    cfg = _three_files(tmp_path)
    store = SfxStore(cfg.db_dir)
    embedder = _FailingEmbedder({2}, ModelProcessDied)
    stats = run_indexer(config=cfg, store=store, embedder=embedder)
    assert stats.indexed_ok == 3
    assert stats.indexed_errors == 0


def test_a_model_that_fails_every_file_stops_the_run(tmp_path: Path) -> None:
    cfg = _three_files(tmp_path)
    store = SfxStore(cfg.db_dir)
    with pytest.raises(RuntimeError, match="files in a row"):
        run_indexer(config=cfg, store=store, embedder=_FailingEmbedder(None, RuntimeError))
