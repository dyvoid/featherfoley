"""The search model in a process of its own (ADR 0024).

`ProcessEmbedder` starts `python -m featherfoley.model_worker`, which loads the model and answers
embedding requests over an authenticated loopback connection. Closing it ends that process, which
is the only way to hand every byte back, the GPU driver's context included: a model dropped inside
a long-lived process keeps that context until the process exits.

Why a fresh interpreter and not `multiprocessing`'s spawn: spawn re-imports the parent's main
module, which for a console script on Windows is the launcher; a plain `-m` start depends on
nothing but the installed package. It starts with `-P`, so the working folder is not on the
child's import path: a `numpy.py` or `torch.py` in whatever folder the CLI or MCP server runs from
must never be imported in its place. The connection is `multiprocessing.connection`, so arrays
travel as pickles, and the auth key is handed over on the child's stdin (never on its command
line, which other local users can read).

The parent never imports torch: the app process only slices audio and moves arrays.
"""

from __future__ import annotations

import logging
import os
import secrets
import subprocess
import sys
import threading
from collections.abc import Sequence
from multiprocessing.connection import Client, Connection, Listener
from typing import Any, Protocol

import numpy as np
import numpy.typing as npt

from .embed_common import EmbeddedFileResult

logger = logging.getLogger(__name__)

#: How long a closing model process gets to exit by itself before it is killed.
CLOSE_TIMEOUT_S = 10.0
#: The class the model process builds, as "module:attribute" (tests swap in a fake).
DEFAULT_FACTORY = "featherfoley.embed:ClapEmbedder"
#: How often a wait on the model process checks that the process is still alive.
_POLL_S = 0.25


def _has_fileno(stream: Any) -> bool:
    try:
        stream.fileno()
    except (AttributeError, OSError, ValueError):
        return False
    return True


class ModelLoadError(RuntimeError):
    """The model could not be loaded; the message says why."""


class ModelProcessDied(RuntimeError):
    """The model process ended while a request was waiting on it."""


