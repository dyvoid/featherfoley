"""FastAPI HTTP server for FeatherFoley."""

from __future__ import annotations

import dataclasses
import json
import logging
import math
import mimetypes
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from datetime import UTC
from email.utils import formatdate, parsedate_to_datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import soundfile as sf
from fastapi import Body, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool

from .asyncio_noise import install_connection_lost_filter
from .chain_routes import build_chain_router
from .commands import (
    COMMANDS,
    HTTP_STATUS,
    CommandContext,
    CommandError,
    LibrarySearchParams,
    library_roots,
    parse_model,
    run_command,
    search_page,
    similar_hits,
)
from .config import Config, load_config
from .decode import (
    MAX_CHANNELS,
    MAX_SAMPLE_RATE,
    MIN_SAMPLE_RATE,
    DecodeError,
    decode_audio_pcm,
    probe_audio,
)
from .embed_common import EmbedderProtocol
from .export_metadata import Marker, SourceLink, keeps_full_length
from .features import compute_waveform_peaks
from .ffmpeg import AUTO, input_args, resolve_ffmpeg
from .filenames import safe_stem, strip_known_extension
from .fx.routes import FX_HEADERS, build_fx_router
from .fx.store import FxStore
from .host_guard import HostGuard, is_ip_literal, machine_names
from .indexer import IndexStats, index_single_file, run_indexer
from .model_host import ModelHost
from .model_worker import ModelLoadError
from .scan import RootProbe, compute_file_id, indexed_os_path, normalize_path, to_os_path
from .search import SearchEngine
from .server_client import LIBRARY_ONLY_HEADER
from .store import FileRecord, ModelMismatchError, SfxStore, UserDataRecord
from .transcode import (
    EncodeSpec,
    TranscodeError,
    output_cap,
    parse_spec,
    stored_as,
    transcode_file,
)
from .version import package_version

logger = logging.getLogger(__name__)

NATIVE_BROWSER_EXTS: set[str] = {".mp3", ".ogg", ".opus", ".m4a", ".aac", ".flac"}


class BackgroundIndexManager:
    """Manages asynchronous background scanning and indexing for the Web UI."""

    def __init__(self, config: Config, store: SfxStore, engine: SearchEngine) -> None:
        self.config = config
        self.store = store
        self.engine = engine
        self._lock = threading.Lock()
        self._state: str = "idle"
        self._last_error: str | None = None
        self._latest_stats: IndexStats = IndexStats()
        self._pending_rescan: bool = False
        self._pending_reindex: bool = False
        self._thread: threading.Thread | None = None
        #: Shared with the library state route, which must not wait for a slow folder.
        self.root_probe = RootProbe()

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            st = self._latest_stats
            done = st.indexed_ok + st.indexed_errors
            total = st.to_index_count
            rem = max(0, total - done)
            eta_s = (rem / (st.files_per_min / 60.0)) if st.files_per_min > 0 else 0.0
            return {
                "state": self._state,
                "error": self._last_error,
                "scanned_count": st.scanned_count,
                "skipped_unchanged": st.skipped_unchanged,
                "to_index_count": total,
                "indexed_ok": st.indexed_ok,
                "indexed_errors": st.indexed_errors,
                "marked_missing": st.marked_missing,
                "total_chunks": st.total_chunks,
                "elapsed_seconds": st.elapsed_seconds,
                "files_per_min": st.files_per_min,
                "audio_hours_per_hour": st.audio_hours_per_hour,
                "gpu_memory_mb": st.gpu_memory_mb,
                "eta_seconds": round(eta_s, 1),
            }

    def trigger_scan(self, reindex: bool = False, retry_errors: bool = True) -> None:
        """Scan the library in the background; returns at once. A scan asked for while one runs
        follows it, and retries failed files."""
        with self._lock:
            if self._state == "running":
                self._pending_rescan = True
                if reindex:
                    self._pending_reindex = True
                return
            self._state = "running"
            self._last_error = None
            self._latest_stats = IndexStats()
            self._pending_rescan = False
            self._pending_reindex = False
            self._thread = threading.Thread(
                target=self._worker_loop,
                args=(reindex, retry_errors),
                daemon=True,
            )
            self._thread.start()

    def scan_on_start(self) -> None:
        """Pick up what changed on disk while the app was not running. Files that failed before
        and have not changed are left to a scan the user asks for: retrying them at every start
        would decode (and for long files, time out on) the same ones each time."""
        self.trigger_scan(retry_errors=False)

    def _worker_loop(self, initial_reindex: bool, retry_errors: bool = True) -> None:
        reindex = initial_reindex
        while True:
            roots = list(self.config.library.roots)
            if not roots:
                with self._lock:
                    self._state = "idle"
                return

            def _on_progress(st: IndexStats) -> None:
                # Snapshot: the indexer thread keeps mutating `st` after the call.
                with self._lock:
                    self._latest_stats = dataclasses.replace(st)

            try:
                # Settle which folders are offline first: the web app stops asking for the library
                # state when the scan ends, so the answer has to be there by then.
                self.root_probe.check([normalize_path(r) for r in roots], timeout_s=None)
                # The model loads only when a file needs embedding, and stays for the whole run.
                with self.engine.model.lazy(self.store) as model:
                    final_stats = run_indexer(
                        config=self.config,
                        store=self.store,
                        embedder=model,
                        roots=roots,
                        reindex=reindex,
                        progress_callback=_on_progress,
                        retry_errors=retry_errors,
                    )
                with self._lock:
                    self._latest_stats = final_stats
            except Exception as exc:
                logger.exception("Background indexing failed")
                with self._lock:
                    # Some exceptions (KeyError(), a bare assert) stringify to nothing.
                    self._last_error = str(exc) or f"{type(exc).__name__}: {exc}"
                    self._state = "error"
                return

            with self._lock:
                if self._pending_rescan:
                    self._pending_rescan = False
                    reindex = self._pending_reindex
                    self._pending_reindex = False
                    retry_errors = True
                    self._latest_stats = IndexStats()
                    continue
                self._state = "idle"
                return


