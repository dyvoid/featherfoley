"""Saved effects chains (ADR 0043): the chains folder, the routes, the CLI and MCP."""

# ruff: noqa: F811  (test arguments named after the imported fixtures)

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from featherfoley.api import create_app
from featherfoley.chain_files import (
    clean_name,
    current_chain,
    find_chain,
    is_chain_path,
    open_chain,
    save_chain,
    saved_chains,
)
from featherfoley.commands import CommandContext, CommandError, run_command
from featherfoley.config import Config, PathsConfig
from featherfoley.fx.modules import MODULES
from featherfoley.scan import compute_file_id

from .conftest import FakeEmbedder
from .test_cli_server import library, run, server  # noqa: F401

GAIN = {"id": "g", "type": "gain", "version": 1, "params": {"gain_db": -6.0}}
CHAIN: dict[str, Any] = {"version": 1, "modules": [GAIN], "output_gain_db": -3.0, "mono": "mix"}


@pytest.fixture
def cfg(tmp_path: Path) -> Config:
    return Config(paths=PathsConfig(data_dir=str(tmp_path / "data")))


def _put(cfg: Config, file: str, text: str) -> None:
    cfg.chains_dir.mkdir(parents=True, exist_ok=True)
    (cfg.chains_dir / file).write_text(text, encoding="utf-8")


def _error(fn: Callable[[], Any]) -> CommandError:
    with pytest.raises(CommandError) as exc:
        fn()
    return exc.value


def test_a_saved_chain_opens_as_it_was(cfg: Config) -> None:
    assert saved_chains(cfg) == {}
    path, replaced = save_chain(cfg, "  Zware klap é ", CHAIN)
    assert (path.name, replaced) == ("Zware klap é.json", False)
    opened = open_chain(cfg, "Zware klap é")
    assert opened["modules"][0]["params"]["gain_db"] == -6.0
    assert (opened["output_gain_db"], opened["mono"]) == (-3.0, "mix")
    assert [p.name for p in cfg.chains_dir.iterdir()] == [path.name]  # no temporary file left


def test_a_name_in_use_needs_replace_whatever_its_case(cfg: Config) -> None:
    save_chain(cfg, "Heavy", CHAIN)
    assert "already exists" in _error(lambda: save_chain(cfg, "heavy", CHAIN)).message
    _, replaced = save_chain(cfg, "HEAVY", {"version": 1, "modules": []}, replace=True)
    assert replaced and list(saved_chains(cfg)) == ["Heavy"]
    assert open_chain(cfg, "heavy")["modules"] == []


def test_the_list_is_the_folder(cfg: Config) -> None:
    save_chain(cfg, "beta", CHAIN)
    _put(cfg, "Alpha.JSON", json.dumps(CHAIN))
    _put(cfg, "broken.json", "{not json")
    _put(cfg, "notes.txt", "x")
    _put(cfg, ".hidden.json", "{}")
    (cfg.chains_dir / "folder.json").mkdir()
    assert list(saved_chains(cfg)) == ["Alpha", "beta", "broken"]
    (cfg.chains_dir / "beta.json").rename(cfg.chains_dir / "gamma.json")
    assert open_chain(cfg, "gamma")["mono"] == "mix"
    assert _error(lambda: open_chain(cfg, "beta")).code == "not_found"
    assert "broken.json is not valid JSON" in _error(lambda: open_chain(cfg, "broken")).message


@pytest.mark.parametrize(
    "name",
    [
        "",
        "  ",
        ".json",
        "a/b",
        "a\\b",
        "../up",
        "..",
        ".x",
        "x.",
        "a:b",
        "a?",
        "con",
        "NUL.x",
        "a\nb",
    ]
    + ["x" * 121, "a\u202eb", "x.json.json"],
)
def test_names_a_file_cannot_have_are_refused(cfg: Config, name: str) -> None:
    assert _error(lambda: save_chain(cfg, name, CHAIN)).code == "invalid_argument"
    assert not cfg.chains_dir.exists()


def test_a_name_never_reaches_outside_the_folder(cfg: Config) -> None:
    save_chain(cfg, "inside", CHAIN)
    (cfg.chains_dir.parent / "outside.json").write_text(json.dumps(CHAIN))
    for name in ("../outside", "..\\outside", str(cfg.chains_dir.parent / "outside")):
        assert find_chain(cfg, name) is None


def test_names_and_paths_never_overlap() -> None:
    for ref in ("chain.json", "a/b", "a\\b", "C:\\x\\y.JSON", "/tmp/chain"):
        assert is_chain_path(ref)
    assert not is_chain_path(clean_name("Radio v1.2.json"))


