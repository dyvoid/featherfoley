"""Multi-threaded CPU decode + GPU batched embedding indexer pipeline."""

from __future__ import annotations

import json
import logging
import os
import queue
import threading
import time
from collections.abc import Callable, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

from .config import Config
from .decode import DecodeError, decode_file
from .embed_common import (
    AudioWindow,
    EmbedderProtocol,
    compute_mean_file_vec,
    slice_audio_windows,
)
from .features import AcousticFeatures, compute_waveform_peaks, extract_features
from .metadata import extract_metadata
from .model_worker import ModelLoadError, ModelProcessDied
from .scan import (
    ScannedFile,
    compute_file_id,
    diff_manifest,
    is_unreachable,
    normalize_path,
    to_os_path,
    walk_roots,
)
from .store import ChunkRecord, FileRecord, SfxStore

logger = logging.getLogger(__name__)


@dataclass
class DecodedWorkItem:
    scanned: ScannedFile
    format_name: str
    sample_rate: int
    channels: int
    features: AcousticFeatures
    tags_json: str
    search_text: str
    windows: list[AudioWindow]
    peaks: list[float] | None = None
    error: str | None = None


@dataclass
class IndexStats:
    scanned_count: int = 0
    skipped_unchanged: int = 0
    to_index_count: int = 0
    indexed_ok: int = 0
    indexed_errors: int = 0
    marked_missing: int = 0
    total_chunks: int = 0
    total_audio_seconds: float = 0.0
    elapsed_seconds: float = 0.0
    files_per_min: float = 0.0
    audio_hours_per_min: float = 0.0
    audio_hours_per_hour: float = 0.0
    gpu_memory_mb: float = 0.0
    offline_roots: list[str] = field(default_factory=list)


def _failed_item(item: ScannedFile, error: str) -> DecodedWorkItem:
    """A work item for a file that could not be decoded; keeps its path-derived metadata."""
    try:
        tags_json, search_text = extract_metadata(path=item.path, root=item.root, probe_tags={})
    except Exception:
        tags_json, search_text = "{}", ""
    return DecodedWorkItem(
        scanned=item,
        format_name=item.ext,
        sample_rate=0,
        channels=0,
        features=AcousticFeatures(
            duration_s=0.0, lufs_integrated=None, peak_dbfs=-120.0, loop_score=None
        ),
        tags_json=tags_json,
        search_text=search_text,
        windows=[],
        peaks=None,
        error=error,
    )


def _decode_worker_fn(
    item: ScannedFile,
    ffmpeg_bin: str,
    ffprobe_bin: str,
    window_s: float,
    hop_s: float,
    max_chunks_per_file: int,
) -> DecodedWorkItem:
    try:
        decoded = decode_file(
            item.path,
            ffmpeg_bin=ffmpeg_bin,
            ffprobe_bin=ffprobe_bin,
            target_sr=48000,
        )
        feats = extract_features(decoded.samples, sample_rate=decoded.sample_rate)
        tags_json, search_text = extract_metadata(
            path=item.path,
            root=item.root,
            probe_tags=decoded.probe.tags,
        )
        windows = slice_audio_windows(
            samples=decoded.samples,
            sample_rate=decoded.sample_rate,
            window_s=window_s,
            hop_s=hop_s,
            max_chunks_per_file=max_chunks_per_file,
        )
        peaks = compute_waveform_peaks(decoded.samples, num_bins=200)
        return DecodedWorkItem(
            scanned=item,
            format_name=decoded.probe.format_name,
            sample_rate=decoded.probe.sample_rate,
            channels=decoded.probe.channels,
            features=feats,
            tags_json=tags_json,
            search_text=search_text,
            windows=windows,
            peaks=peaks,
            error=None,
        )
    except DecodeError as exc:
        return _failed_item(item, str(exc))
    except Exception as exc:
        return _failed_item(item, f"Unexpected decode error: {exc}")


def _get_gpu_memory_mb(embedder: EmbedderProtocol) -> float:
    """The model's peak GPU memory, when the embedder can tell (the real model can; fakes can't)."""
    probe = getattr(embedder, "gpu_memory_mb", None)
    if probe is None:
        return 0.0
    try:
        return float(probe())
    except Exception:
        return 0.0


