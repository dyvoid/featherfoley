"""Overlapping library-root edits must not lose each other's change."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest
from featherfoley.config import Config, LibraryConfig, PathsConfig
from featherfoley.scan import normalize_path


def _cfg(tmp_path: Path) -> Config:
    return Config(
        library=LibraryConfig(roots=[]),
        paths=PathsConfig(data_dir=str(tmp_path / "data")),
    )


def test_concurrent_adds_all_saved(tmp_path: Path) -> None:
    cfg = _cfg(tmp_path)
    folders = [str(tmp_path / f"root{i}") for i in range(24)]
    errors: list[BaseException] = []

    def add(folder: str) -> None:
        try:
            cfg.update_library_roots(lambda cur: [*cur, folder])
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=add, args=(f,)) for f in folders]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    saved = {r.lower() for r in _cfg(tmp_path).reload_library_roots()}
    assert saved == {normalize_path(f).lower() for f in folders}


def test_update_aborts_when_change_raises(tmp_path: Path) -> None:
    cfg = _cfg(tmp_path)
    cfg.save_library_roots([str(tmp_path / "a")])

    def boom(cur: list[str]) -> list[str]:
        raise ValueError("nope")

    with pytest.raises(ValueError):
        cfg.update_library_roots(boom)
    assert cfg.reload_library_roots() == [normalize_path(str(tmp_path / "a"))]