def _pick_folder_native() -> str | None:
    script = (
        "import tkinter as tk\n"
        "from tkinter import filedialog\n"
        "root = tk.Tk()\n"
        "root.withdraw()\n"
        "root.attributes('-topmost', True)\n"
        "folder = filedialog.askdirectory(title='Select SFX Library Folder')\n"
        "root.destroy()\n"
        "print(folder or '')\n"
    )
    try:
        proc = subprocess.run(
            # -P: never import from the working folder (ADR 0036).
            [sys.executable, "-P", "-c", script],
            capture_output=True,
            text=True,
            timeout=120.0,
            check=False,
        )
        chosen = proc.stdout.strip()
        return normalize_path(chosen) if chosen else None
    except Exception:
        return None


def _needs_transcode(file_row: dict[str, Any]) -> bool:
    path_str = str(file_row.get("path") or "")
    ext = Path(path_str).suffix.lower()
    fmt = str(file_row.get("format") or "").lower()
    channels = int(file_row.get("channels") or 1)

    if ext in (".aif", ".aiff", ".wma"):
        return True
    if ext == ".wav":
        if channels > 2:
            return True
        # "unknown": a WAV the in-process probe could not read (ADR 0012), so a codec the
        # browser is unlikely to play either.
        if any(c in fmt for c in ("pcm_s24", "pcm_s32", "pcm_f64", "adpcm", "unknown")):
            return True
        return False
    if ext in NATIVE_BROWSER_EXTS:
        return channels > 2
    return True


def _ensure_transcoded_wav(
    file_row: dict[str, Any],
    transcode_dir: Path,
    ffmpeg_bin: str = AUTO,
) -> Path:
    transcode_dir.mkdir(parents=True, exist_ok=True)
    fid = str(file_row["file_id"])
    mtime_ns = int(file_row.get("mtime_ns") or 0)
    cached_path = transcode_dir / f"{fid}_{mtime_ns}.wav"
    if cached_path.is_file() and cached_path.stat().st_size > 44:
        # mtime is last use, so the prune evicts what was played longest ago. Touched at most
        # hourly: the mtime is also the file's ETag, which must hold across one playback's
        # range requests and between plays.
        try:
            if time.time() - cached_path.stat().st_mtime > _TRANSCODE_TOUCH_S:
                os.utime(cached_path)
        except OSError:
            pass
        return cached_path

    src_os = to_os_path(str(file_row["path"]))
    out_channels = min(2, max(1, int(file_row.get("channels") or 1)))
    tmp_path = transcode_dir / f"{fid}_{mtime_ns}.{os.getpid()}_{threading.get_ident()}.tmp.wav"
    out_cap = output_cap(src_os)
    cmd = [
        resolve_ffmpeg(ffmpeg_bin),
        "-nostdin",
        "-y",
        "-v",
        "error",
        *input_args(src_os),
        "-vn",
        "-ac",
        str(out_channels),
        "-ar",
        "48000",
        "-acodec",
        "pcm_s16le",
        *("-fs", str(out_cap)),
        str(tmp_path),
    ]
    try:
        try:
            proc = subprocess.run(cmd, capture_output=True, timeout=120.0, check=False)
        except subprocess.TimeoutExpired as exc:
            raise HTTPException(status_code=500, detail="Converting the audio timed out") from exc
        except OSError as exc:
            logger.warning("Playback conversion of %s could not start: %s", src_os, exc)
            raise HTTPException(status_code=500, detail="The audio could not be converted") from exc
        if proc.returncode == 0 and tmp_path.is_file() and tmp_path.stat().st_size >= out_cap:
            logger.warning("Playback conversion of %s stopped at its size cap", src_os)
            raise HTTPException(status_code=500, detail="The audio could not be converted")
        if proc.returncode != 0 or not tmp_path.is_file():
            stderr_txt = proc.stderr.decode("utf-8", errors="replace").strip()
            logger.warning("Playback conversion of %s failed: %s", src_os, stderr_txt)
            raise HTTPException(status_code=500, detail="The audio could not be converted")
        try:
            tmp_path.replace(cached_path)
        except OSError:
            # Another request may be streaming cached_path; serve it if valid.
            if not (cached_path.is_file() and cached_path.stat().st_size > 44):
                raise
    finally:
        tmp_path.unlink(missing_ok=True)
    _prune_transcode_cache(transcode_dir, keep=cached_path)
    return cached_path


#: A cache hit refreshes the file's last-use time only once it is this old (seconds).
_TRANSCODE_TOUCH_S = 3600

#: Byte budget of the transcode cache; the count limit and this one both apply.
TRANSCODE_CACHE_MAX_BYTES = 2 * 1024**3


def _prune_transcode_cache(
    transcode_dir: Path, max_files: int = 256, keep: Path | None = None
) -> None:
    """Evict least-recently-used cache files until the count and byte limits hold.

    `keep` (the file the current request serves) is never deleted. A file another request
    removed meanwhile is skipped rather than aborting the prune.
    """
    try:
        now = time.time()
        wavs: list[tuple[float, int, Path]] = []
        for p in transcode_dir.iterdir():
            try:
                st = p.stat()
            except OSError:
                continue
            if p.suffix == ".tmp" or p.name.endswith(".tmp.wav"):
                if now - st.st_mtime > 600:
                    try:
                        p.unlink(missing_ok=True)
                    except OSError:
                        pass
                continue
            if p.suffix == ".wav":
                wavs.append((st.st_mtime, st.st_size, p))
    except OSError:
        return
    wavs.sort(key=lambda t: t[0])
    total_bytes = sum(size for _, size, _ in wavs)
    count = len(wavs)
    for _, size, p in wavs:
        if count <= max_files and total_bytes <= TRANSCODE_CACHE_MAX_BYTES:
            break
        if keep is not None and p == keep:
            continue
        try:
            p.unlink(missing_ok=True)
        except OSError:
            continue
        count -= 1
        total_bytes -= size


def _etag(size: int, mtime_ns: int) -> str:
    return f'"{size:x}-{mtime_ns:x}"'


def _etag_matches(header: str, etag: str) -> bool:
    for part in header.split(","):
        tag = part.strip()
        if tag == "*" or tag.removeprefix("W/") == etag:
            return True
    return False