def test_a_module_that_is_off_is_checked_and_migrated_too() -> None:
    old = next(d for d in MODULES.values() if d.version > 1)
    off = {"id": "a", "type": old.kind, "version": old.version, "enabled": False, "params": {}}
    got = current_chain({"version": 1, "modules": [off]})["modules"][0]
    assert got["enabled"] is False and got["version"] == old.version and got["params"]
    bad = {**GAIN, "enabled": False, "params": {"gain_db": 999}}
    message = _error(lambda: current_chain({"version": 1, "modules": [bad]})).message
    assert message.startswith("Invalid chain: Gain: gain_db:") and "\n" not in message
    older = {**off, "version": 1}
    assert current_chain({"version": 1, "modules": [older]})["modules"][0]["version"] == old.version


@pytest.mark.parametrize(
    "data",
    [
        {"version": 2, "modules": []},
        {"version": 1, "region": [0, 5]},
        {"version": 1, "modules": [{**GAIN, "type": "nope"}]},
        {"version": 1, "modules": [{**GAIN, "version": 99}]},
    ],
)
def test_a_chain_this_version_cannot_run_is_not_saved(cfg: Config, data: dict[str, Any]) -> None:
    assert _error(lambda: save_chain(cfg, "x", data)).code == "invalid_argument"
    assert saved_chains(cfg) == {}


def _clients(library: dict[str, Any]) -> tuple[TestClient, TestClient]:
    app = create_app(config=library["cfg"], embedder=FakeEmbedder())
    return (
        TestClient(app, client=("127.0.0.1", 50000)),
        TestClient(app, client=("192.168.1.50", 50000)),
    )


def test_a_lan_client_reads_chains_and_writes_nothing(library: dict[str, Any]) -> None:
    host, lan = _clients(library)
    body = {"name": "Deur", "chain": CHAIN}
    assert lan.post("/api/chains", json=body).status_code == 403
    assert lan.post("/api/chains/reveal").status_code == 403
    assert not library["cfg"].chains_dir.exists()
    sent = lan.post("/api/chains/file", json={**body, "name": "Deur é"})
    assert "Deur%20%C3%A9.json" in sent.headers["content-disposition"]
    assert lan.post("/api/chains/check", json={"chain": sent.json()}).json() == sent.json()
    assert not library["cfg"].chains_dir.exists()

    assert host.post("/api/chains", json=body).json() == {"name": "Deur", "replaced": False}
    assert host.post("/api/chains", json=body).status_code == 400
    assert host.post("/api/chains", json={**body, "replace": True}).json()["replaced"] is True
    assert lan.get("/api/chains").json() == {"chains": ["Deur"]}
    assert lan.post("/api/chains/open", json={"name": "Deur"}).json() == sent.json()
    assert lan.post("/api/chains/open", json={"name": "../settings"}).status_code == 404


def test_cli_saves_lists_and_uses_a_chain_by_name(
    run: Any, library: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = tmp_path / "chain.json"
    file.write_text(json.dumps(CHAIN), encoding="utf-8")
    saved = run("fx", "save", str(file), "Radio voice")
    assert saved.exit_code == 0, saved.output
    assert run("fx", "save", str(file), "radio voice").exit_code == 2
    assert run("fx", "save", str(file), "radio voice", "--replace").exit_code == 0
    assert json.loads(run("fx", "chains").stdout)["chains"] == ["Radio voice"]
    out = tmp_path / "out.wav"
    done = run("fx", "render", "Radio voice", str(library["wind"]), "-o", str(out))
    assert done.exit_code == 0 and out.is_file(), done.output
    missing = run("fx", "render", "Nope", str(library["wind"]), "-o", str(tmp_path / "b.wav"))
    assert missing.exit_code == 3
    # A file in the current folder still works without an extension.
    monkeypatch.chdir(tmp_path)
    file.rename(tmp_path / "plain")
    again = run("fx", "render", "plain", str(library["wind"]), "-o", str(tmp_path / "c.wav"))
    assert again.exit_code == 0, again.output


def test_a_remote_agent_uses_saved_chains_but_no_other_file(
    library: dict[str, Any], tmp_path: Path
) -> None:
    cfg = library["cfg"]
    save_chain(cfg, "Radio voice", CHAIN)
    file = tmp_path / "chain.json"
    file.write_text(json.dumps(CHAIN), encoding="utf-8")
    ctx = CommandContext(config=cfg, library_only=True)
    sounds = [compute_file_id(library["wind"])]
    run_command("analyze", ctx, {"sounds": sounds, "chain": "Radio voice"})
    refused = _error(lambda: run_command("analyze", ctx, {"sounds": sounds, "chain": str(file)}))
    assert refused.code == "invalid_argument" and "not a file path" in refused.message
