"""The test-link script gives the test build its own copy of the waveform cache."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest


@pytest.fixture(scope="module")
def script() -> ModuleType:
    path = Path(__file__).parents[1] / "scripts" / "serve_worktree.py"
    spec = importlib.util.spec_from_file_location("serve_worktree", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def root(tmp_path: Path) -> Path:
    checkout = tmp_path / "featherfoley"
    checkout.mkdir()
    (checkout / "config.toml").write_text('[paths]\ndata_dir = "./data"\n', encoding="utf-8")
    return checkout


def _prepare(script: ModuleType, root: Path, refresh: bool = False) -> Path:
    test_dir = root.parent / "featherfoley-test"
    script._prepare_config(root, test_dir, 8800, refresh)
    return test_dir / "data" / "peaks"


def test_no_cache_yet(script: ModuleType, root: Path) -> None:
    assert not _prepare(script, root).exists()
    assert not (root / "data").exists()


def test_copies_what_is_missing_and_never_writes_back(script: ModuleType, root: Path) -> None:
    real = root / "data" / "peaks"
    real.mkdir(parents=True)
    (real / "a.json").write_text("a", encoding="utf-8")
    (real / "a.json.tmp").write_text("half written", encoding="utf-8")

    test = _prepare(script, root)
    assert [p.name for p in test.iterdir()] == ["a.json"]

    # The test server's writes stay in the test folder, and a later run keeps them.
    (test / "a.json").write_text("test", encoding="utf-8")
    (real / "b.json").write_text("b", encoding="utf-8")
    _prepare(script, root)
    assert (test / "a.json").read_text(encoding="utf-8") == "test"
    assert (test / "b.json").read_text(encoding="utf-8") == "b"
    assert (real / "a.json").read_text(encoding="utf-8") == "a"

    _prepare(script, root, refresh=True)
    assert (test / "a.json").read_text(encoding="utf-8") == "a"