def _not_modified(request: Request, etag: str, mtime_s: float) -> bool:
    """True when the request's validators say the client's copy is current."""
    inm = request.headers.get("if-none-match")
    if inm is not None:
        return _etag_matches(inm, etag)
    ims = request.headers.get("if-modified-since")
    if ims:
        try:
            parsed = parsedate_to_datetime(ims)
            if parsed.tzinfo is None:
                # HTTP dates are GMT; a naive one would read as local time (and raise on
                # Windows before 1970).
                parsed = parsed.replace(tzinfo=UTC)
            since = parsed.timestamp()
        except (TypeError, ValueError, OverflowError, OSError):
            return False
        return int(mtime_s) <= since
    return False


def _iter_file_range(
    path: str | Path, start: int, length: int, chunk_size: int = 65536
) -> Iterator[bytes]:
    with open(path, "rb") as f:
        f.seek(start)
        remaining = length
        while remaining > 0:
            data = f.read(min(chunk_size, remaining))
            if not data:
                break
            remaining -= len(data)
            yield data


def _serve_file_with_range(
    request: Request,
    file_path: str | Path,
    media_type: str,
) -> Response:
    os_path = to_os_path(file_path)
    if not os.path.isfile(os_path):
        raise HTTPException(status_code=404, detail="The sound's file is missing")

    stat = os.stat(os_path)
    file_size = stat.st_size
    etag = _etag(file_size, stat.st_mtime_ns)
    range_header = request.headers.get("range") or request.headers.get("Range")
    # file_id is a hash of the path, so a file rewritten in place keeps its URL: always
    # revalidate, and let the validators make that cheap.
    common_headers = {
        "Accept-Ranges": "bytes",
        "Cache-Control": "no-cache",
        "ETag": etag,
        "Last-Modified": formatdate(stat.st_mtime, usegmt=True),
    }
    if _not_modified(request, etag, stat.st_mtime):
        return Response(status_code=304, headers=common_headers)

    if not range_header or not range_header.strip().lower().startswith("bytes="):
        headers = {**common_headers, "Content-Length": str(file_size)}
        if request.method == "HEAD":
            return Response(status_code=200, media_type=media_type, headers=headers)
        return StreamingResponse(
            _iter_file_range(os_path, 0, file_size),
            status_code=200,
            media_type=media_type,
            headers=headers,
        )

    range_spec = range_header.strip()[6:].split(",")[0].strip()
    if "-" not in range_spec:
        raise HTTPException(status_code=416, detail="Invalid Range header")

    start_str, end_str = range_spec.split("-", 1)
    try:
        if start_str == "":
            suffix_len = int(end_str)
            start = max(0, file_size - suffix_len)
            end = file_size - 1
        else:
            start = int(start_str)
            end = int(end_str) if end_str else file_size - 1
    except ValueError as exc:
        raise HTTPException(status_code=416, detail="Malformed Range values") from exc

    if start < 0 or start >= file_size or end < start:
        return Response(
            status_code=416,
            headers={**common_headers, "Content-Range": f"bytes */{file_size}"},
        )

    end = min(end, file_size - 1)
    content_length = end - start + 1
    headers = {
        **common_headers,
        "Content-Range": f"bytes {start}-{end}/{file_size}",
        "Content-Length": str(content_length),
    }
    if request.method == "HEAD":
        return Response(status_code=206, media_type=media_type, headers=headers)
    return StreamingResponse(
        _iter_file_range(os_path, start, content_length),
        status_code=206,
        media_type=media_type,
        headers=headers,
    )


def _peaks_response(
    request: Request, payload: dict[str, Any], f_row: dict[str, Any], bins: int
) -> Response:
    """Peaks with an ETag from the indexed mtime, so a rewritten source revalidates cheaply."""
    etag = f'"{int(f_row.get("mtime_ns") or 0):x}-{bins}"'
    headers = {"Cache-Control": "no-cache", "ETag": etag}
    inm = request.headers.get("if-none-match")
    if inm is not None and _etag_matches(inm, etag):
        return Response(status_code=304, headers=headers)
    return JSONResponse(content=payload, headers=headers)


_MAX_UPLOAD_BYTES = 256 * 1024 * 1024


async def _receive_wav(file: UploadFile, os_dest: str, max_bytes: int) -> None:
    """Stream an uploaded WAV to `os_dest` and check it really is one."""
    written = 0
    with open(os_dest, "wb") as out_f:
        while True:
            chunk = await file.read(1024 * 1024)
            if not chunk:
                break
            written += len(chunk)
            if written > max_bytes:
                raise HTTPException(status_code=413, detail="Edited audio file too large")
            await run_in_threadpool(out_f.write, chunk)
    if written < 44:
        raise HTTPException(status_code=400, detail="The edited audio is empty")
    try:
        wav_info = sf.info(os_dest)
        wav_ok = (
            wav_info.format in ("WAV", "WAVEX")
            and wav_info.frames > 0
            and MIN_SAMPLE_RATE <= wav_info.samplerate <= MAX_SAMPLE_RATE
            and 1 <= wav_info.channels <= MAX_CHANNELS
        )
    except Exception:
        wav_ok = False
    if not wav_ok:
        raise HTTPException(status_code=400, detail="Edited audio is not a valid WAV file")


def _safe_stem(name: str) -> str:
    """A filename stem safe on Windows; raises 400 when nothing usable is left."""
    safe = safe_stem(name)
    if not safe:
        raise HTTPException(status_code=400, detail="Invalid filename")
    return safe


def _free_target(parent_dir: Path, stem: str, ext: str, overwrite: bool) -> Path:
    """`parent_dir/stem+ext`, numbered `_2`, `_3`, ... unless overwriting."""
    candidate = parent_dir / f"{stem}{ext}"
    if not overwrite:
        counter = 2
        while os.path.exists(to_os_path(candidate)):
            candidate = parent_dir / f"{stem}_{counter}{ext}"
            counter += 1
    return candidate


_LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}


def _is_local_client(request: Request) -> bool:
    """True when the request comes from the machine running the server."""
    client = request.client
    if client is None:
        return False
    host = client.host
    if host in _LOOPBACK_HOSTS:
        return True
    # IPv4-mapped loopback (::ffff:127.0.0.1) as reported by dual-stack sockets.
    return host.lower().startswith("::ffff:127.")