def _embed_item(
    item: DecodedWorkItem, embedder: EmbedderProtocol
) -> tuple[FileRecord, list[ChunkRecord]]:
    """Embed a decoded file's windows into its `ok` file record and chunk records."""
    sf = item.scanned
    chunk_vecs_np = embedder.embed_windows([w.samples for w in item.windows])
    file_vec_np = compute_mean_file_vec(chunk_vecs_np)
    chunks = [
        ChunkRecord(
            file_id=sf.file_id,
            chunk_idx=w.chunk_idx,
            start_s=w.start_s,
            end_s=w.end_s,
            vec=np.asarray(cvec, dtype=np.float32),
        )
        for w, cvec in zip(item.windows, chunk_vecs_np, strict=True)
    ]
    f_rec = FileRecord(
        file_id=sf.file_id,
        path=sf.path,
        root=sf.root,
        size_bytes=sf.size_bytes,
        mtime_ns=sf.mtime_ns,
        format=item.format_name,
        duration_s=item.features.duration_s,
        sample_rate=item.sample_rate,
        channels=item.channels,
        lufs_integrated=item.features.lufs_integrated,
        peak_dbfs=item.features.peak_dbfs,
        loop_score=item.features.loop_score,
        tags_json=item.tags_json,
        search_text=item.search_text,
        file_vec=[float(x) for x in file_vec_np],
        embedding_model=embedder.model_id,
        status="ok",
        error=None,
        indexed_at=datetime.now(UTC),
    )
    return f_rec, chunks


#: Files in a row the model may fail to embed before the run stops: one bad file is an error
#: row, a broken model is not a reason to mark a whole library as errors.
MAX_EMBED_FAILURES_IN_A_ROW = 3

#: Unreadable files and folders named in the log per scan; a drive that drops out can have thousands.
MAX_UNREADABLE_LOGGED = 20


class _EmbedFailed(Exception):
    """The model could not embed one file."""


def _embed_failsafe(
    item: DecodedWorkItem, embedder: EmbedderProtocol
) -> tuple[FileRecord, list[ChunkRecord]]:
    """`_embed_item`, with a model process that died mid-call given one more try (the next call
    starts a new one). A model that cannot load stops the run; any other failure is this file's
    and raises `_EmbedFailed`."""
    for attempt in (1, 2):
        try:
            return _embed_item(item, embedder)
        except ModelLoadError:
            raise
        except ModelProcessDied as exc:
            if attempt == 2:
                raise _EmbedFailed(str(exc)) from exc
            logger.warning("The model process died on %s; trying once more", item.scanned.path)
        except Exception as exc:
            raise _EmbedFailed(str(exc)) from exc
    raise AssertionError("unreachable")


def _write_peaks_cache(peaks_dir: Path, item: DecodedWorkItem) -> None:
    """Best-effort write of the default-resolution waveform peaks for the web UI."""
    if item.peaks is None:
        return
    sf = item.scanned
    try:
        peak_tmp = peaks_dir / f"{sf.file_id}.json.tmp"
        peak_tmp.write_text(
            json.dumps(
                {
                    "file_id": sf.file_id,
                    "mtime_ns": sf.mtime_ns,
                    "duration_s": round(item.features.duration_s, 4),
                    "peaks": item.peaks,
                }
            ),
            encoding="utf-8",
        )
        peak_tmp.replace(peaks_dir / f"{sf.file_id}.json")
    except OSError:
        pass


