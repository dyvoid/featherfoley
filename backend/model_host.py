"""The one owner of the search model in a process (ADR 0024).

Everything that needs the model (search, find similar, indexing, save to library, the CLI's server
commands, MCP) borrows it from the `ModelHost` for the length of one job:

    with host.use() as model:
        model.embed_audio(...)

The host loads the model on the first borrow (one load, however many callers wait on it), counts
borrowers, and unloads it once nobody has used it for `[model] keep_warm_minutes` (-1: never).
An unload only ever happens with no borrowers, so a job never loses the model halfway.

States: unloaded -> loading -> ready -> unloading -> unloaded, and loading -> failed when a load
fails (the next borrow tries again). A model passed in from outside (tests, a caller that built
its own) is ready from the start and never unloaded.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterator, Sequence
from contextlib import ExitStack, contextmanager
from typing import TYPE_CHECKING, Any, Literal

import numpy as np
import numpy.typing as npt

from .config import Config
from .embed_common import EmbeddedFileResult, EmbedderProtocol
from .model_worker import ModelLoadError

if TYPE_CHECKING:
    from .store import SfxStore

logger = logging.getLogger(__name__)

ModelState = Literal["unloaded", "loading", "ready", "unloading", "failed"]

#: Recent text queries whose vectors are kept, so repeating one needs no model (even unloaded).
QUERY_CACHE_SIZE = 256


def embedder_kwargs(config: Config) -> dict[str, Any]:
    e = config.embedding
    return {
        "model_id": e.model_id,
        "precision": e.precision,
        "window_s": e.window_s,
        "hop_s": e.hop_s,
        "max_chunks_per_file": e.max_chunks_per_file,
        "batch_size": e.batch_size,
    }


def _process_factory(config: Config) -> EmbedderProtocol:
    from .model_worker import ProcessEmbedder

    return ProcessEmbedder(embedder_kwargs(config))


class ModelHost:
    def __init__(
        self,
        config: Config,
        embedder: EmbedderProtocol | None = None,
        factory: Callable[[Config], EmbedderProtocol] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._config = config
        self._factory = factory or _process_factory
        self._clock = clock
        self._cond = threading.Condition()
        self._owned = embedder is None
        self._embedder: EmbedderProtocol | None = embedder
        self._state: ModelState = "unloaded" if embedder is None else "ready"
        self._error: str | None = None
        self._load_gen = 0
        self._holders = 0
        self._last_used = clock()
        self._dim: int | None = (
            getattr(embedder, "embedding_dim", None) if embedder is not None else None
        )
        self._settings = config.model
        self._closed = False
        self._cache: OrderedDict[str, npt.NDArray[np.float32]] = OrderedDict()
        self._cache_lock = threading.Lock()
        self._reaper: threading.Thread | None = None

    # --- facts that never need the model ---------------------------------------------------

    @property
    def model_id(self) -> str:
        if self._embedder is not None and not self._owned:
            return self._embedder.model_id
        return self._config.embedding.model_id

    @property
    def known_dim(self) -> int | None:
        """The model's vector size once it has been loaded in this process, else None."""
        return self._dim

    @property
    def state(self) -> ModelState:
        with self._cond:
            return self._state

    def status(self) -> dict[str, Any]:
        with self._cond:
            device = getattr(self._embedder, "device", None) if self._embedder is not None else None
            return {
                "state": self._state,
                "device": str(device) if device else None,
                "error": self._error,
            }

    # --- borrowing --------------------------------------------------------------------------

    @contextmanager
    def use(self) -> Iterator[EmbedderProtocol]:
        """Borrow the model, loading it first when needed. Raises `ModelLoadError` when the load
        this call waited on failed."""
        emb = self._acquire()
        try:
            yield emb
        finally:
            self._release(emb)

    def _acquire(self) -> EmbedderProtocol:
        dead: list[EmbedderProtocol] = []
        try:
            return self._acquire_or_load(dead)
        finally:
            for d in dead:
                _close_quietly(d)

    def _acquire_or_load(self, dead: list[EmbedderProtocol]) -> EmbedderProtocol:
        """Borrow under the lock, or claim the load; a model process found dead goes to `dead`
        (closed by the caller, outside the lock)."""
        with self._cond:
            waited_gen: int | None = None
            while True:
                if self._closed:
                    raise ModelLoadError("The model host is shut down")
                emb = self._embedder
                if self._state == "ready" and emb is not None:
                    if self._owned and not getattr(emb, "alive", True):
                        # The model process died while idle: start over.
                        logger.warning("The search model process ended; loading it again")
                        self._embedder = None
                        self._state = "unloaded"
                        dead.append(emb)
                        continue
                    self._holders += 1
                    return emb
                if self._state in ("loading", "unloading"):
                    if self._state == "loading":
                        waited_gen = self._load_gen
                    self._cond.wait()
                    continue
                if self._state == "failed" and waited_gen == self._load_gen:
                    raise ModelLoadError(self._error or "The search model could not be loaded")
                # unloaded, or failed before this call arrived: this call loads it.
                self._state = "loading"
                self._error = None
                self._load_gen += 1
                gen = self._load_gen
                break
        return self._load(gen)

    def _load(self, gen: int) -> EmbedderProtocol:
        logger.info("Loading the search model %s", self._config.embedding.model_id)
        t0 = time.perf_counter()
        try:
            emb = self._factory(self._config)
        except BaseException as exc:
            with self._cond:
                self._state = "failed"
                self._error = str(exc) or type(exc).__name__
                self._cond.notify_all()
            if isinstance(exc, ModelLoadError):
                raise
            if isinstance(exc, Exception):
                raise ModelLoadError(str(exc)) from exc
            raise
        with self._cond:
            closed = self._closed
            if closed:
                self._state = "unloaded"
            else:
                self._embedder = emb
                self._dim = emb.embedding_dim
                self._state = "ready"
                self._holders += 1
            self._cond.notify_all()
        if closed:
            # Shut down while loading: the new model must not outlive the host.
            _close_quietly(emb)
            raise ModelLoadError("The model host is shut down")
        logger.info(
            "Search model ready on %s in %.1f s",
            getattr(emb, "device", "?"),
            time.perf_counter() - t0,
        )
        self._ensure_reaper()
        return emb

    def _release(self, emb: EmbedderProtocol) -> None:
        dead = False
        with self._cond:
            self._holders -= 1
            self._last_used = self._clock()
            if self._owned and self._embedder is emb and not getattr(emb, "alive", True):
                self._embedder = None
                self._state = "unloaded"
                dead = True
            self._cond.notify_all()
        if dead:
            _close_quietly(emb)

    def lazy(self, store: SfxStore | None = None) -> LazyModel:
        """A model handle that borrows on its first embedding call and holds the model until
        closed: for jobs (indexing) that may finish without embedding anything."""
        return LazyModel(self, store)

    # --- text queries -----------------------------------------------------------------------

    def embed_text(self, query: str) -> npt.NDArray[np.float32]:
        key = query.strip()
        with self._cache_lock:
            hit = self._cache.get(key)
            if hit is not None:
                self._cache.move_to_end(key)
                return hit
        with self.use() as emb:
            vec = emb.embed_text(key)
        with self._cache_lock:
            self._cache[key] = vec
            self._cache.move_to_end(key)
            while len(self._cache) > QUERY_CACHE_SIZE:
                self._cache.popitem(last=False)
        return vec

    # --- loading and unloading on schedule --------------------------------------------------

    def start_warm(self) -> None:
        """Load the model in the background ([model] start_warm); returns at once."""

        def warm() -> None:
            try:
                with self.use():
                    pass
            except Exception as exc:  # noqa: BLE001 - shown through status() and the next search
                logger.warning("start_warm: the search model could not be loaded: %s", exc)

        threading.Thread(target=warm, name="model-start-warm", daemon=True).start()

    def unload_if_idle(self) -> bool:
        """Unload when nobody holds the model and keep_warm_minutes (not -1) has passed.
        Returns whether it unloaded. The reaper thread calls this; tests call it directly."""
        with self._cond:
            if not self._idle_expired():
                return False
            emb = self._embedder
            self._state = "unloading"
            self._embedder = None
        self._close_embedder(emb)
        return True

    def _idle_expired(self) -> bool:
        return (
            self._owned
            and not self._closed
            and self._keep_warm_s() is not None
            and self._state == "ready"
            and self._holders == 0
            and self._clock() - self._last_used >= (self._keep_warm_s() or 0.0)
        )

    def _keep_warm_s(self) -> float | None:
        """Seconds to keep an unused model loaded; None = until the process quits."""
        minutes = self._settings.keep_warm_minutes
        return None if minutes < 0 else minutes * 60.0

    def _close_embedder(self, emb: EmbedderProtocol | None) -> None:
        try:
            close = getattr(emb, "close", None)
            if close is not None:
                close()
            logger.info("Search model unloaded")
        except Exception as exc:  # noqa: BLE001 - an unload must always reach "unloaded"
            logger.warning("Unloading the search model failed: %s", exc)
        finally:
            with self._cond:
                self._state = "unloaded"
                self._cond.notify_all()

    def _ensure_reaper(self) -> None:
        if not self._owned:
            return
        with self._cond:
            if self._reaper is not None or self._closed:
                return
            self._reaper = threading.Thread(target=self._reap, name="model-idle", daemon=True)
            self._reaper.start()

    def _reap(self) -> None:
        while True:
            with self._cond:
                if self._closed:
                    return
                timeout: float | None = None
                # While borrowed, the last release wakes this up (it notifies).
                keep_s = self._keep_warm_s()
                if keep_s is not None and self._state == "ready" and not self._holders:
                    deadline = self._last_used + keep_s
                    timeout = max(0.05, deadline - self._clock())
                self._cond.wait(timeout)
            self.unload_if_idle()

    def close(self) -> None:
        """Unload for good (server shutdown)."""
        with self._cond:
            if self._closed:
                return
            self._closed = True
            emb = self._embedder if self._owned else None
            self._embedder = None if self._owned else self._embedder
            self._cond.notify_all()
        if emb is not None:
            self._close_embedder(emb)


