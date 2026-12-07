"""In-memory sources and stage cache for Studio renders (ADR 0011).

Sources and rendered stages share one byte budget and one least-recently-used order: a render
touches its source, so the sessions in use stay and abandoned ones (a closed tab that never
deleted its source) age out. The source a request adds or renders is never evicted by that
request. A stage larger than the whole budget is not cached.
"""

from __future__ import annotations

import secrets
import threading
from collections import OrderedDict
from dataclasses import dataclass

import numpy as np

from .dsp import Audio
from .modules import ModuleInfo


@dataclass(frozen=True)
class Source:
    id: str
    audio: Audio
    sample_rate: int

    @property
    def nbytes(self) -> int:
        return int(self.audio.nbytes)


@dataclass(frozen=True)
class Stage:
    audio: Audio
    #: Display info of every enabled module up to and including this stage, in stage order
    #: (keyed positionally rather than by module id because stage keys ignore module ids).
    infos: tuple[ModuleInfo, ...]

    @property
    def nbytes(self) -> int:
        return int(self.audio.nbytes)


def _frozen(audio: Audio) -> Audio:
    out = np.ascontiguousarray(audio, dtype=np.float32)
    out.flags.writeable = False
    return out


class FxStore:
    def __init__(self, budget_bytes: int) -> None:
        self.budget_bytes = budget_bytes
        self._lock = threading.Lock()
        # ("source", id) -> Source and ("stage", key) -> Stage, oldest use first.
        self._entries: OrderedDict[tuple[str, str], Source | Stage] = OrderedDict()
        self._used = 0
        self._generation: dict[str, int] = {}

    @property
    def used_bytes(self) -> int:
        with self._lock:
            return self._used

    def add_source(self, audio: Audio, sample_rate: int) -> Source:
        src = Source(secrets.token_hex(8), _frozen(audio), sample_rate)
        with self._lock:
            self._entries[("source", src.id)] = src
            self._used += src.nbytes
            self._evict(keep_source=src.id)
        return src

    def get_source(self, source_id: str) -> Source | None:
        with self._lock:
            entry = self._touch(("source", source_id))
            return entry if isinstance(entry, Source) else None

    def remove_source(self, source_id: str) -> bool:
        with self._lock:
            entry = self._entries.pop(("source", source_id), None)
            if entry is None:
                return False
            self._used -= entry.nbytes
            self._generation.pop(source_id, None)
            # Its stages are keyed by content and unreachable now; they age out.
            return True

    def get_stage(self, key: str) -> Stage | None:
        with self._lock:
            entry = self._touch(("stage", key))
            return entry if isinstance(entry, Stage) else None

    def put_stage(
        self, key: str, audio: Audio, infos: tuple[ModuleInfo, ...], source_id: str
    ) -> Stage:
        stage = Stage(_frozen(audio), infos)
        with self._lock:
            if stage.nbytes > self.budget_bytes:
                return stage
            old = self._entries.pop(("stage", key), None)
            if old is not None:
                self._used -= old.nbytes
            self._entries[("stage", key)] = stage
            self._used += stage.nbytes
            self._evict(keep_source=source_id)
        return stage

    def start_render(self, source_id: str) -> tuple[Source, int] | None:
        """Atomically look up `source_id` and start a new render generation for it."""
        with self._lock:
            entry = self._touch(("source", source_id))
            if not isinstance(entry, Source):
                return None
            gen = self._generation.get(source_id, 0) + 1
            self._generation[source_id] = gen
            return entry, gen

    def next_generation(self, source_id: str) -> int:
        """Start a render for `source_id`; earlier renders of it are superseded."""
        with self._lock:
            if ("source", source_id) not in self._entries:
                return 0
            gen = self._generation.get(source_id, 0) + 1
            self._generation[source_id] = gen
            return gen

    def is_current(self, source_id: str, generation: int) -> bool:
        with self._lock:
            return self._generation.get(source_id) == generation

    def _touch(self, k: tuple[str, str]) -> Source | Stage | None:
        entry = self._entries.get(k)
        if entry is not None:
            self._entries.move_to_end(k)
        return entry

    def _evict(self, keep_source: str) -> None:
        keep = ("source", keep_source)
        victims = iter(list(self._entries))
        while self._used > self.budget_bytes:
            k = next(victims, None)
            if k is None:
                break
            if k == keep:
                continue
            entry = self._entries.pop(k)
            self._used -= entry.nbytes
            if k[0] == "source":
                self._generation.pop(k[1], None)