def index_single_file(
    path: str | Path,
    root: str | Path,
    config: Config,
    store: SfxStore,
    embedder: EmbedderProtocol,
    rebuild_fts: bool = True,
) -> FileRecord:
    """Decode, extract features/metadata, embed, and upsert a single audio file. Indexing several
    in a row: pass rebuild_fts=False and call `store.rebuild_fts_index()` once after the last."""
    norm_file = normalize_path(path)
    norm_root = normalize_path(root)
    os_file = to_os_path(norm_file)
    st = os.stat(os_file)
    ext = os.path.splitext(norm_file)[1].lower().lstrip(".")
    scanned = ScannedFile(
        file_id=compute_file_id(norm_file),
        path=norm_file,
        root=norm_root,
        size_bytes=int(st.st_size),
        mtime_ns=int(st.st_mtime_ns),
        ext=ext or "wav",
    )

    store.verify_or_init_tables(
        embedding_model=embedder.model_id,
        embedding_dim=embedder.embedding_dim,
        reset=False,
    )

    decoded_item = _decode_worker_fn(
        item=scanned,
        ffmpeg_bin=config.paths.ffmpeg,
        ffprobe_bin=config.paths.ffprobe,
        window_s=config.embedding.window_s,
        hop_s=config.embedding.hop_s,
        max_chunks_per_file=config.embedding.max_chunks_per_file,
    )

    if decoded_item.error is not None:
        raise DecodeError(decoded_item.error)

    f_rec, chunks = _embed_item(decoded_item, embedder)
    config.peaks_dir.mkdir(parents=True, exist_ok=True)
    _write_peaks_cache(config.peaks_dir, decoded_item)
    store.upsert_batch([f_rec], chunks, rebuild_fts=rebuild_fts)
    return f_rec


def _update_throughput(stats: IndexStats, t0: float, embedder: EmbedderProtocol) -> None:
    elapsed = max(1e-6, time.perf_counter() - t0)
    audio_hours = stats.total_audio_seconds / 3600.0
    stats.elapsed_seconds = round(elapsed, 3)
    stats.files_per_min = round(((stats.indexed_ok + stats.indexed_errors) / elapsed) * 60.0, 2)
    stats.audio_hours_per_min = round((audio_hours / elapsed) * 60.0, 3)
    stats.audio_hours_per_hour = round(audio_hours / (elapsed / 3600.0), 2)
    stats.gpu_memory_mb = _get_gpu_memory_mb(embedder)


def _is_under(path_low: str, root_low: str) -> bool:
    return path_low == root_low or path_low.startswith(root_low + "/")


def _is_protected(path_low: str, prefixes: set[str]) -> bool:
    """True if path_low equals or lies under any prefix (rstripped, lower-case).

    Walks ancestors instead of scanning every prefix; stops at a drive (`d:`)
    or at the share of a UNC path (`//srv/share`), never above it.
    """
    p = path_low
    while True:
        if p in prefixes:
            return True
        i = p.rfind("/")
        if i < 0:
            return False
        if i == 0:
            return "" in prefixes and p != "/"
        parent = p[:i]
        if parent.startswith("//") and "/" not in parent[2:]:
            return False
        p = parent


