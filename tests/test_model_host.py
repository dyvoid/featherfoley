"""ADR 0024: one owner of the search model, Start warm / Keep warm, idle unload, model process."""

from __future__ import annotations

import json
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient
from featherfoley.api import create_app
from featherfoley.config import Config, LibraryConfig, ModelConfig, PathsConfig, load_config
from featherfoley.indexer import run_indexer
from featherfoley.model_host import ModelHost
from featherfoley.model_worker import ModelLoadError, ModelProcessDied, ProcessEmbedder
from featherfoley.store import SfxStore

from .conftest import FakeEmbedder, write_sine_wav

IDLE_MIN = 1


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class ClosingFake(FakeEmbedder):
    """A fake model that records closing and can pretend its process died."""

    def __init__(self, on_close: Callable[[], None] | None = None) -> None:
        super().__init__()
        self.closed = False
        self.alive = True
        self._on_close = on_close

    def close(self) -> None:
        if self._on_close is not None:
            self._on_close()
        self.closed = True


class Factory:
    def __init__(self, fail: int = 0, gate: threading.Event | None = None) -> None:
        self.loads = 0
        self.fail = fail
        self.gate = gate
        self.made: list[ClosingFake] = []
        self.on_close: Callable[[], None] | None = None

    def __call__(self, _cfg: Config) -> ClosingFake:
        self.loads += 1
        if self.gate is not None:
            assert self.gate.wait(5)
        if self.fail:
            self.fail -= 1
            raise ModelLoadError("out of memory")
        emb = ClosingFake(self.on_close)
        self.made.append(emb)
        return emb


def _config(tmp_path: Path, **model: Any) -> Config:
    return Config(
        paths=PathsConfig(data_dir=str(tmp_path / "data")),
        model=ModelConfig(**{"keep_warm_minutes": IDLE_MIN, **model}),
    )


def _host(tmp_path: Path, factory: Factory, clock: Clock, **model: Any) -> ModelHost:
    return ModelHost(_config(tmp_path, **model), factory=factory, clock=clock)


def _wait_for(pred: Callable[[], bool], timeout: float = 3.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.01)
    return pred()


def test_loads_on_first_use_once_for_concurrent_callers(tmp_path: Path) -> None:
    gate = threading.Event()
    factory = Factory(gate=gate)
    host = _host(tmp_path, factory, Clock())
    assert host.state == "unloaded" and factory.loads == 0

    got: list[Any] = []

    def borrow() -> None:
        with host.use() as emb:
            got.append(emb)

    threads = [threading.Thread(target=borrow) for _ in range(4)]
    for t in threads:
        t.start()
    assert _wait_for(lambda: host.state == "loading")
    gate.set()
    for t in threads:
        t.join(5)
    assert factory.loads == 1
    assert len(got) == 4 and all(e is got[0] for e in got)
    assert host.status()["state"] == "ready"


def test_unloads_after_keep_warm_minutes_and_never_with_minus_one(tmp_path: Path) -> None:
    clock, factory = Clock(), Factory()
    host = _host(tmp_path, factory, clock)
    with host.use():
        pass
    clock.now += IDLE_MIN * 60 - 1
    assert host.unload_if_idle() is False
    clock.now += 2
    assert host.unload_if_idle() is True
    assert host.state == "unloaded" and factory.made[0].closed

    warm = _host(tmp_path, Factory(), clock, keep_warm_minutes=-1)
    with warm.use():
        pass
    clock.now += 10_000
    assert warm.unload_if_idle() is False and warm.state == "ready"


def test_zero_unloads_as_soon_as_the_last_borrower_is_done(tmp_path: Path) -> None:
    clock, factory = Clock(), Factory()
    host = _host(tmp_path, factory, clock, keep_warm_minutes=0)
    with host.use():
        assert host.unload_if_idle() is False
    assert _wait_for(lambda: host.state == "unloaded"), "the idle thread unloads it at once"
    assert factory.made[0].closed
    host.close()


