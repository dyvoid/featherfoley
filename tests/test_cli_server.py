"""CLI2: the CLI uses a running local server for its library and falls back to in-process."""

from __future__ import annotations

import json
import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from fastapi.testclient import TestClient
from featherfoley import cli
from featherfoley.api import create_app
from featherfoley.commands import CommandContext
from featherfoley.config import load_config
from featherfoley.indexer import run_indexer
from featherfoley.scan import compute_file_id
from featherfoley.store import SfxStore
from typer.testing import CliRunner

from .conftest import FakeEmbedder, write_sine_wav


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _write_config(path: Path, root: Path, data_dir: Path, port: int) -> Path:
    path.write_text(
        f"[library]\nroots = [{json.dumps(root.as_posix())}]\n"
        f"[paths]\ndata_dir = {json.dumps(data_dir.as_posix())}\n"
        '[embedding]\nmodel_id = "test/fake-clap"\n'
        f'[server]\nhost = "127.0.0.1"\nport = {port}\n',
        encoding="utf-8",
    )
    return path


@pytest.fixture()
def library(tmp_path: Path) -> dict[str, Any]:
    root = tmp_path / "sfx"
    wind = write_sine_wav(root / "Ambience" / "forest_wind.wav", freq_hz=300.0, duration_s=2.0)
    write_sine_wav(root / "Ambience" / "rain_roof.wav", freq_hz=500.0, duration_s=1.0)
    port = _free_port()
    cfg_path = _write_config(tmp_path / "config.toml", root, tmp_path / "data", port)
    cfg = load_config(cfg_path)
    run_indexer(config=cfg, store=SfxStore(cfg.db_dir), embedder=FakeEmbedder())
    return {"cfg_path": cfg_path, "cfg": cfg, "port": port, "root": root, "wind": wind}


class _Server:
    def __init__(self, cfg: Any, embedder: FakeEmbedder, port: int) -> None:
        app = create_app(config=cfg, embedder=embedder)
        self.server = uvicorn.Server(
            uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
        )
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    def __enter__(self) -> _Server:
        self.thread.start()
        deadline = time.monotonic() + 20
        while not self.server.started:
            assert time.monotonic() < deadline, "server did not start"
            time.sleep(0.05)
        return self

    def __exit__(self, *exc: object) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=10)


@pytest.fixture()
def server(library: dict[str, Any]) -> Iterator[FakeEmbedder]:
    embedder = FakeEmbedder()
    with _Server(library["cfg"], embedder, library["port"]):
        yield embedder


@pytest.fixture()
def run(library: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> Any:
    """The CLI in-process; its own fallback embedder records calls in `local_embedder`."""
    local = FakeEmbedder()
    real_context = cli._context

    def fake_context(config_file: Path | None) -> CommandContext:
        ctx = real_context(config_file)
        ctx.embedder = local
        return ctx

    monkeypatch.setattr(cli, "_context", fake_context)

    def invoke(*args: str, config: Path | None = None) -> Any:
        cfg = config or library["cfg_path"]
        return CliRunner().invoke(cli.app, [*args, "-c", str(cfg)])

    invoke.local_embedder = local  # type: ignore[attr-defined]
    return invoke


def test_search_runs_on_the_running_server(run: Any, server: FakeEmbedder) -> None:
    res = run("search", "forest", "wind")
    assert res.exit_code == 0, res.output
    out = json.loads(res.stdout)
    assert out["execution"] == "server"
    assert out["searches"][0]["results"][0]["filename"] == "forest_wind.wav"
    assert server.text_calls and not run.local_embedder.text_calls
    assert "Answered by the server" in res.stderr


def test_server_and_in_process_give_the_same_result(run: Any, server: FakeEmbedder) -> None:
    via_server = json.loads(run("search", "rain", "--detail").stdout)
    local = json.loads(run("search", "rain", "--detail", "--in-process").stdout)
    assert via_server.pop("execution") == "server"
    assert local.pop("execution") == "in-process"
    assert via_server == local


def test_every_server_command(run: Any, server: FakeEmbedder, library: dict[str, Any]) -> None:
    fid = compute_file_id(library["wind"])
    for args in (["similar", fid], ["detail", fid], ["stats"]):
        res = run(*args)
        assert res.exit_code == 0, res.output
        assert json.loads(res.stdout)["execution"] == "server"


def test_command_errors_from_the_server_keep_code_and_exit(run: Any, server: FakeEmbedder) -> None:
    missing = run("detail", "no-such-sound")
    assert missing.exit_code == 3
    assert json.loads(missing.stdout)["error"]["code"] == "not_found"

    bad = run("search", "x", "-k", "0")
    assert bad.exit_code == 2
    assert json.loads(bad.stdout)["error"]["code"] == "invalid_argument"


def test_no_server_falls_back_quietly(run: Any) -> None:
    res = run("search", "forest")
    assert res.exit_code == 0
    assert json.loads(res.stdout)["execution"] == "in-process"
    assert "Running in-process" not in res.stderr


def test_server_required_but_absent_exits_5(run: Any) -> None:
    res = run("stats", "--server")
    assert res.exit_code == 5
    assert json.loads(res.stdout)["error"]["code"] == "backend_unavailable"


def test_index_never_goes_to_the_server(run: Any, server: FakeEmbedder) -> None:
    res = run("index", "--server")
    assert res.exit_code == 2


def test_a_server_for_another_library_is_not_used(
    run: Any, server: FakeEmbedder, library: dict[str, Any], tmp_path: Path
) -> None:
    other_data = tmp_path / "other"
    other_cfg = _write_config(tmp_path / "other.toml", library["root"], other_data, library["port"])
    run_indexer(
        config=load_config(other_cfg),
        store=SfxStore(load_config(other_cfg).db_dir),
        embedder=FakeEmbedder(),
    )
    res = run("stats", config=other_cfg)
    assert res.exit_code == 0, res.output
    out = json.loads(res.stdout)
    assert out["execution"] == "in-process"
    assert out["database_path"] == str(load_config(other_cfg).db_dir)
    assert "serves another library" in res.stderr


def test_proxy_settings_do_not_capture_loopback_calls(
    run: Any, server: FakeEmbedder, monkeypatch: pytest.MonkeyPatch
) -> None:
    for var in ("HTTP_PROXY", "http_proxy", "ALL_PROXY"):
        monkeypatch.setenv(var, "http://127.0.0.1:9")
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)
    res = run("stats")
    assert json.loads(res.stdout)["execution"] == "server"


def test_command_endpoint_refuses_lan_clients_and_unknown_commands(
    library: dict[str, Any],
) -> None:
    app = create_app(config=library["cfg"], embedder=FakeEmbedder())
    lan = TestClient(app, client=("192.168.1.20", 50000))
    assert lan.post("/api/commands/stats", json={}).status_code == 403

    local = TestClient(app, client=("127.0.0.1", 50000))
    assert local.post("/api/commands/stats", json={}).status_code == 200
    unknown = local.post("/api/commands/index", json={})
    assert unknown.status_code == 404
    assert unknown.json()["error"]["code"] == "usage"
    bad = local.post("/api/commands/search", json={"queries": [], "k": 0})
    assert bad.status_code == 400
    assert bad.json()["error"]["code"] == "invalid_argument"
    health = local.get("/api/health").json()
    assert health["database_path"] == str(library["cfg"].db_dir)
