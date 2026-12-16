"""ADR 0025/0036: with no config given, the CLI uses its install's config.toml, never defaults and
never a config in the working folder."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

import pytest
from featherfoley import cli, config, ffmpeg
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


def test_a_config_in_the_working_folder_never_counts(
    elsewhere: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    installed = _write(tmp_path / "install" / "config.toml", "./a")
    _write(elsewhere / "config.toml", "./b")
    _write(elsewhere / "config.example.toml", "./b")
    assert config.find_config() == installed
    env = _write(tmp_path / "env.toml", "./c")
    monkeypatch.setenv("FEATHERFOLEY_CONFIG", str(env))
    assert config.find_config() == env


def test_a_relative_ffmpeg_path_is_relative_to_the_config(elsewhere: Path, tmp_path: Path) -> None:
    cfg_path = tmp_path / "install" / "config.toml"
    cfg_path.parent.mkdir(parents=True)
    cfg_path.write_text(
        '[paths]\nffmpeg = "./tools/ffmpeg"\nffprobe = "ffprobe"\n', encoding="utf-8"
    )
    cfg = config.load_config(cfg_path)
    assert cfg.paths.ffmpeg == str((tmp_path / "install" / "tools" / "ffmpeg").resolve())
    assert cfg.paths.ffprobe == "ffprobe"  # a bare name stays a PATH lookup


def _executable(path: Path) -> Path:
    path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


@pytest.mark.skipif(os.name == "nt", reason="POSIX executable bits")
def test_the_working_folder_never_supplies_an_executable(
    elsewhere: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _executable(elsewhere / "fake-ffmpeg")
    on_path = tmp_path / "bin"
    on_path.mkdir()
    real = _executable(on_path / "fake-ffmpeg")
    # A relative path, or a relative PATH entry, would mean the working folder.
    assert ffmpeg.find_executable("./fake-ffmpeg") is None
    monkeypatch.setenv("PATH", os.pathsep.join([".", ""]))
    assert ffmpeg.find_executable("fake-ffmpeg") is None
    monkeypatch.setenv("PATH", os.pathsep.join([".", str(on_path)]))
    assert ffmpeg.find_executable("fake-ffmpeg") == str(real)
    assert ffmpeg.find_executable(str(real)) == str(real)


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


def test_rooted_paths_without_a_drive_are_not_absolute(monkeypatch: pytest.MonkeyPatch) -> None:
    """On Windows `\\tools\\ffmpeg.exe` means the working folder's drive: never accepted."""
    from pathlib import PureWindowsPath

    monkeypatch.setattr(ffmpeg, "Path", PureWindowsPath)
    assert not ffmpeg._is_absolute("\\Windows\\System32\\notepad.exe")
    assert not ffmpeg._is_absolute("D:tools\\ffmpeg.exe")
    assert ffmpeg._is_absolute("C:\\tools\\ffmpeg.exe")


def test_only_plainly_relative_executable_paths_complete_against_the_config() -> None:
    from pathlib import PurePosixPath, PureWindowsPath

    win = PureWindowsPath
    assert config._relative_to_config("tools\\ffmpeg.exe", win)
    for half in ("\\tools\\ffmpeg.exe", "D:tools\\ffmpeg.exe", "C:\\tools\\ffmpeg.exe"):
        assert not config._relative_to_config(half, win), half
    assert not config._relative_to_config("ffmpeg", win)
    assert config._relative_to_config("./tools/ffmpeg", PurePosixPath)
    assert not config._relative_to_config("/usr/bin/ffmpeg", PurePosixPath)