def _require_local(request: Request) -> None:
    """Host-machine-only actions (folder setup, reveal, library writes) refuse LAN clients."""
    if not _is_local_client(request):
        raise HTTPException(
            status_code=403,
            detail="This action is only available on the machine running FeatherFoley",
        )


#: On every response: no other site may frame the app (a framed page's clicks would reach
#: host-only actions as this origin's own), and no response is sniffed into another type.
_SECURITY_HEADERS = {
    "X-Frame-Options": "DENY",
    "Content-Security-Policy": "frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
}

#: Longest the library state waits for the folders to answer. The page shows nothing until it has
#: that state, so a sleeping disk or an unreachable share must not hold it; the last known answer
#: is used meanwhile.
ROOT_CHECK_WAIT_S = 0.5

#: Waveform peaks the UI asks for; the only size cached on disk.
DEFAULT_PEAK_BINS = 200


def _origin_allowed(origin: str, host_header: str, server_port: int | None) -> bool:
    """A mutating browser request is allowed from this server's own page: on loopback (this
    port; the dev server's proxy presents its page as that), or over the LAN addressed by IP."""
    try:
        parts = urlsplit(origin)
        origin_host = parts.hostname or ""
        origin_port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError:
        return False
    if origin_host in _LOOPBACK_HOSTS:
        # Only this app's own page: another web app on some other localhost port (or a script
        # injected into one) must not drive host-only actions.
        return origin_port == server_port
    # Same-origin: the page was served by this server (e.g. over the LAN), so the
    # Origin's authority equals the Host the browser addressed. Cross-site pages
    # carry their own origin and stay blocked. Only an IP address counts: a
    # DNS-rebound site is same-origin by construction but always uses a domain
    # name, so accepting names would let any website drive the API.
    if not host_header or parts.netloc.lower() != host_header.strip().lower():
        return False
    return is_ip_literal(origin_host)


def _list_built_files(web_dist: Path) -> dict[str, Path]:
    """Every regular file of the web build, by its URL path relative to the build folder."""
    files: dict[str, Path] = {}
    for folder, _dirs, names in os.walk(web_dist):
        for name in names:
            path = Path(folder) / name
            if path.is_file() and not path.is_symlink():
                files[path.relative_to(web_dist).as_posix()] = path
    return files


