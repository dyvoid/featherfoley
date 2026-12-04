"""HTTP routes for Studio effect renders, under /api/fx (ADR 0011).

- POST /api/fx/sources/library  {file_id}           register a library file (decoded here)
- POST /api/fx/sources/file?name=                     register an audio file sent as the body
                                                     (any format ffmpeg reads; decoded here)
- POST /api/fx/sources/upload?channels=&sample_rate= register uploaded planar float32 audio
- DELETE /api/fx/sources/{id}                        drop a source when its session ends
- POST /api/fx/sources/{id}/silence                  the [start, end) frames that drop the silence
                                                     at both ends (Trim silence)
- POST /api/fx/render?format=f32|i16  {source_id, chain}  render; planar audio in the body
- GET /api/fx/modules                                the module registry with param schemas

Render bodies are planar little-endian: every frame of channel 0, then channel 1, and so on.
`f32` is float32. `i16` is int16 scaled to the render's peak (X-Fx-Scale): the value is
sample * scale / 32767, so levels above full scale survive at half the bytes of float32.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Literal

import numpy as np
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from ..config import Config
from ..decode import DecodeError, ProbeInfo, decode_audio_planar_probed
from ..scan import to_os_path
from ..store import SfxStore
from ..transcode import source_outputs
from . import ffmpeg_filter
from .chain import ChainSpec, RenderError, Superseded, render
from .dsp import Audio, peak_of
from .modules import describe_registry
from .region import detect_silence
from .store import FxStore, Source

MAX_CHANNELS = 32
MIN_SAMPLE_RATE = 1000
MAX_SAMPLE_RATE = 768000

#: Response headers the client reads; CORS must expose them.
FX_HEADERS = [
    "X-Fx-Channels",
    "X-Fx-Frames",
    "X-Fx-Sample-Rate",
    "X-Fx-Format",
    "X-Fx-Scale",
    "X-Fx-Render-Ms",
    "X-Fx-Rendered-Modules",
    "X-Fx-Info",
]


class LibrarySourceBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    file_id: str = Field(min_length=1)


class RenderBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_id: str = Field(min_length=1)
    chain: ChainSpec


def _source_json(src: Source, probe: ProbeInfo | None = None, name: str = "") -> dict[str, Any]:
    """The registered source; `probe` (a decoded file) adds what it was stored as, and what
    an export's "Source" bit depth and sample rate turn into per format."""
    bit_depth = probe.bit_depth if probe else None
    float_samples = bool(probe and probe.float_samples)
    kind = Path(name).suffix.lstrip(".").upper()
    return {
        "source_id": src.id,
        "channels": int(src.audio.shape[0]),
        "frames": int(src.audio.shape[1]),
        "sample_rate": src.sample_rate,
        "stored_as": {
            # What the file was: its extension ("WAV", "MP3"); empty when unknown.
            "kind": kind if probe and kind.isascii() and kind.isalnum() and len(kind) <= 5 else "",
            "sample_rate": src.sample_rate,
            "bit_depth": bit_depth,
            "float": float_samples,
            "outputs": source_outputs(src.sample_rate, bit_depth, float_samples),
        },
    }


def encode_audio(audio: Audio, fmt: Literal["f32", "i16"]) -> tuple[bytes, float]:
    """Planar body bytes and the i16 scale (1.0 for f32)."""
    if fmt == "f32":
        return np.ascontiguousarray(audio, dtype="<f4").tobytes(), 1.0
    peak = peak_of(audio)
    s = peak if peak > 0 else 1.0
    ints = np.rint(audio.astype(np.float64) * (32767.0 / s)).astype("<i2")
    return ints.tobytes(), s