class ProcessEmbedder:
    """An `EmbedderProtocol` whose model lives in a child process. Thread-safe: requests from
    several threads are sent one at a time, which is how the model runs them anyway."""

    def __init__(self, embedder_kwargs: dict[str, Any], factory: str = DEFAULT_FACTORY) -> None:
        self._lock = threading.Lock()
        self._closed = False
        self._broken = False
        authkey = secrets.token_bytes(32)
        listener = Listener(("127.0.0.1", 0), authkey=authkey)
        host, port = listener.address
        self._proc = subprocess.Popen(
            # -P: never import from the working folder (see the module docstring).
            [sys.executable, "-P", "-m", "featherfoley.model_worker", str(host), str(port)],
            stdin=subprocess.PIPE,
            # The model's output goes to stderr, the server's console: never stdout, which is the
            # protocol stream of an MCP server on stdio.
            stdout=sys.stderr.fileno() if _has_fileno(sys.stderr) else subprocess.DEVNULL,
            stderr=None,
            env={**os.environ, "PYTHONUNBUFFERED": "1"},
        )
        try:
            assert self._proc.stdin is not None
            self._proc.stdin.write(authkey.hex().encode("ascii") + b"\n")
            self._proc.stdin.close()
            self._conn = self._accept(listener)
            self._conn.send(("init", (factory, embedder_kwargs)))
            ready = self._recv()
        except BaseException:
            self._kill()
            if hasattr(self, "_conn"):
                self._conn.close()
            raise
        finally:
            listener.close()
        if ready[0] != "ready":
            self._kill()
            self._conn.close()
            raise ModelLoadError(str(ready[1]))
        meta: dict[str, Any] = ready[1]
        self._model_id = str(meta["model_id"])
        self._embedding_dim = int(meta["embedding_dim"])
        self.device = str(meta["device"])

    # --- connection -------------------------------------------------------------------------

    def _accept(self, listener: Listener) -> Connection:
        """Accept the child's connection, or fail if the child dies first."""
        result: dict[str, Any] = {}

        def accept() -> None:
            try:
                result["conn"] = listener.accept()
            except Exception as exc:  # noqa: BLE001 - reported below
                result["error"] = exc

        t = threading.Thread(target=accept, name="model-accept", daemon=True)
        t.start()
        while t.is_alive():
            t.join(_POLL_S)
            if t.is_alive() and self._proc.poll() is not None:
                raise ModelLoadError(
                    f"The model process exited during start-up (code {self._proc.returncode})"
                )
        if "conn" not in result:
            raise ModelLoadError(f"The model process did not connect: {result.get('error')}")
        conn: Connection = result["conn"]
        return conn

    def _recv(self) -> tuple[str, Any]:
        while not self._conn.poll(_POLL_S):
            if self._proc.poll() is not None:
                self._broken = True
                raise ModelProcessDied(
                    f"The model process exited unexpectedly (code {self._proc.returncode})"
                )
        try:
            msg: tuple[str, Any] = self._conn.recv()
        except (EOFError, OSError) as exc:
            self._broken = True
            raise ModelProcessDied("The model process closed the connection") from exc
        except Exception as exc:
            # An answer that cannot be read leaves the next one out of step with its request.
            self._broken = True
            raise ModelProcessDied(f"Unreadable answer from the model process: {exc}") from exc
        return msg

    def _call(self, op: str, *args: Any) -> Any:
        with self._lock:
            if self._closed:
                raise ModelProcessDied("The model was unloaded")
            if self._broken:
                raise ModelProcessDied("The model process is broken or dead")
            try:
                self._conn.send((op, args))
            except (OSError, ValueError) as exc:
                self._broken = True
                raise ModelProcessDied("The model process is gone") from exc
            status, payload = self._recv()
        if status == "error":
            raise RuntimeError(str(payload))
        return payload

    # --- EmbedderProtocol -------------------------------------------------------------------

    @property
    def model_id(self) -> str:
        return self._model_id

    @property
    def embedding_dim(self) -> int:
        return self._embedding_dim

    @property
    def alive(self) -> bool:
        return not self._closed and not self._broken and self._proc.poll() is None

    def embed_windows(self, windows: Sequence[npt.NDArray[np.float32]]) -> npt.NDArray[np.float32]:
        out: npt.NDArray[np.float32] = self._call("embed_windows", list(windows))
        return out

    def embed_audio(
        self, samples: npt.NDArray[np.float32], sample_rate: int = 48000
    ) -> EmbeddedFileResult:
        out: EmbeddedFileResult = self._call("embed_audio", samples, sample_rate)
        return out

    def embed_text(self, query: str) -> npt.NDArray[np.float32]:
        out: npt.NDArray[np.float32] = self._call("embed_text", query)
        return out

    def embed_texts(self, queries: Sequence[str]) -> npt.NDArray[np.float32]:
        out: npt.NDArray[np.float32] = self._call("embed_texts", list(queries))
        return out

    def gpu_memory_mb(self) -> float:
        return float(self._call("gpu_memory_mb"))

    # --- shutdown ---------------------------------------------------------------------------

    def close(self) -> None:
        """End the model process; everything it held goes back to the system."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            try:
                self._conn.send(("close", ()))
            except (OSError, ValueError):
                pass
            try:
                self._proc.wait(CLOSE_TIMEOUT_S)
            except subprocess.TimeoutExpired:
                logger.warning("The model process did not exit in time; stopping it")
                self._kill()
            try:
                self._conn.close()
            except OSError:
                pass

    def _kill(self) -> None:
        if self._proc.poll() is None:
            self._proc.kill()
            try:
                self._proc.wait(CLOSE_TIMEOUT_S)
            except subprocess.TimeoutExpired:
                pass


# --- child side -----------------------------------------------------------------------------


class _Channel(Protocol):
    """What `_serve` needs of its connection. On Windows typeshed types `Client(...)` as
    `Connection | PipeConnection`, so naming `Connection` here fails mypy there only."""

    def send(self, obj: Any) -> None: ...

    def recv(self) -> Any: ...


def _serve(conn: _Channel, factory: str, embedder_kwargs: dict[str, Any]) -> None:
    try:
        import importlib

        module_name, _, attr = factory.partition(":")
        embedder = getattr(importlib.import_module(module_name), attr)(**embedder_kwargs)
    except Exception as exc:  # noqa: BLE001 - every load failure goes back to the parent
        conn.send(("error", f"{type(exc).__name__}: {exc}"))
        return
    conn.send(
        (
            "ready",
            {
                "model_id": embedder.model_id,
                "embedding_dim": embedder.embedding_dim,
                "device": str(getattr(embedder, "device", "cpu")),
            },
        )
    )
    handlers: dict[str, Any] = {
        "embed_windows": embedder.embed_windows,
        "embed_audio": embedder.embed_audio,
        "embed_text": embedder.embed_text,
        "embed_texts": embedder.embed_texts,
        "gpu_memory_mb": getattr(embedder, "gpu_memory_mb", lambda: 0.0),
    }
    while True:
        try:
            op, args = conn.recv()
        except (EOFError, OSError):
            return  # the app went away: exit with it
        if op == "close":
            return
        handler = handlers.get(op)
        if handler is None:
            conn.send(("error", f"Unknown model request '{op}'"))
            continue
        try:
            result = handler(*args)
        except Exception as exc:  # noqa: BLE001 - reported to the caller
            conn.send(("error", f"{type(exc).__name__}: {exc}"))
            continue
        conn.send(("ok", result))


def main(argv: list[str] | None = None) -> None:
    args = sys.argv[1:] if argv is None else argv
    host, port = args[0], int(args[1])
    authkey = bytes.fromhex(sys.stdin.readline().strip())
    conn = Client((host, port), authkey=authkey)
    # The parent sends what to build as the first message.
    _, (factory, embedder_kwargs) = conn.recv()
    try:
        _serve(conn, factory, embedder_kwargs)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