def run_indexer(
    config: Config,
    store: SfxStore,
    embedder: EmbedderProtocol,
    roots: Sequence[str | Path] | None = None,
    limit: int | None = None,
    reindex: bool = False,
    progress_callback: Callable[[IndexStats], None] | None = None,
    retry_errors: bool = True,
) -> IndexStats:
    """Bring the index in step with the folders on disk. `retry_errors=False` leaves files that
    failed before alone until they change."""
    t0 = time.perf_counter()
    target_roots = [normalize_path(r) for r in (roots or config.library.roots)]

    store.verify_or_init_tables(
        embedding_model=embedder.model_id,
        embedding_dim=embedder.embedding_dim,
        reset=False,
    )

    # A configured root that is absent on disk (unplugged drive, unmounted
    # share) must not have its indexed files marked missing and their chunks
    # deleted; skip it from the manifest diff entirely.
    live_roots = [r for r in target_roots if os.path.isdir(to_os_path(r))]
    offline_roots = [r for r in target_roots if r not in live_roots]

    # The manifest is read before the walk: a file saved into the library while the walk runs
    # (a Studio save, `index_files`) is then either seen by the walk or absent from both, never
    # in the manifest alone, which would mark it missing.
    if limit is not None:
        existing_manifest = store.load_manifest(roots=None)
    elif live_roots:
        existing_manifest = store.load_manifest(roots=live_roots)
    else:
        existing_manifest = {}  # load_manifest treats an empty roots list as "all"
    walk_errors: list[str] = []
    # Only the roots the manifest was read for: one that comes online in between would have its
    # files taken for new ones and all indexed again.
    scanned_files = walk_roots(
        roots=live_roots,
        extensions=config.library.extensions,
        limit=limit,
        errors=walk_errors,
    )

    # A root that exists but looks unreadable or empty (unmounted mount point,
    # dropped network share) is treated as offline too.
    # Trade-off: deliberately deleting every file in a root will not mark them
    # missing; remove the root from the library instead.
    suspect_roots: list[str] = []
    errors_low = [normalize_path(e).lower() for e in walk_errors]
    if limit is None:
        scanned_low = [f.path.lower() for f in scanned_files]
        ok_low = [m.path.lower() for m in existing_manifest.values() if m.status == "ok"]
        for root in live_roots:
            rl = root.lower().rstrip("/")
            scanned_none = not any(_is_under(p, rl) for p in scanned_low)
            if scanned_none and any(_is_under(p, rl) for p in ok_low):
                suspect_roots.append(root)
    offline_roots.extend(suspect_roots)
    for offline in offline_roots:
        logger.warning("Skipping offline library root (not marking files missing): %s", offline)
    # Only the unreadable subtree is protected, not its whole root: a drive
    # root always errors on e.g. "System Volume Information".
    for unreadable in walk_errors[:MAX_UNREADABLE_LOGGED]:
        logger.warning("Unreadable (not marking missing): %s", unreadable)
    if len(walk_errors) > MAX_UNREADABLE_LOGGED:
        logger.warning("... and %d more", len(walk_errors) - MAX_UNREADABLE_LOGGED)
    protected = {r.lower().rstrip("/") for r in offline_roots} | {e.rstrip("/") for e in errors_low}

    diff = diff_manifest(
        scanned=scanned_files,
        existing=existing_manifest,
        reindex=reindex,
        mark_missing=(limit is None),
        retry_errors=retry_errors,
    )

    seen_folders: dict[str, bool] = {}

    def _may_exist(path: str) -> bool:
        if _is_protected(path.lower(), protected):
            return True
        # The innermost root, so an offline folder nested in a live one is judged by itself.
        owners = [r for r in live_roots if _is_under(path.lower(), r.lower().rstrip("/"))]
        return bool(owners) and is_unreachable(path, max(owners, key=len), seen_folders)

    missing_ids = [fid for fid in diff.missing_ids if not _may_exist(existing_manifest[fid].path)]
    if missing_ids:
        store.mark_missing(missing_ids)

    stats = IndexStats(
        scanned_count=len(scanned_files),
        skipped_unchanged=len(diff.unchanged_ids),
        to_index_count=len(diff.to_index),
        marked_missing=len(missing_ids),
        offline_roots=offline_roots,
    )

    if not diff.to_index:
        stats.elapsed_seconds = round(time.perf_counter() - t0, 3)
        stats.gpu_memory_mb = _get_gpu_memory_mb(embedder)
        if progress_callback:
            progress_callback(stats)
        return stats

    peaks_dir = config.peaks_dir
    peaks_dir.mkdir(parents=True, exist_ok=True)

    workers = max(1, config.indexing.decode_workers)
    max_queue_size = max(4, workers * 3)
    work_queue: queue.Queue[DecodedWorkItem | None] = queue.Queue(maxsize=max_queue_size)
    stop_event = threading.Event()
    consumer_done = threading.Event()

    def _resolve_future(fut: Future[DecodedWorkItem], item: ScannedFile) -> DecodedWorkItem:
        try:
            return fut.result()
        except Exception as exc:
            return _failed_item(item, f"Decode worker failed: {exc}")

    def _producer() -> None:
        def _safe_put(value: DecodedWorkItem | None) -> bool:
            while not stop_event.is_set():
                try:
                    work_queue.put(value, timeout=0.25)
                    return True
                except queue.Full:
                    continue
            return False

        def _put_sentinel() -> None:
            # Block until a live consumer drains a slot so no queued work is
            # lost; only evict once the consumer is gone.
            while not consumer_done.is_set():
                try:
                    work_queue.put(None, timeout=0.1)
                    return
                except queue.Full:
                    continue
            try:
                work_queue.put_nowait(None)
            except queue.Full:
                try:
                    work_queue.get_nowait()
                    work_queue.put_nowait(None)
                except (queue.Empty, queue.Full):
                    pass

        try:
            pool = ThreadPoolExecutor(max_workers=workers)
            in_flight: list[tuple[ScannedFile, Future[DecodedWorkItem]]] = []
            try:
                for item in diff.to_index:
                    if stop_event.is_set():
                        break
                    while len(in_flight) >= max_queue_size and not stop_event.is_set():
                        done_item, done_fut = in_flight.pop(0)
                        if not _safe_put(_resolve_future(done_fut, done_item)):
                            break
                    if stop_event.is_set():
                        break
                    fut = pool.submit(
                        _decode_worker_fn,
                        item,
                        config.paths.ffmpeg,
                        config.paths.ffprobe,
                        config.embedding.window_s,
                        config.embedding.hop_s,
                        config.embedding.max_chunks_per_file,
                    )
                    in_flight.append((item, fut))

                for pending_item, fut in in_flight:
                    if stop_event.is_set():
                        break
                    if not _safe_put(_resolve_future(fut, pending_item)):
                        break
            finally:
                if stop_event.is_set():
                    for _, fut in in_flight:
                        fut.cancel()
                    pool.shutdown(wait=False, cancel_futures=True)
                else:
                    pool.shutdown(wait=True)
        finally:
            _put_sentinel()

    producer_thread = threading.Thread(target=_producer, daemon=True)
    producer_thread.start()

    pending_files: list[FileRecord] = []
    pending_chunks: list[ChunkRecord] = []
    zero_vec = [0.0] * embedder.embedding_dim
    commit_every = max(1, config.indexing.commit_every_files)
    committed_first_ok = False
    embed_failures = 0

    try:
        while True:
            decoded_item = work_queue.get()
            if decoded_item is None:
                break

            sf = decoded_item.scanned

            error = decoded_item.error
            embedded: tuple[FileRecord, list[ChunkRecord]] | None = None
            if error is None:
                try:
                    embedded = _embed_failsafe(decoded_item, embedder)
                    embed_failures = 0
                except _EmbedFailed as exc:
                    # A file the model cannot embed is recorded as an error, like an
                    # undecodable one; a model that fails file after file stops the run.
                    embed_failures += 1
                    if embed_failures >= MAX_EMBED_FAILURES_IN_A_ROW:
                        raise RuntimeError(
                            f"The search model failed on {embed_failures} files in a row; "
                            f"last error: {exc}"
                        ) from exc
                    logger.warning("Could not embed %s: %s", sf.path, exc)
                    error = f"Embedding failed: {exc}"

            if embedded is None:
                pending_files.append(
                    FileRecord(
                        file_id=sf.file_id,
                        path=sf.path,
                        root=sf.root,
                        size_bytes=sf.size_bytes,
                        mtime_ns=sf.mtime_ns,
                        format=decoded_item.format_name,
                        duration_s=0.0,
                        sample_rate=0,
                        channels=0,
                        lufs_integrated=None,
                        peak_dbfs=-120.0,
                        loop_score=None,
                        tags_json=decoded_item.tags_json,
                        search_text=decoded_item.search_text,
                        file_vec=zero_vec,
                        embedding_model=embedder.model_id,
                        status="error",
                        error=error,
                        indexed_at=datetime.now(UTC),
                    )
                )
                stats.indexed_errors += 1
            else:
                f_rec, file_chunks = embedded
                pending_chunks.extend(file_chunks)
                pending_files.append(f_rec)
                _write_peaks_cache(peaks_dir, decoded_item)

                stats.indexed_ok += 1
                stats.total_chunks += len(decoded_item.windows)
                stats.total_audio_seconds += decoded_item.features.duration_s

            _update_throughput(stats, t0, embedder)

            should_commit_first = not committed_first_ok and stats.indexed_ok >= 1
            if should_commit_first or len(pending_files) >= commit_every:
                store.upsert_batch(pending_files, pending_chunks, rebuild_fts=False)
                pending_files.clear()
                pending_chunks.clear()
                if stats.indexed_ok >= 1:
                    committed_first_ok = True

            if progress_callback:
                try:
                    progress_callback(stats)
                except Exception:
                    pass

        if pending_files or pending_chunks:
            store.upsert_batch(pending_files, pending_chunks, rebuild_fts=True)
            pending_files.clear()
            pending_chunks.clear()
        else:
            store.rebuild_fts_index()
    finally:
        stop_event.set()
        consumer_done.set()
        producer_thread.join(timeout=15.0)

    store.create_vector_indices(embedder.embedding_dim)
    store.optimize_tables()

    _update_throughput(stats, t0, embedder)
    return stats
