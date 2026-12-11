"""User data writes, and which files a text search has to list first."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from featherfoley.config import Config, IndexingConfig, LibraryConfig, PathsConfig
from featherfoley.indexer import run_indexer
from featherfoley.store import SearchFilters, SfxStore

from .conftest import FakeEmbedder, write_sine_wav


def test_user_data_updates_keep_the_other_fields(tmp_path: Path) -> None:
    store = SfxStore(tmp_path / "db")
    store.set_user_data("a", favorite=True, user_tags=["rain"], note="wet")
    store.set_user_data("a", note="dry")
    rec = store.get_user_data_map(["a"])["a"]
    assert (rec.favorite, rec.user_tags, rec.note) == (True, ["rain"], "dry")
    # One row per file, however often it is written.
    assert store.db.open_table("user_data").count_rows() == 1


def test_a_bulk_user_data_update_writes_every_file_once(tmp_path: Path) -> None:
    store = SfxStore(tmp_path / "db")
    ids = [f"f{i}" for i in range(450)]
    store.update_user_data(ids[:10], lambda u: replace(u, note="kept"))
    updated = store.update_user_data(ids, lambda u: replace(u, favorite=True))
    assert len(updated) == 450
    data = store.get_user_data_map()
    assert len(data) == 450
    assert all(d.favorite for d in data.values())
    assert [data[f"f{i}"].note for i in range(10)] == ["kept"] * 10
    assert store.db.open_table("user_data").count_rows() == 450


def test_unfiltered_search_lists_no_files_even_with_error_rows(tmp_path: Path) -> None:
    lib_root = tmp_path / "library"
    write_sine_wav(lib_root / "a.wav", freq_hz=200.0, duration_s=1.0)
    (lib_root / "broken.wav").write_bytes(b"not audio")
    cfg = Config(
        library=LibraryConfig(roots=[str(lib_root)]),
        paths=PathsConfig(data_dir=str(tmp_path / "data")),
        indexing=IndexingConfig(decode_workers=1),
    )
    store = SfxStore(cfg.db_dir)
    run_indexer(config=cfg, store=store, embedder=FakeEmbedder(embedding_dim=16))
    assert store.get_library_stats()["error_files"] == 1

    assert store.get_eligible_file_ids(None) is None
    assert store.get_eligible_file_ids(SearchFilters()) is None
    # A filter still lists the files it lets through.
    eligible = store.get_eligible_file_ids(SearchFilters(formats=["wav"]))
    assert eligible is not None and len(eligible) == 1


def test_a_library_of_only_error_rows_has_nothing_eligible(tmp_path: Path) -> None:
    lib_root = tmp_path / "library"
    lib_root.mkdir()
    (lib_root / "broken.wav").write_bytes(b"not audio")
    cfg = Config(
        library=LibraryConfig(roots=[str(lib_root)]),
        paths=PathsConfig(data_dir=str(tmp_path / "data")),
        indexing=IndexingConfig(decode_workers=1),
    )
    store = SfxStore(cfg.db_dir)
    run_indexer(config=cfg, store=store, embedder=FakeEmbedder(embedding_dim=16))
    # An empty set, not "everything": a search then answers without loading the model.
    assert store.get_eligible_file_ids(None) == set()
