"""Config.save_library_roots keeps the in-memory roots in step with the saved file."""

from __future__ import annotations

from pathlib import Path

import pytest
from featherfoley.config import Config, LibraryConfig, PathsConfig


def _config(tmp_path: Path) -> Config:
    return Config(
        library=LibraryConfig(roots=[str(tmp_path / "old")]),
        paths=PathsConfig(data_dir=str(tmp_path / "data")),
    )


def test_a_failed_write_leaves_the_roots_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = _config(tmp_path)
    before = list(cfg.library.roots)

    def boom(self: Path, *args: object, **kwargs: object) -> int:
        raise OSError("disk full")

    monkeypatch.setattr(Path, "write_text", boom)
    with pytest.raises(OSError, match="disk full"):
        cfg.save_library_roots([str(tmp_path / "new")])
    assert cfg.library.roots == before
    assert not list((tmp_path / "data").glob("*.tmp"))


def test_a_successful_write_updates_the_roots(tmp_path: Path) -> None:
    cfg = _config(tmp_path)
    cfg.save_library_roots([str(tmp_path / "new"), "", str(tmp_path / "NEW")])
    assert len(cfg.library.roots) == 1
    assert cfg.settings_file.is_file()
