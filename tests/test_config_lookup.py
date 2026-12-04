"""ADR 0025: with no config given, the CLI uses its install's config.toml, and never defaults."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from featherfoley import cli, config
from typer.testing import CliRunner


@pytest.fixture
def elsewhere(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An agent's folder: no config in it, none in the environment, an install without one."""
    folder = tmp_path / "agent"
    folder.mkdir()
    monkeypatch.chdir(folder)
    monkeypatch.delenv("FEATHERFOLEY_CONFIG", raising=False)
    monkeypatch.setattr(config, "INSTALL_DIR", tmp_path / "install")
    return folder


def _write(path: Path, data_dir: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f'[paths]\ndata_dir = "{data_dir}"\n', encoding="utf-8")
    return path


def test_the_install_config_is_used_from_any_folder(elsewhere: Path, tmp_path: Path) -> None:
    installed = _write(tmp_path / "install" / "config.toml", "./lib-data")
    assert config.find_config() == installed
    cfg = config.load_config(required=True)
    assert Path(cfg.paths.data_dir) == (tmp_path / "install" / "lib-data").resolve()


def test_the_working_folder_and_the_environment_come_first(
    elsewhere: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write(tmp_path / "install" / "config.toml", "./a")
    here = _write(elsewhere / "config.toml", "./b")
    assert config.find_config() == Path("config.toml") and here.is_file()
    env = _write(tmp_path / "env.toml", "./c")
    monkeypatch.setenv("FEATHERFOLEY_CONFIG", str(env))
    assert config.find_config() == env


def test_no_config_is_an_error_not_an_empty_library(elsewhere: Path) -> None:
    res = CliRunner().invoke(cli.app, ["stats", "--json"])
    assert res.exit_code == 3, res.output
    assert "start.bat" in json.loads(res.stdout)["error"]["message"]
    assert list(elsewhere.iterdir()) == []  # nothing created where the agent stands


def test_a_missing_environment_config_is_an_error(
    elsewhere: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("FEATHERFOLEY_CONFIG", str(tmp_path / "gone.toml"))
    res = CliRunner().invoke(cli.app, ["stats", "--json"])
    assert res.exit_code == 3
    assert "gone.toml" in json.loads(res.stdout)["error"]["message"]
