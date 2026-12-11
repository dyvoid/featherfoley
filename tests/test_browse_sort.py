"""Browse sorts are total orders, so pages over ties neither skip nor repeat."""

from __future__ import annotations

from pathlib import Path

import pytest
from featherfoley.config import Config, LibraryConfig, PathsConfig
from featherfoley.indexer import run_indexer
from featherfoley.scan import compute_file_id
from featherfoley.store import SfxStore

from .conftest import FakeEmbedder, write_sine_wav


@pytest.mark.parametrize("sort", ["lufs_asc", "lufs_desc"])
def test_lufs_ties_break_by_filename(tmp_path: Path, sort: str) -> None:
    lib = tmp_path / "sfx"
    names = ["d", "b", "e", "a", "c"]
    paths = {n: write_sine_wav(lib / f"{n}.wav") for n in names}  # identical audio: tied LUFS
    cfg = Config(
        library=LibraryConfig(roots=[str(lib)]),
        paths=PathsConfig(data_dir=str(tmp_path / "data")),
    )
    store = SfxStore(cfg.db_dir)
    run_indexer(config=cfg, store=store, embedder=FakeEmbedder(embedding_dim=16))

    ids = {compute_file_id(p): n for n, p in paths.items()}
    full, _ = store.browse_file_ids(sort=sort, limit=10)
    order = [ids[f] for f in full]
    assert order == sorted(names, reverse=sort == "lufs_desc")

    paged: list[str] = []
    for off in range(0, 5, 2):
        page, _ = store.browse_file_ids(sort=sort, offset=off, limit=2)
        paged += [ids[f] for f in page]
    assert paged == order