def create_app(
    config: Config | None = None,
    store: SfxStore | None = None,
    embedder: EmbedderProtocol | None = None,
    model: ModelHost | None = None,
) -> FastAPI:
    cfg = config or load_config()
    st = store or SfxStore(cfg.db_dir)
    engine = SearchEngine(config=cfg, store=st, embedder=embedder, model=model)
    index_mgr = BackgroundIndexManager(config=cfg, store=st, engine=engine)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        install_connection_lost_filter()
        yield
        # The model process ends with the server.
        engine.model.close()

    app = FastAPI(title="FeatherFoley API", version=package_version(), lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        # Other local tools (e.g. web UIs on other dev-server ports) may fetch dropped audio
        # URLs cross-origin: reads only. The dev server reaches the API through its proxy.
        allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$",
        allow_credentials=False,
        allow_methods=["GET", "HEAD"],
        allow_headers=["*"],
        expose_headers=["Content-Range", "Accept-Ranges", "Content-Length", *FX_HEADERS],
    )

    @app.middleware("http")
    async def local_origin_guard(request: Request, call_next: Any) -> Response:
        # Browsers always send Origin on mutating requests; local tools don't.
        # Rejects browser-originated CSRF from arbitrary websites while allowing
        # the UI served by this server itself (loopback or LAN address).
        if request.method in ("POST", "PUT", "DELETE", "PATCH"):
            origin = request.headers.get("origin") or ""
            server = request.scope.get("server")
            port = server[1] if server else None
            if origin and not _origin_allowed(origin, request.headers.get("host") or "", port):
                return JSONResponse(
                    status_code=403,
                    content={"detail": "Forbidden origin"},
                    headers=_SECURITY_HEADERS,
                )
        response: Response = await call_next(request)
        response.headers.update(_SECURITY_HEADERS)
        return response

    # Outermost: a DNS-rebound request is refused before anything else sees it (ADR 0037).
    # The machine's names are looked up now, not on the event loop at the first request.
    machine_names()
    app.add_middleware(HostGuard, headers=_SECURITY_HEADERS)

    app.state.config = cfg
    app.state.store = st
    app.state.engine = engine
    app.state.index_mgr = index_mgr
    fx_store = FxStore(cfg.studio.fx_cache_mb * 1024 * 1024)
    app.state.fx_store = fx_store
    app.include_router(build_fx_router(cfg, st, fx_store))
    app.include_router(build_chain_router(cfg, _require_local))

    @app.exception_handler(ModelMismatchError)
    async def model_mismatch_handler(request: Request, exc: ModelMismatchError) -> JSONResponse:
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    @app.exception_handler(ModelLoadError)
    async def model_load_handler(request: Request, exc: ModelLoadError) -> JSONResponse:
        return JSONResponse(
            status_code=503,
            content={"detail": f"The search model could not be loaded: {exc}"},
        )

    @app.get("/api/model")
    def api_model_status() -> dict[str, Any]:
        """Whether the search model is in memory (ADR 0024). Polled by the web app while a search
        waits, so it can say the model is loading."""
        return engine.model.status()

    @app.get("/api/health")
    def api_health(request: Request) -> dict[str, Any]:
        if not _is_local_client(request):
            return {"status": "ok"}
        # Lets a local CLI check that this server serves its library with its model (CLI2).
        return {
            "status": "ok",
            "database_path": str(cfg.db_dir),
            "embedding_model": engine.embedder_model_id,
            "model_state": engine.model.state,
        }

    def _ctx(library_only: bool = False) -> CommandContext:
        return CommandContext(
            config=cfg, store=st, engine=engine, indexer=index_mgr, library_only=library_only
        )

    def _http_error(exc: CommandError) -> HTTPException:
        """A command failure as the routes report it: the command's status and message."""
        return HTTPException(status_code=HTTP_STATUS[exc.code], detail=exc.message)

    @app.post("/api/commands/{name}")
    def api_run_command(
        name: str, request: Request, params: dict[str, Any] = Body(default_factory=dict)
    ) -> JSONResponse:
        """Run a shared command with this server's warm engine (ADR 0013). The CLI's fast path,
        and the web app's way to change the library (roots, rescan, favorites, tags, notes):
        host only, so LAN clients stay read-only (ADR 0023)."""
        _require_local(request)
        cmd = COMMANDS.get(name)
        if cmd is None or not cmd.server:
            err = CommandError("usage", f"The server does not run '{name}'")
            return JSONResponse(status_code=404, content=err.to_dict())
        try:
            library_only = request.headers.get(LIBRARY_ONLY_HEADER) == "1"
            result = run_command(name, _ctx(library_only), params)
        except CommandError as exc:
            return JSONResponse(status_code=HTTP_STATUS[exc.code], content=exc.to_dict())
        return JSONResponse(content=result.model_dump(mode="json"))

    @app.get("/api/library")
    def api_get_library(request: Request) -> dict[str, Any]:
        roots = library_roots(_ctx(), index_mgr.root_probe, ROOT_CHECK_WAIT_S)
        return {
            "roots": [r.path for r in roots],
            "missing_roots": [r.path for r in roots if not r.available],
            "stats": st.get_library_stats(),
            "indexing": index_mgr.get_status(),
            "is_local": _is_local_client(request),
        }

    @app.post("/api/library/pick-folder")
    def api_pick_folder(request: Request) -> dict[str, Any]:
        _require_local(request)
        picked = _pick_folder_native()
        return {"path": picked}

    def _search(raw: dict[str, Any]) -> dict[str, Any]:
        """One page of the shared search (the `search` command's paging, sort and filters), in
        the full hit shape the web app reads."""
        try:
            p = parse_model(LibrarySearchParams, raw)
            hits, total = search_page(_ctx(), p.query, p)
        except CommandError as exc:
            raise _http_error(exc) from exc
        return {
            "query": p.query,
            "mode": p.mode,
            "sort": p.sort,
            "offset": p.offset,
            "count": len(hits),
            "total": total,
            "results": [h.to_dict() for h in hits],
        }

    @app.get("/api/search")
    def api_search_get(
        q: str = Query(""),
        query: str | None = Query(None),
        k: int | None = Query(None),
        offset: int = Query(0),
        mode: str = Query("hybrid"),
        sort: str = Query("relevance"),
        min_dur: float | None = Query(None),
        max_dur: float | None = Query(None),
        min_lufs: float | None = Query(None),
        max_lufs: float | None = Query(None),
        sample_rate: int | None = Query(None),
        channels: int | None = Query(None),
        format: str | None = Query(None),
        root: str | None = Query(None),
        folder: list[str] | None = Query(None),
        favorites: bool = Query(False),
        user_tag: str | None = Query(None),
        min_loop: float | None = Query(None),
    ) -> dict[str, Any]:
        """The search for a link or a quick `curl`: short query names, then the POST route."""
        return _search(
            {
                "query": query if query is not None else q,
                "k": k,
                "offset": offset,
                "mode": mode,
                "sort": sort,
                "min_duration": min_dur,
                "max_duration": max_dur,
                "min_lufs": min_lufs,
                "max_lufs": max_lufs,
                "sample_rate": sample_rate,
                "channels": channels,
                "format": format,
                "root": root,
                "folders": folder,
                "favorites_only": favorites,
                "user_tag": user_tag,
                "min_loop_score": min_loop,
            }
        )

    @app.post("/api/search")
    def api_search_post(body: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
        """Search the library: the parameters of `LibrarySearchParams`. Open to LAN clients
        (read-only), unlike /api/commands."""
        return _search(body)

    @app.get("/api/similar/{file_id}")
    def api_similar(
        file_id: str,
        k: int = Query(30, ge=1, le=500),
    ) -> dict[str, Any]:
        try:
            hits = similar_hits(_ctx(), file_id, k, library_only=True)
        except CommandError as exc:
            raise _http_error(exc) from exc
        return {
            "source_file_id": file_id,
            "count": len(hits),
            "results": [h.to_dict() for h in hits],
        }

    @app.post("/api/similar/upload")
    async def api_similar_upload(
        file: UploadFile = File(...),
        k: int = Query(30, ge=1, le=500),
    ) -> dict[str, Any]:
        suffix = Path(file.filename or "upload.wav").suffix.lower()
        if not suffix.isascii() or not suffix[1:].isalnum() or len(suffix) > 6:
            suffix = ".wav"
        too_large = False
        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
                tmp_path = Path(tmp.name)
                written = 0
                while True:
                    chunk = await file.read(1024 * 1024)
                    if not chunk:
                        break
                    written += len(chunk)
                    if written > _MAX_UPLOAD_BYTES:
                        too_large = True
                        break
                    await run_in_threadpool(tmp.write, chunk)
            if too_large:
                raise HTTPException(status_code=413, detail="Upload too large")
            hits = await run_in_threadpool(engine.find_similar_from_audio_file, tmp_path, k=k)
        except (HTTPException, ModelMismatchError):
            raise
        except Exception as exc:
            # Only the short reason reaches the client: the full error names temp paths.
            logger.warning("Find similar on an upload failed: %s", exc)
            reason = exc.reason if isinstance(exc, DecodeError) else "The audio could not be read"
            raise HTTPException(status_code=400, detail=reason) from exc
        finally:
            if tmp_path is not None:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass
        return {
            "source_filename": file.filename,
            "count": len(hits),
            "results": [h.to_dict() for h in hits],
        }

    @app.get("/api/files/{file_id}")
    def api_get_file(file_id: str) -> dict[str, Any]:
        try:
            result = run_command("detail", _ctx(), {"sound": file_id})
        except CommandError as exc:
            raise _http_error(exc) from exc
        return result.model_dump(mode="json")

    @app.get("/api/files/{file_id}/stored-as")
    def api_file_stored_as(file_id: str) -> dict[str, Any]:
        """What the file is stored as, for the Download dialog's "Source" choices (the same
        values the Studio gets when it loads the file)."""
        f_row = st.get_file_by_id_or_path(file_id)
        if f_row is None:
            raise HTTPException(status_code=404, detail=f"File not found: {file_id}")
        path = str(f_row["path"])
        if indexed_os_path(f_row) is None:
            raise HTTPException(status_code=404, detail="The sound's file is missing")
        try:
            probe = probe_audio(path, cfg.paths.ffprobe)
        except Exception as exc:
            logger.warning("Probing %s failed: %s", path, exc)
            reason = exc.reason if isinstance(exc, DecodeError) else "The audio could not be read"
            raise HTTPException(status_code=500, detail=reason) from exc
        return stored_as(
            Path(path).name, probe.sample_rate, probe.bit_depth, probe.float_samples, True
        )

    @app.get("/api/audio/{file_id}")
    @app.head("/api/audio/{file_id}", include_in_schema=False)
    def api_stream_audio(file_id: str, request: Request) -> Response:
        return _stream_audio(file_id, request)

    @app.get("/api/audio/{file_id}/{fname}")
    @app.head("/api/audio/{file_id}/{fname}", include_in_schema=False)
    def api_stream_audio_named(file_id: str, fname: str, request: Request) -> Response:
        return _stream_audio(file_id, request)

    def _stream_audio(file_id: str, request: Request) -> Response:
        f_row = st.get_file_by_id_or_path(file_id)
        if f_row is None:
            raise HTTPException(status_code=404, detail=f"File not found: {file_id}")

        if indexed_os_path(f_row) is None:
            raise HTTPException(status_code=404, detail="The sound's file is missing")

        if _needs_transcode(f_row):
            if request.method == "HEAD":
                # Avoid running ffmpeg just for headers; report the
                # transcode cache entry's size when it already exists.
                fid = str(f_row["file_id"])
                mtime_ns = int(f_row.get("mtime_ns") or 0)
                cached = cfg.transcode_dir / f"{fid}_{mtime_ns}.wav"
                headers = {
                    "Content-Type": "audio/wav",
                    "Accept-Ranges": "bytes",
                }
                if cached.is_file():
                    headers["Content-Length"] = str(cached.stat().st_size)
                return Response(status_code=200, headers=headers)
            target_path = _ensure_transcoded_wav(
                f_row,
                transcode_dir=cfg.transcode_dir,
                ffmpeg_bin=cfg.paths.ffmpeg,
            )
            return _serve_file_with_range(request, target_path, media_type="audio/wav")

        raw_path = str(f_row["path"])
        mime, _ = mimetypes.guess_type(raw_path)
        ext = Path(raw_path).suffix.lower()
        if ext == ".wav":
            mime = "audio/wav"
        elif ext == ".flac":
            mime = "audio/flac"
        elif ext == ".ogg" or ext == ".opus":
            mime = "audio/ogg"
        elif ext == ".mp3":
            mime = "audio/mpeg"
        elif ext == ".m4a" or ext == ".aac":
            mime = "audio/mp4"
        return _serve_file_with_range(
            request, raw_path, media_type=mime or "application/octet-stream"
        )

    @app.get("/api/peaks/{file_id}")
    def api_get_peaks(
        request: Request, file_id: str, bins: int = Query(DEFAULT_PEAK_BINS, ge=32, le=2000)
    ) -> Response:
        f_row = st.get_file_by_id_or_path(file_id)
        if f_row is None:
            raise HTTPException(status_code=404, detail=f"File not found: {file_id}")
        if indexed_os_path(f_row) is None:
            raise HTTPException(status_code=404, detail="The sound's file is missing")
        fid = str(f_row["file_id"])
        # Only the size the UI asks for is kept: any client may ask for any size, and caching
        # each one would let it fill the host's disk.
        cached = bins == DEFAULT_PEAK_BINS
        peaks_dir = cfg.peaks_dir
        peaks_dir.mkdir(parents=True, exist_ok=True)
        cache_file = peaks_dir / f"{fid}.json"

        if cached and cache_file.is_file():
            try:
                payload = json.loads(cache_file.read_text(encoding="utf-8"))
                cached_mtime = payload.get("mtime_ns")
                if cached_mtime is None or int(cached_mtime) == int(f_row.get("mtime_ns") or 0):
                    return _peaks_response(request, payload, f_row, bins)
            except Exception:
                pass

        try:
            samples = decode_audio_pcm(
                str(f_row["path"]),
                ffmpeg_bin=cfg.paths.ffmpeg,
                target_sr=48000,
            )
            peaks = compute_waveform_peaks(samples, num_bins=bins)
        except Exception:
            return JSONResponse(
                content={
                    "file_id": fid,
                    "mtime_ns": int(f_row.get("mtime_ns") or 0),
                    "duration_s": round(float(f_row.get("duration_s") or 0.0), 4),
                    "peaks": [0.0] * bins,
                },
                headers={"Cache-Control": "no-store"},
            )

        payload = {
            "file_id": fid,
            "mtime_ns": int(f_row.get("mtime_ns") or 0),
            "duration_s": round(float(f_row.get("duration_s") or 0.0), 4),
            "peaks": peaks,
        }
        if not cached:
            return _peaks_response(request, payload, f_row, bins)
        cache_tmp = cache_file.with_suffix(f".{os.getpid()}.{threading.get_ident()}.json.tmp")
        try:
            cache_tmp.write_text(json.dumps(payload), encoding="utf-8")
            cache_tmp.replace(cache_file)
        except OSError:
            pass
        finally:
            cache_tmp.unlink(missing_ok=True)
        return _peaks_response(request, payload, f_row, bins)

    @app.post("/api/files/{file_id}/reveal")
    def api_reveal_file(file_id: str, request: Request) -> dict[str, Any]:
        _require_local(request)
        f_row = st.get_file_by_id_or_path(file_id)
        if f_row is None:
            raise HTTPException(status_code=404, detail=f"File not found: {file_id}")
        raw_path = str(f_row["path"])
        win_path = os.path.normpath(raw_path.replace("/", "\\"))
        if not os.path.exists(to_os_path(win_path)):
            raise HTTPException(status_code=404, detail="The sound's file is missing")
        if sys.platform != "win32":
            raise HTTPException(
                status_code=501, detail="Show in Explorer is only supported on Windows"
            )
        subprocess.Popen(["explorer.exe", "/select,", win_path])
        return {"revealed": True, "path": raw_path}

    @app.get("/api/output-formats")
    def api_output_formats() -> dict[str, Any]:
        """What the Save / Download dialog offers; open to LAN clients, which download too."""
        return run_command("output_formats", _ctx(), {}).model_dump(mode="json")

    @app.post("/api/transcode")
    async def api_transcode(
        file: UploadFile | None = File(None),
        format: str = Query("wav"),
        bit_depth: int | None = Query(None),
        bitrate: int | None = Query(None),
        sample_rate: int | None = Query(None),
        source_file_id: str | None = Query(None),
        source_start_s: float | None = Query(None, ge=0, allow_inf_nan=False),
        loop: bool = Query(False),
        markers: str | None = Form(None),
    ) -> Response:
        """Encode audio for Download; nothing is kept on disk. The audio is the uploaded
        (Studio) WAV, or with no upload the library file `source_file_id` itself. With a
        library source, its metadata is carried over (ADR 0027)."""
        try:
            spec = parse_spec(format, bit_depth, bitrate, sample_rate)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        src_row = st.get_file_by_id_or_path(source_file_id) if source_file_id else None
        src_os_path = indexed_os_path(src_row) if src_row is not None else None
        if src_row is not None and src_os_path is None:
            raise HTTPException(status_code=404, detail="The sound's file is missing")
        if file is None and (src_row is None or loop or markers):
            raise HTTPException(
                status_code=400, detail="Give the audio to encode, or a library file to encode"
            )
        link = _source_link(src_row, source_start_s, loop)
        marks = _parse_markers(markers, spec)
        # The result streams from disk; its temp folder goes once the response is sent.
        tmp = tempfile.mkdtemp(prefix="sfx-transcode-")
        try:
            dst = os.path.join(tmp, f"out{spec.extension}")
            if file is not None:
                src = os.path.join(tmp, "in.wav")
                await _receive_wav(file, src, _MAX_UPLOAD_BYTES)
            else:
                assert src_os_path is not None
                src = src_os_path
            try:
                await run_in_threadpool(
                    transcode_file,
                    src,
                    dst,
                    spec,
                    cfg.paths.ffmpeg,
                    dither=cfg.output.dither,
                    source=link,
                    markers=marks,
                )
            except TranscodeError as exc:
                logger.warning("Encoding a download failed: %s", exc)
                raise HTTPException(status_code=500, detail=exc.reason) from exc
        except BaseException:
            shutil.rmtree(tmp, ignore_errors=True)
            raise
        return FileResponse(
            dst,
            media_type=spec.media_type,
            background=BackgroundTask(shutil.rmtree, tmp, ignore_errors=True),
        )

    def _library_folder(folder: str) -> tuple[Path, str]:
        """A folder inside a configured library root, and that root; 400 otherwise."""
        target = normalize_path(folder)
        target_key = target.lower()
        roots = [normalize_path(r) for r in cfg.library.roots if str(r).strip()]
        for root in sorted(roots, key=len, reverse=True):
            root_key = root.lower()
            if target_key == root_key or target_key.startswith(root_key.rstrip("/") + "/"):
                if not os.path.isdir(to_os_path(target)):
                    raise HTTPException(status_code=404, detail=f"Folder not found: {target}")
                return Path(target), root
        raise HTTPException(status_code=400, detail="Folder is not inside a library folder")

    def _parse_markers(raw: str | None, spec: EncodeSpec) -> list[Marker] | None:
        """The `markers` form field: a JSON list of {"at": frame, "label": text}; 400 if
        malformed or the format cannot hold markers."""
        if not raw:
            return None
        try:
            items = json.loads(raw)
            marks = [Marker(at=int(m["at"]), label=str(m["label"])[:255]) for m in items]
        except (ValueError, TypeError, KeyError) as exc:
            raise HTTPException(status_code=400, detail="Invalid markers") from exc
        if any(m.at < 0 for m in marks) or len(marks) > 10_000:
            raise HTTPException(status_code=400, detail="Invalid markers")
        if marks and spec.format != "wav":
            raise HTTPException(status_code=400, detail="Markers can only be written into WAV")
        return marks or None

    def _source_link(
        row: dict[str, Any] | None, start_s: float | None, loop: bool
    ) -> SourceLink | None:
        """The source an export comes from, for carrying its metadata; without a library
        source, only a loop has anything to write."""
        if start_s is not None and not math.isfinite(start_s):
            raise HTTPException(status_code=400, detail="Invalid source_start_s")
        if row is None:
            return SourceLink(path=None, start_s=None, loop=True) if loop else None
        return SourceLink(path=str(row["path"]), start_s=start_s, loop=loop)

    async def _store_in_library(
        file: UploadFile,
        *,
        target: Path,
        root: str,
        spec: EncodeSpec,
        overwrite: bool,
        source_fid: str | None,
        copy_user_data: bool,
        add_loop_tag: bool,
        source: SourceLink | None,
        markers: list[Marker] | None = None,
    ) -> dict[str, Any]:
        """Encode the uploaded WAV to `target`, index it and return its search hit."""
        target_norm = normalize_path(target)
        target_fid = compute_file_id(target_norm)
        target_existed = False
        carry_user_data = False
        os_target = to_os_path(target_norm)
        tmp_tag = f"{os.getpid()}_{threading.get_ident()}"
        os_tmp = f"{os_target}.{tmp_tag}.tmp"
        os_tmp_out = f"{os_target}.{tmp_tag}.out.tmp"
        try:
            await _receive_wav(file, os_tmp, _MAX_UPLOAD_BYTES)
            # A trimmed or looped export is a different sound: it keeps no user data (ADR 0032).
            carry_user_data = copy_user_data and keeps_full_length(source, os_tmp)
            await run_in_threadpool(
                transcode_file,
                os_tmp,
                os_tmp_out,
                spec,
                cfg.paths.ffmpeg,
                dither=cfg.output.dither,
                source=source,
                markers=markers,
            )
            target_existed = os.path.exists(os_target)
            os.replace(os_tmp_out, os_target)
        except HTTPException:
            raise
        except TranscodeError as exc:
            logger.warning("Encoding a save failed: %s", exc)
            raise HTTPException(status_code=500, detail=exc.reason) from exc
        except Exception as exc:
            raise HTTPException(
                status_code=500, detail=f"The file could not be written: {exc}"
            ) from exc
        finally:
            for leftover in (os_tmp, os_tmp_out):
                try:
                    if os.path.exists(leftover):
                        os.unlink(leftover)
                except OSError:
                    pass

        def index_saved() -> FileRecord:
            with engine.model.lazy(st) as model:
                return index_single_file(
                    path=target_norm, root=root, config=cfg, store=st, embedder=model
                )

        try:
            f_rec = await run_in_threadpool(index_saved)
        except Exception as exc:
            if not overwrite:
                try:
                    os.unlink(os_target)
                except OSError:
                    pass
            raise HTTPException(
                status_code=500, detail=f"Saved, but indexing failed: {exc}"
            ) from exc

        # Read now, not before the upload: a favorite or tag set while the file was received,
        # encoded and indexed must not be overwritten with the values from before.
        u_map = st.get_user_data_map([fid for fid in (source_fid, target_fid) if fid])
        existing = u_map.get(f_rec.file_id, UserDataRecord(file_id=f_rec.file_id))
        # A target that was not there before has no user data of its own: a record left under
        # its id by an earlier file is stale.
        base_u = existing if target_existed else UserDataRecord(file_id=f_rec.file_id)
        if carry_user_data and source_fid is not None:
            base_u = u_map.get(source_fid, UserDataRecord(file_id=source_fid))
            if overwrite and target_existed and target_fid != source_fid and target_fid in u_map:
                base_u = u_map[target_fid]
        next_tags = list(base_u.user_tags)
        if add_loop_tag and "loop" not in [t.lower() for t in next_tags]:
            next_tags.append("loop")
        if base_u is existing and next_tags == list(existing.user_tags):
            u_rec = existing
        else:
            u_rec = st.set_user_data(
                file_id=f_rec.file_id,
                favorite=base_u.favorite,
                user_tags=next_tags,
                note=base_u.note,
            )

        try:
            tags_dict = json.loads(f_rec.tags_json or "{}")
        except Exception:
            tags_dict = {}

        p_out = Path(f_rec.path)
        hit_dict = {
            "file_id": f_rec.file_id,
            "path": f_rec.path,
            "root": f_rec.root,
            "filename": p_out.name,
            "folder": str(p_out.parent).replace("\\", "/"),
            "format": f_rec.format,
            "duration_s": round(float(f_rec.duration_s), 3),
            "sample_rate": int(f_rec.sample_rate),
            "channels": int(f_rec.channels),
            "lufs_integrated": (
                round(float(f_rec.lufs_integrated), 2)
                if f_rec.lufs_integrated is not None
                else None
            ),
            "peak_dbfs": round(float(f_rec.peak_dbfs), 2),
            "loop_score": (
                round(float(f_rec.loop_score), 3) if f_rec.loop_score is not None else None
            ),
            "tags": tags_dict,
            "search_text": f_rec.search_text,
            "best_offset_s": 0.0,
            "best_end_s": round(float(f_rec.duration_s), 3),
            "best_chunk_idx": 0,
            "clap_score": None,
            "bm25_score": None,
            "rrf_score": 1.0,
            "has_match": False,
            "match_level": None,
            "close_match": None,
            "favorite": u_rec.favorite,
            "user_tags": u_rec.user_tags,
            "note": u_rec.note,
        }
        return {"saved": True, "hit": hit_dict}

    @app.post("/api/library/save")
    async def api_save_to_library(
        request: Request,
        file: UploadFile = File(...),
        folder: str = Query(...),
        name: str = Query(...),
        overwrite: bool = Query(False),
        source_file_id: str | None = Query(None),
        loop: bool = Query(False),
        format: str = Query("wav"),
        bit_depth: int | None = Query(None),
        bitrate: int | None = Query(None),
        sample_rate: int | None = Query(None),
        source_start_s: float | None = Query(None, ge=0, allow_inf_nan=False),
        markers: str | None = Form(None),
    ) -> dict[str, Any]:
        """Save Studio output into a library folder; the source need not be in the library."""
        _require_local(request)
        try:
            spec = parse_spec(format, bit_depth, bitrate, sample_rate)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        marks = _parse_markers(markers, spec)
        parent_dir, root = _library_folder(folder)
        custom_name = strip_known_extension(name)
        if not custom_name:
            raise HTTPException(status_code=400, detail="Invalid filename")
        target = _free_target(parent_dir, _safe_stem(custom_name), spec.extension, overwrite)
        source_fid: str | None = None
        f_row = st.get_file_by_id_or_path(source_file_id) if source_file_id else None
        if f_row is not None:
            source_fid = str(f_row["file_id"])
        return await _store_in_library(
            file,
            target=target,
            root=root,
            spec=spec,
            overwrite=overwrite,
            source_fid=source_fid,
            copy_user_data=source_fid is not None,
            add_loop_tag=loop,
            source=_source_link(f_row, source_start_s, loop),
            markers=marks,
        )

    @app.get("/api/filters")
    def api_filters() -> dict[str, Any]:
        return st.get_available_filters()

    @app.get("/api/folders")
    def api_folders() -> dict[str, Any]:
        return {"folders": st.get_folder_index()}

    web_dist_env = os.environ.get("FEATHERFOLEY_WEB_DIST")
    web_dist = (
        Path(web_dist_env).resolve()
        if web_dist_env
        else Path(__file__).resolve().parent.parent / "web" / "dist"
    ).resolve()
    if web_dist.is_dir():
        assets_dir = web_dist / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        # The URL never becomes a filesystem path: joining or resolving it first would let
        # `///host/share/x` (an absolute path) reach Windows as a UNC path, which connects to
        # that host with the user's credentials. Only the build's own files are served.
        built_files = _list_built_files(web_dist)

        @app.get("/{full_path:path}", include_in_schema=False)
        def serve_spa(full_path: str) -> Response:
            if full_path.split("/", 1)[0] == "api":
                raise HTTPException(status_code=404, detail="Not found")
            built = built_files.get(full_path)
            if built is not None:
                return FileResponse(str(built))
            index_html = web_dist / "index.html"
            if index_html.is_file():
                return FileResponse(
                    str(index_html),
                    headers={
                        "Cache-Control": "no-cache, no-store, must-revalidate",
                        "Pragma": "no-cache",
                        "Expires": "0",
                    },
                )
            raise HTTPException(status_code=404, detail="Not found")

    return app