def build_fx_router(cfg: Config, library: SfxStore, fx_store: FxStore) -> APIRouter:
    router = APIRouter(prefix="/api/fx")
    ffmpeg_filter.configure(cfg.paths.ffmpeg)

    @router.get("/modules")
    def fx_modules() -> dict[str, Any]:
        return describe_registry()

    @router.post("/sources/library")
    async def fx_source_library(body: LibrarySourceBody) -> dict[str, Any]:
        row = library.get_file_by_id_or_path(body.file_id)
        if row is None:
            raise HTTPException(status_code=404, detail=f"File not found: {body.file_id}")
        path = str(row["path"])
        if str(row.get("status") or "ok") != "ok" or not os.path.isfile(to_os_path(path)):
            raise HTTPException(status_code=404, detail="Audio file missing on disk")
        try:
            audio, probe = await run_in_threadpool(
                decode_audio_planar_probed, path, cfg.paths.ffmpeg, cfg.paths.ffprobe
            )
        except DecodeError as exc:
            raise HTTPException(status_code=422, detail=f"Could not decode: {exc}") from exc
        return _source_json(fx_store.add_source(audio, probe.sample_rate), probe, path)

    async def _read_body(request: Request) -> bytes:
        """The request body, refused once it outgrows the Studio cache."""
        chunks: list[bytes] = []
        size = 0
        async for chunk in request.stream():
            size += len(chunk)
            if size > fx_store.budget_bytes:
                raise HTTPException(status_code=413, detail="Audio larger than the Studio cache")
            chunks.append(chunk)
        return b"".join(chunks)

    @router.post("/sources/file")
    async def fx_source_file(
        request: Request, name: str = Query("audio", max_length=255)
    ) -> dict[str, Any]:
        data = await _read_body(request)
        if not data:
            raise HTTPException(status_code=400, detail="Empty file")
        # The extension helps ffmpeg pick a demuxer; the name is not used as a path.
        suffix = Path(name).suffix.lower()
        if not suffix.isascii() or not suffix[1:].isalnum() or len(suffix) > 6:
            suffix = ""
        fd, tmp = tempfile.mkstemp(prefix="sfx-fx-", suffix=suffix)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            del data
            try:
                audio, probe = await run_in_threadpool(
                    decode_audio_planar_probed, tmp, cfg.paths.ffmpeg, cfg.paths.ffprobe
                )
            except DecodeError as exc:
                raise HTTPException(status_code=422, detail=f"Could not decode: {exc}") from exc
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass
        return _source_json(fx_store.add_source(audio, probe.sample_rate), probe, name)

    @router.post("/sources/upload")
    async def fx_source_upload(
        request: Request,
        channels: int = Query(..., ge=1, le=MAX_CHANNELS),
        sample_rate: int = Query(..., ge=MIN_SAMPLE_RATE, le=MAX_SAMPLE_RATE),
    ) -> dict[str, Any]:
        data = await _read_body(request)
        size = len(data)
        frame_bytes = 4 * channels
        if size == 0 or size % frame_bytes != 0:
            raise HTTPException(
                status_code=400,
                detail=f"Body must be planar float32: a multiple of {frame_bytes} bytes",
            )
        samples = np.frombuffer(data, dtype="<f4").astype(np.float32)
        del data
        if not np.all(np.isfinite(samples)):
            raise HTTPException(status_code=400, detail="Audio contains NaN or infinity")
        audio = samples.reshape(channels, -1)
        return _source_json(fx_store.add_source(audio, sample_rate))

    @router.delete("/sources/{source_id}")
    def fx_source_delete(source_id: str) -> dict[str, bool]:
        return {"removed": fx_store.remove_source(source_id)}

    @router.post("/sources/{source_id}/silence")
    def fx_source_silence(source_id: str) -> dict[str, int]:
        src = fx_store.get_source(source_id)
        if src is None:
            raise HTTPException(status_code=404, detail="source not found")
        start, end = detect_silence(src.audio, src.sample_rate)
        return {"start_frame": start, "end_frame": end, "frames": int(src.audio.shape[1])}

    @router.post("/render")
    def fx_render(body: RenderBody, format: Literal["f32", "i16"] = "f32") -> Response:
        src = fx_store.get_source(body.source_id)
        if src is None:
            # The client registers the source again (it was evicted or never existed).
            raise HTTPException(status_code=404, detail="source not found")
        generation = fx_store.next_generation(src.id)
        try:
            result = render(fx_store, src, body.chain, generation)
        except Superseded:
            raise HTTPException(status_code=409, detail="superseded") from None
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except RenderError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        payload, s = encode_audio(result.audio, format)
        headers = {
            "X-Fx-Channels": str(result.audio.shape[0]),
            "X-Fx-Frames": str(result.audio.shape[1]),
            "X-Fx-Sample-Rate": str(result.sample_rate),
            "X-Fx-Format": format,
            "X-Fx-Scale": repr(s),
            "X-Fx-Render-Ms": f"{result.render_ms:.1f}",
            "X-Fx-Rendered-Modules": str(result.rendered_modules),
            "X-Fx-Info": json.dumps(result.info, separators=(",", ":")),
            "Cache-Control": "no-store",
        }
        return Response(content=payload, media_type="application/octet-stream", headers=headers)

    return router