def _close_quietly(emb: EmbedderProtocol) -> None:
    close = getattr(emb, "close", None)
    if close is None:
        return
    try:
        close()
    except Exception as exc:  # noqa: BLE001 - nothing more to do with a model being dropped
        logger.warning("Closing the search model failed: %s", exc)


class LazyModel:
    """`EmbedderProtocol` over a host that borrows the model on first use and keeps it until
    `close()`. Its size comes from the host or the index when known, so a job with nothing to
    embed never loads the model."""

    def __init__(self, host: ModelHost, store: SfxStore | None) -> None:
        self._host = host
        self._store = store
        self._stack = ExitStack()
        self._emb: EmbedderProtocol | None = None
        self._lock = threading.Lock()

    def __enter__(self) -> LazyModel:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _get(self) -> EmbedderProtocol:
        with self._lock:
            if self._emb is not None and not getattr(self._emb, "alive", True):
                # The model process died mid-job: give the dead one back and borrow a new one,
                # so the rest of the job does not fail with it.
                self._stack.close()
                self._stack = ExitStack()
                self._emb = None
            if self._emb is None:
                self._emb = self._stack.enter_context(self._host.use())
            return self._emb

    def close(self) -> None:
        with self._lock:
            self._emb = None
            self._stack.close()

    @property
    def model_id(self) -> str:
        return self._host.model_id

    @property
    def embedding_dim(self) -> int:
        dim = self._host.known_dim
        if dim is None and self._store is not None:
            stored_model, stored_dim = self._store.get_stored_model_info()
            if stored_dim is not None and stored_model in (None, self.model_id):
                dim = stored_dim
        if dim is None:
            dim = self._get().embedding_dim
        return dim

    def embed_windows(self, windows: Sequence[npt.NDArray[np.float32]]) -> npt.NDArray[np.float32]:
        return self._get().embed_windows(windows)

    def embed_audio(
        self, samples: npt.NDArray[np.float32], sample_rate: int = 48000
    ) -> EmbeddedFileResult:
        return self._get().embed_audio(samples, sample_rate=sample_rate)

    def embed_text(self, query: str) -> npt.NDArray[np.float32]:
        return self._host.embed_text(query)

    def embed_texts(self, queries: Sequence[str]) -> npt.NDArray[np.float32]:
        return self._get().embed_texts(queries)

    def gpu_memory_mb(self) -> float:
        with self._lock:
            emb = self._emb
        probe = getattr(emb, "gpu_memory_mb", None) if emb is not None else None
        return float(probe()) if probe is not None else 0.0
