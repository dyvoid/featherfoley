"""Embedding vocabulary shared by the model and its callers: the embedder protocol, deterministic
48 kHz windowing and vector helpers. Free of torch, so the app process can slice audio and talk to
the model without importing it (the model itself runs in its own process, ADR 0024)."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

import numpy as np
import numpy.typing as npt


@dataclass(frozen=True)
class AudioWindow:
    chunk_idx: int
    start_s: float
    end_s: float
    samples: npt.NDArray[np.float32]


@dataclass(frozen=True)
class EmbeddedFileResult:
    chunk_indices: list[int]
    start_times: list[float]
    end_times: list[float]
    chunk_vecs: npt.NDArray[np.float32]
    file_vec: npt.NDArray[np.float32]


class EmbedderProtocol(Protocol):
    @property
    def model_id(self) -> str: ...

    @property
    def embedding_dim(self) -> int: ...

    def embed_windows(
        self, windows: Sequence[npt.NDArray[np.float32]]
    ) -> npt.NDArray[np.float32]: ...

    def embed_audio(
        self,
        samples: npt.NDArray[np.float32],
        sample_rate: int = 48000,
    ) -> EmbeddedFileResult: ...

    def embed_text(self, query: str) -> npt.NDArray[np.float32]: ...

    def embed_texts(self, queries: Sequence[str]) -> npt.NDArray[np.float32]: ...


def l2_normalize(vecs: npt.NDArray[np.float32]) -> npt.NDArray[np.float32]:
    arr = np.asarray(vecs, dtype=np.float32)
    if arr.ndim == 1:
        norm = float(np.linalg.norm(arr))
        if norm <= 1e-12:
            return arr
        return (arr / norm).astype(np.float32)
    norms = np.linalg.norm(arr, axis=-1, keepdims=True)
    norms = np.where(norms <= 1e-12, 1.0, norms)
    return (arr / norms).astype(np.float32)


def compute_mean_file_vec(chunk_vecs: npt.NDArray[np.float32]) -> npt.NDArray[np.float32]:
    if chunk_vecs.ndim == 1:
        return l2_normalize(chunk_vecs)
    mean_vec = np.mean(chunk_vecs.astype(np.float64), axis=0).astype(np.float32)
    return l2_normalize(mean_vec)


def slice_audio_windows(
    samples: npt.NDArray[np.float32],
    sample_rate: int = 48000,
    window_s: float = 10.0,
    hop_s: float = 5.0,
    max_chunks_per_file: int = 120,
) -> list[AudioWindow]:
    if sample_rate <= 0:
        raise ValueError(f"sample_rate must be positive, got {sample_rate}")
    win_samples = max(1, int(round(window_s * sample_rate)))
    hop_samples = max(1, int(round(hop_s * sample_rate)))
    total_samples = int(samples.shape[0])

    if total_samples == 0:
        zeros = np.zeros(win_samples, dtype=np.float32)
        return [AudioWindow(chunk_idx=0, start_s=0.0, end_s=0.0, samples=zeros)]

    if total_samples <= win_samples:
        dur_s = float(total_samples) / float(sample_rate)
        return [
            AudioWindow(
                chunk_idx=0,
                start_s=0.0,
                end_s=dur_s,
                samples=samples.astype(np.float32, copy=False),
            )
        ]

    raw_n_chunks = 1 + math.ceil((total_samples - win_samples) / hop_samples)
    if max_chunks_per_file > 1 and raw_n_chunks > max_chunks_per_file:
        starts_f = np.linspace(0, total_samples - win_samples, max_chunks_per_file)
        starts = [int(round(float(s))) for s in starts_f]
    elif max_chunks_per_file == 1:
        starts = [0]
    else:
        starts = list(range(0, total_samples - win_samples, hop_samples))
        last_start = total_samples - win_samples
        if not starts or starts[-1] != last_start:
            starts.append(last_start)

    windows: list[AudioWindow] = []
    for idx, s_idx in enumerate(starts):
        e_idx = min(total_samples, s_idx + win_samples)
        seg = samples[s_idx:e_idx].astype(np.float32, copy=False)
        windows.append(
            AudioWindow(
                chunk_idx=idx,
                start_s=float(s_idx) / float(sample_rate),
                end_s=float(e_idx) / float(sample_rate),
                samples=seg,
            )
        )
    return windows
