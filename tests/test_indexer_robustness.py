"""The index run against files saved while it scans."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from featherfoley import indexer
from featherfoley.config import Config, IndexingConfig, LibraryConfig, PathsConfig
from featherfoley.indexer import index_single_file, run_indexer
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