def test_never_unloads_while_borrowed(tmp_path: Path) -> None:
    clock, factory = Clock(), Factory()
    host = _host(tmp_path, factory, clock)
    with host.use():
        clock.now += 10_000
        assert host.unload_if_idle() is False
    # The idle clock starts when the last borrower returns it.
    assert host.unload_if_idle() is False
    clock.now += IDLE_MIN * 60
    assert host.unload_if_idle() is True


def test_reaper_thread_unloads_by_itself(tmp_path: Path) -> None:
    clock, factory = Clock(), Factory()
    host = _host(tmp_path, factory, clock)
    with host.use():
        pass
    clock.now += IDLE_MIN * 60 + 1
    with host._cond:  # wake the reaper, as the passing of real time would
        host._cond.notify_all()
    assert _wait_for(lambda: host.state == "unloaded")
    host.close()


def test_failed_load_reports_and_the_next_use_retries(tmp_path: Path) -> None:
    factory = Factory(fail=1)
    host = _host(tmp_path, factory, Clock())
    with pytest.raises(ModelLoadError, match="out of memory"):
        with host.use():
            pass
    status = host.status()
    assert status["state"] == "failed" and "out of memory" in status["error"]
    with host.use():
        pass
    assert factory.loads == 2 and host.status()["error"] is None


def test_callers_waiting_on_a_failed_load_all_fail_without_reloading(tmp_path: Path) -> None:
    gate = threading.Event()
    factory = Factory(fail=1, gate=gate)
    host = _host(tmp_path, factory, Clock())
    errors: list[Exception] = []

    def borrow() -> None:
        try:
            with host.use():
                pass
        except ModelLoadError as exc:
            errors.append(exc)

    threads = [threading.Thread(target=borrow) for _ in range(3)]
    for t in threads:
        t.start()
    assert _wait_for(lambda: host.state == "loading")
    time.sleep(0.05)
    gate.set()
    for t in threads:
        t.join(5)
    assert len(errors) == 3 and factory.loads == 1


def test_use_during_an_unload_waits_then_loads_again(tmp_path: Path) -> None:
    clock, factory = Clock(), Factory()
    closing = threading.Event()
    release = threading.Event()

    def slow_close() -> None:
        closing.set()
        assert release.wait(5)

    factory.on_close = slow_close
    host = _host(tmp_path, factory, clock)
    with host.use():
        pass
    clock.now += IDLE_MIN * 60
    unloader = threading.Thread(target=host.unload_if_idle)
    unloader.start()
    assert closing.wait(5) and host.state == "unloading"

    used: list[Any] = []

    def borrow() -> None:
        with host.use() as emb:
            used.append(emb)

    t = threading.Thread(target=borrow)
    t.start()
    time.sleep(0.05)
    assert not used, "a borrow must not get the model that is being unloaded"
    release.set()
    unloader.join(5)
    t.join(5)
    assert used and used[0] is factory.made[1] and factory.loads == 2


def test_a_dead_model_process_is_replaced_on_next_use(tmp_path: Path) -> None:
    factory = Factory()
    host = _host(tmp_path, factory, Clock())
    with host.use() as first:
        pass
    factory.made[0].alive = False
    with host.use() as second:
        pass
    assert first is not second and factory.loads == 2


def test_repeated_text_queries_need_no_model_even_after_unload(tmp_path: Path) -> None:
    clock, factory = Clock(), Factory()
    host = _host(tmp_path, factory, clock)
    v1 = host.embed_text("  door slam ")
    clock.now += IDLE_MIN * 60
    assert host.unload_if_idle()
    v2 = host.embed_text("door slam")
    assert np.array_equal(v1, v2)
    assert factory.loads == 1 and host.state == "unloaded"


def test_a_passed_in_model_is_ready_and_never_unloaded(tmp_path: Path) -> None:
    clock = Clock()
    emb = ClosingFake()
    host = ModelHost(_config(tmp_path), embedder=emb, clock=clock)
    assert host.state == "ready"
    clock.now += 10_000
    assert host.unload_if_idle() is False
    host.close()
    assert not emb.closed


