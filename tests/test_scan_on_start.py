"""The scan at app start: what it picks up, and that a slow or offline folder neither holds up the
app nor loses its sounds."""

from __future__ import annotations

import os
import shutil
import socket
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from featherfoley.api import create_app
from featherfoley.cli import app as cli_app
from featherfoley.scan import RootProbe, normalize_path
from featherfoley.store import SfxStore
from typer.testing import CliRunner

from .conftest import FakeEmbedder, write_sine_wav

# The offline tests' library, shared: pytest finds the fixture by name here.
from .test_scan_offline import IndexedLibrary, lib_fixture  # noqa: F401


def _wait(done: Callable[[], bool], timeout_s: float = 20.0) -> None:
    end = time.monotonic() + timeout_s
    while not done():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.02)


def _statuses(store: SfxStore) -> dict[str, str]:
    return {Path(m.path).name: m.status for m in store.load_manifest().values()}


@pytest.fixture
def slow_far(lib: IndexedLibrary, monkeypatch: pytest.MonkeyPatch) -> Iterator[threading.Event]:
    """Looking at `far` blocks until the event is set, as an unreachable share does."""
    answer = threading.Event()
    real = os.path.isdir
    far = normalize_path(lib.far)

    def isdir(path: Any) -> bool:
        if normalize_path(str(path)) == far:
            answer.wait(20)
        return real(path)

    monkeypatch.setattr(os.path, "isdir", isdir)
    yield answer
    answer.set()


def test_start_scan_picks_up_added_changed_and_removed_files(lib: IndexedLibrary) -> None:
    write_sine_wav(lib.near / "new.wav", freq_hz=500.0, duration_s=0.5)
    write_sine_wav(lib.near / "a.wav", freq_hz=600.0, duration_s=1.0)
    (lib.near / "b.wav").unlink()
    app = create_app(config=lib.cfg, store=lib.store, embedder=FakeEmbedder())
    app.state.index_mgr.scan_on_start()
    _wait(lambda: app.state.index_mgr.get_status()["state"] == "idle")
    status = app.state.index_mgr.get_status()
    assert (status["indexed_ok"], status["marked_missing"]) == (2, 1)
    assert _statuses(lib.store) == {
        "a.wav": "ok",
        "b.wav": "missing",
        "c.wav": "ok",
        "new.wav": "ok",
    }


def test_library_opens_while_a_folder_does_not_answer(
    lib: IndexedLibrary, slow_far: threading.Event
) -> None:
    shutil.move(lib.far, lib.far.with_name("unplugged"))
    app = create_app(config=lib.cfg, store=lib.store, embedder=FakeEmbedder())
    client = TestClient(app)
    app.state.index_mgr.scan_on_start()

    t0 = time.monotonic()
    state = client.get("/api/library").json()
    assert time.monotonic() - t0 < 5
    assert state["indexing"]["state"] == "running"
    assert state["stats"]["ok_files"] == 3
    assert state["missing_roots"] == []  # not known to be gone yet

    slow_far.set()
    _wait(lambda: app.state.index_mgr.get_status()["state"] == "idle")
    state = client.get("/api/library").json()
    assert state["missing_roots"] == [normalize_path(lib.far)]
    assert state["stats"]["ok_files"] == 3
    assert client.get("/api/search", params={"mode": "keyword_only"}).json()["total"] == 3


def test_offline_folder_is_known_by_the_time_the_scan_ends(
    lib: IndexedLibrary, slow_far: threading.Event, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The web app reads the library state for the last time when the scan has ended."""
    shutil.move(lib.far, lib.far.with_name("unplugged"))
    app = create_app(config=lib.cfg, store=lib.store, embedder=FakeEmbedder())
    slow_far.set()
    app.state.index_mgr.scan_on_start()
    _wait(lambda: app.state.index_mgr.get_status()["state"] == "idle")
    slow_far.clear()
    monkeypatch.setattr("featherfoley.api.ROOT_CHECK_WAIT_S", 0.0)
    state = TestClient(app).get("/api/library").json()
    assert state["missing_roots"] == [normalize_path(lib.far)]


def test_probe_shares_a_look_under_way(lib: IndexedLibrary, slow_far: threading.Event) -> None:
    probe = RootProbe()
    far = normalize_path(lib.far)
    before = threading.active_count()
    for _ in range(5):
        assert probe.check([far], 0.0) == {far: True}
    assert threading.active_count() == before + 1


def test_start_scan_leaves_unchanged_failures_alone(lib: IndexedLibrary) -> None:
    broken = lib.near / "broken.wav"
    broken.write_bytes(b"not audio")
    assert lib.index().indexed_errors == 1
    assert lib.index(retry_errors=False).to_index_count == 0
    assert lib.index().to_index_count == 1
    broken.write_bytes(b"still not audio")
    assert lib.index(retry_errors=False).to_index_count == 1


def test_serve_does_not_scan_when_the_port_is_taken(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scans: list[bool] = []
    monkeypatch.setattr(
        "featherfoley.api.BackgroundIndexManager.scan_on_start", lambda self: scans.append(True)
    )
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = taken.getsockname()[1]
        config = tmp_path / "config.toml"
        config.write_text(
            f'[paths]\ndata_dir = "./data"\n[server]\nport = {port}\n[model]\nstart_warm = false\n'
        )
        result = CliRunner().invoke(cli_app, ["serve", "--config", str(config)])
    assert result.exit_code != 0
    assert scans == []


def test_serve_scans_once_it_listens(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    listening: list[bool] = []
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    config = tmp_path / "config.toml"
    config.write_text(
        f'[paths]\ndata_dir = "./data"\n[server]\nport = {port}\n[model]\nstart_warm = false\n'
    )

    def on_start(self: Any) -> None:
        with socket.create_connection(("127.0.0.1", port), timeout=5):
            listening.append(True)
        raise KeyboardInterrupt  # ends the server

    monkeypatch.setattr("featherfoley.api.BackgroundIndexManager.scan_on_start", on_start)
    CliRunner().invoke(cli_app, ["serve", "--config", str(config)])
    assert listening == [True]