def test_start_warm_loads_in_the_background(tmp_path: Path) -> None:
    factory = Factory()
    host = _host(tmp_path, factory, Clock())
    host.start_warm()
    assert _wait_for(lambda: host.state == "ready")
    assert factory.loads == 1


def test_rescan_with_nothing_new_does_not_load_the_model(tmp_path: Path) -> None:
    root = tmp_path / "sfx"
    write_sine_wav(root / "a.wav", duration_s=0.5)
    cfg = Config(
        library=LibraryConfig(roots=[str(root)]),
        paths=PathsConfig(data_dir=str(tmp_path / "data")),
    )
    cfg.embedding.model_id = "test/fake-clap"
    store = SfxStore(cfg.db_dir)
    run_indexer(config=cfg, store=store, embedder=FakeEmbedder())

    factory = Factory()
    host = ModelHost(cfg, factory=factory)
    with host.lazy(store) as model:
        stats = run_indexer(config=cfg, store=store, embedder=model)
    assert stats.skipped_unchanged == 1 and factory.loads == 0

    write_sine_wav(root / "b.wav", freq_hz=880.0, duration_s=0.5)
    with host.lazy(store) as model:
        stats = run_indexer(config=cfg, store=store, embedder=model)
    assert stats.indexed_ok == 1 and factory.loads == 1


# --- settings -------------------------------------------------------------------------------


def test_model_settings_come_from_config_toml(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.toml"
    data = json.dumps((tmp_path / "data").as_posix())
    cfg_path.write_text(f"[paths]\ndata_dir = {data}\n", encoding="utf-8")
    assert load_config(cfg_path).model == ModelConfig(start_warm=True, keep_warm_minutes=-1)
    cfg_path.write_text(
        f"[paths]\ndata_dir = {data}\n" "[model]\nstart_warm = false\nkeep_warm_minutes = 3\n",
        encoding="utf-8",
    )
    assert load_config(cfg_path).model == ModelConfig(start_warm=False, keep_warm_minutes=3)


# --- HTTP -----------------------------------------------------------------------------------


def _app(tmp_path: Path, factory: Factory) -> tuple[TestClient, TestClient, ModelHost]:
    cfg = _config(tmp_path)
    cfg.embedding.model_id = "test/fake-clap"
    cfg.library.roots = [str(tmp_path / "sfx")]
    write_sine_wav(tmp_path / "sfx" / "a.wav", duration_s=0.5)
    store = SfxStore(cfg.db_dir)
    run_indexer(config=cfg, store=store, embedder=FakeEmbedder())
    host = ModelHost(cfg, factory=factory)
    app = create_app(config=cfg, store=store, model=host)
    return (
        TestClient(app, client=("127.0.0.1", 50000)),
        TestClient(app, client=("192.168.1.50", 50000)),
        host,
    )


def test_model_status_endpoint(tmp_path: Path) -> None:
    local, lan, host = _app(tmp_path, Factory())
    assert local.get("/api/model").json() == {"state": "unloaded", "device": None, "error": None}
    assert lan.get("/api/model").status_code == 200
    assert local.get("/api/health").json()["model_state"] == "unloaded"
    local.post("/api/search", json={"query": "thunder"})
    assert local.get("/api/model").json()["state"] == "ready"
    # Settings are config.toml only: nothing in the API changes them.
    assert local.put("/api/model/settings", json={"keep_warm_minutes": 5}).status_code in (404, 405)
    host.close()


def test_a_failed_model_load_is_a_503_with_the_reason(tmp_path: Path) -> None:
    local, _, host = _app(tmp_path, Factory(fail=1))
    resp = local.post("/api/search", json={"query": "thunder"})
    assert resp.status_code == 503
    assert "out of memory" in resp.json()["detail"]
    assert local.get("/api/model").json()["state"] == "failed"


# --- the model process ----------------------------------------------------------------------

FAKE = "tests.conftest:FakeEmbedder"


REPO = Path(__file__).resolve().parents[1]


@pytest.fixture()
def in_repo(monkeypatch: pytest.MonkeyPatch) -> None:
    # The model process imports the fake from `tests`. It never imports from its working folder,
    # so the repository root reaches it through PYTHONPATH.
    monkeypatch.setenv("PYTHONPATH", str(REPO))


@pytest.mark.usefixtures("in_repo")
def test_model_process_embeds_like_the_model_and_ends_on_close() -> None:
    proc_emb = ProcessEmbedder({"embedding_dim": 16}, factory=FAKE)
    local = FakeEmbedder(embedding_dim=16)
    try:
        assert proc_emb.model_id == local.model_id and proc_emb.embedding_dim == 16
        assert proc_emb.alive and proc_emb.device == "cpu"
        assert np.allclose(proc_emb.embed_text("rain"), local.embed_text("rain"))
        samples = (np.sin(np.arange(48000 * 3) / 20.0) * 0.3).astype(np.float32)
        a, b = proc_emb.embed_audio(samples), local.embed_audio(samples)
        assert np.allclose(a.file_vec, b.file_vec) and a.chunk_indices == b.chunk_indices
        assert proc_emb.gpu_memory_mb() == 0.0
    finally:
        proc_emb.close()
    assert not proc_emb.alive
    assert proc_emb._proc.poll() is not None, "closing must end the process"
    with pytest.raises(ModelProcessDied):
        proc_emb.embed_text("rain")


@pytest.mark.usefixtures("in_repo")
def test_a_killed_model_process_is_reported_not_hung() -> None:
    proc_emb = ProcessEmbedder({}, factory=FAKE)
    proc_emb._proc.kill()
    proc_emb._proc.wait(10)
    assert not proc_emb.alive
    with pytest.raises(ModelProcessDied):
        proc_emb.embed_text("rain")
    proc_emb.close()


@pytest.mark.usefixtures("in_repo")
def test_the_model_process_never_imports_from_the_working_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A folder the CLI runs from can hold anything; a planted module must not shadow numpy.
    marker = tmp_path / "planted-ran"
    (tmp_path / "numpy.py").write_text(
        f"open({str(marker)!r}, 'w').close()\nraise SystemExit(7)\n", encoding="utf-8"
    )
    monkeypatch.chdir(tmp_path)
    proc_emb = ProcessEmbedder({"embedding_dim": 16}, factory=FAKE)
    try:
        assert proc_emb.embedding_dim == 16
    finally:
        proc_emb.close()
    assert not marker.exists()


@pytest.mark.usefixtures("in_repo")
def test_a_model_that_fails_to_load_is_a_load_error() -> None:
    with pytest.raises(ModelLoadError, match="No module named"):
        ProcessEmbedder({}, factory="tests.no_such_module:Nothing")


def test_the_app_process_never_imports_torch() -> None:
    import subprocess

    code = (
        "import sys, featherfoley.api, featherfoley.cli, featherfoley.mcp_server;"
        "print('torch' in sys.modules)"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "False"


def test_shutting_down_during_a_load_closes_the_new_model(tmp_path: Path) -> None:
    gate = threading.Event()
    factory = Factory(gate=gate)
    host = _host(tmp_path, factory, Clock())
    errors: list[Exception] = []

    def borrow() -> None:
        try:
            with host.use():
                pass
        except ModelLoadError as exc:
            errors.append(exc)

    t = threading.Thread(target=borrow)
    t.start()
    assert _wait_for(lambda: host.state == "loading")
    host.close()
    gate.set()
    t.join(5)
    assert errors and factory.made[0].closed
    assert host.state == "unloaded"


def test_a_job_borrows_a_new_model_when_its_process_dies(tmp_path: Path) -> None:
    factory = Factory()
    host = _host(tmp_path, factory, Clock())
    with host.lazy() as model:
        model.embed_texts(["a"])
        factory.made[0].alive = False
        model.embed_texts(["b"])
        assert factory.loads == 2 and factory.made[0].closed
        assert host._holders == 1, "the dead model's borrow was given back"
    assert host._holders == 0
