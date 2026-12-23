"""HTTP routes for Studio effect renders, under /api/fx (ADR 0011).

- POST /api/fx/sources/library  {file_id}           register a library file (decoded here)
- POST /api/fx/sources/file?name=                     register an audio file sent as the body
                                                     (any format ffmpeg reads; decoded here)
- POST /api/fx/sources/upload?channels=&sample_rate= register uploaded planar float32 audio
- DELETE /api/fx/sources/{id}                        drop a source when its session ends
- POST /api/fx/sources/{id}/silence                  the [start, end) frames that drop the silence
                                                     at both ends (Trim silence)
- POST /api/fx/render?format=f32|i16  {source_id, chain}  render; planar audio in the body,
                                                     the modules' reports in X-Fx-Info and the
                                                     output's (a mono mix's loss) in X-Fx-Output
- POST /api/fx/loop-candidates  {source_id, chain, mode, ...}  loop suggestions for a chain's
                                                     output (ADR 0030)
- POST /api/fx/loop?format=f32|i16 {source_id, chain, start, end, snap, align, spec, audio}
                                                     the Loop page's loop of the chain's output:
                                                     layout, seam view and metrics, the baked
                                                     crossfade, and with `audio` the baked loop
- POST /api/fx/variations?format=f32|i16 {source_id, chain, spec, seed, indices, base_name}
                                                     round-robin takes of the chain's output
- POST /api/fx/split/output {as /split, one_file}   the audio Download and Save write, fades in
- POST /api/fx/split {source_id, chain, spec, joined_at, moved_at, manual_cuts, left_out_at, names,
                      base_name}
                                                     the Split page's pieces and cuts for the
                                                     chain's output (ADR 0009, ADR 0029)
- POST /api/fx/trace {source_id, chain}               the gain-reduction trace of the dynamics
                                                     module `chain.stop_after` names
- GET /api/fx/modules                                the module registry with param schemas,
                                                     the Variations defaults and static tables

Render bodies are planar little-endian: every frame of channel 0, then channel 1, and so on.
`f32` is float32. `i16` is int16 scaled to the render's peak (X-Fx-Scale): the value is
sample * scale / 32767, so levels above full scale survive at half the bytes of float32.

A variations body is a little-endian uint32 byte length, that many bytes of UTF-8 JSON (the
batch seed and each take's frames, scale and description), then each take's planar audio in
the order the JSON lists them.

A loop body is laid out like a variations body: a uint32 byte length and that many bytes of JSON
(the layout, the seam metrics and what follows), then float32 parts in this order: the seam view
(channel 0's last `seam.frames` frames of the loop, then its first), the crossfade overview's
mins then maxs (planar, `overview.blocks` per channel; a block of 1 frame is the audio itself),
and, when asked for, the baked loop as a render body in the requested format.

A trace body is float32 little-endian: every hop's input level (dB), then every hop's gain
(dB, <= 0), then, for a module that works in bands (X-Fx-Trace-Bands of them), each band's gain
per hop (dB, either way); the X-Fx-Trace-* headers give the hop, the count and the most reduction.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import tempfile
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any, Literal

import numpy as np
from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from ..config import Config
from ..decode import (
    MAX_CHANNELS,
    MAX_SAMPLE_RATE,
    MIN_SAMPLE_RATE,
    DecodeError,
    ProbeInfo,
    decode_audio_planar_probed,
    decode_cap,
)
from ..loop_search import find_loop_candidates
from ..scan import indexed_os_path
from ..store import SfxStore
from ..transcode import stored_as
from . import ffmpeg_filter
from .chain import ChainSpec, RenderError, Superseded, module_trace, render
from .dsp import Audio, encode_audio, js_round
from .loop import layout_for, loop_answer
from .loop_spec import LoopSpec
from .modules import describe_registry
from .region import detect_silence
from .split import (
    LevelEnvelope,
    ManualCut,
    PieceName,
    level_envelope,
    outputs_audio,
    plan_json,
)
from .split_spec import SplitSpec
from .store import FxStore, Source
from .variation_spec import MAX_TAKES, VariationSpec
from .variations import generate as generate_variations
from .variations import new_seed, take_name

log = logging.getLogger(__name__)

#: Split inputs kept (one per source and chain): the level envelope, and the audio it was
#: measured on for snapping cuts by hand (usually the render cache's own array, not a copy).
SPLIT_ENVELOPES = 2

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
    "X-Fx-Output",
    "X-Fx-Trace-Hop",
    "X-Fx-Trace-Count",
    "X-Fx-Trace-Min-Db",
    "X-Fx-Trace-Min-At",
    "X-Fx-Trace-Bands",
]


class LibrarySourceBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    file_id: str = Field(min_length=1)


class RenderBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_id: str = Field(min_length=1)
    chain: ChainSpec


class VariationsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_id: str = Field(min_length=1)
    chain: ChainSpec
    spec: VariationSpec = VariationSpec()
    #: The batch seed; a new one when omitted. The response gives the one used.
    seed: int | None = Field(default=None, ge=0, le=0xFFFFFFFF)
    #: Only these takes of the batch (a re-roll); all of them when omitted.
    indices: list[int] | None = Field(default=None, max_length=MAX_TAKES)
    base_name: str = Field(default="take", max_length=255)


class SplitCutBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: int
    at: int = Field(ge=0)
    #: Joined: it splits nothing, but stays as the edge between two rows of a piece.
    joined: bool = False


class SplitNameBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    #: A frame inside the piece the name belongs to.
    at: int = Field(ge=0)
    name: str = Field(max_length=255)


class SplitBody(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    source_id: str = Field(min_length=1)
    #: The chain whose output is split: the audio the Studio shows.
    chain: ChainSpec
    spec: SplitSpec = SplitSpec()
    #: Frames inside pauses whose cut is joined by hand.
    joined_at: list[int] = Field(default_factory=list, max_length=100_000)
    #: Frames inside pauses whose cut was dragged away: a cut by hand took over from it.
    moved_at: list[int] = Field(default_factory=list, max_length=100_000)
    #: Cuts placed by hand; snapped to a zero crossing here.
    manual_cuts: list[SplitCutBody] = Field(default_factory=list, max_length=100_000)
    #: Frames inside pieces that are left out of the output.
    left_out_at: list[int] = Field(default_factory=list, max_length=100_000)
    #: Names given to pieces by hand, each on the piece holding its frame.
    names: list[SplitNameBody] = Field(default_factory=list, max_length=100_000)
    #: The pieces' default names start with this.
    base_name: str = Field(default="piece", max_length=255)


class SplitOutputBody(SplitBody):
    #: One joined sound instead of the pieces.
    one_file: bool = False


class LoopBody(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    source_id: str = Field(min_length=1)
    #: The chain whose output loops: the audio the Studio shows.
    chain: ChainSpec
    #: The loop points asked for, in frames of the chain's output; clamped to it.
    start: int = Field(ge=0)
    end: int = Field(ge=0)
    #: Move both points onto the nearest rising zero crossing first.
    snap: bool = False
    #: Then move the point that brings the crossfade's two sides into phase, if one does.
    align: bool = False
    spec: LoopSpec = LoopSpec()
    #: Send the baked loop too (the Studio asks once the points settle).
    audio: bool = False


class LoopSearchBody(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    source_id: str = Field(min_length=1)
    #: The chain whose output is searched: the audio the Studio shows and loops.
    chain: ChainSpec
    #: pairs: start and end both free; fixed_end: keep loop_end, find starts for it.
    mode: Literal["pairs", "fixed_end"] = "pairs"
    #: The fixed end, in frames of the chain's output (fixed_end only; default its end).
    loop_end: int | None = Field(default=None, ge=1)
    min_length_s: float = Field(default=1.5, gt=0, le=3600.0)
    #: Audio compared on each side of a join, in milliseconds.
    window_ms: float = Field(default=400.0, ge=20, le=4000)
    count: int = Field(default=8, ge=1, le=32)


def _source_json(src: Source, probe: ProbeInfo | None = None, name: str = "") -> dict[str, Any]:
    """The registered source; `probe` (a decoded file) adds what it was stored as, and what
    an export's "Source" bit depth and sample rate turn into per format."""
    bit_depth = probe.bit_depth if probe else None
    float_samples = bool(probe and probe.float_samples)
    return {
        "source_id": src.id,
        "channels": int(src.audio.shape[0]),
        "frames": int(src.audio.shape[1]),
        "sample_rate": src.sample_rate,
        "stored_as": stored_as(name, src.sample_rate, bit_depth, float_samples, probe is not None),
    }


def build_fx_router(cfg: Config, library: SfxStore, fx_store: FxStore) -> APIRouter:
    router = APIRouter(prefix="/api/fx")
    ffmpeg_filter.configure(cfg.paths.ffmpeg)
    # (source id, chain) -> the level envelope of the chain's output, newest last; a
    # source's entries go with it.
    envelopes: OrderedDict[tuple[str, str], tuple[LevelEnvelope, Audio]] = OrderedDict()
    envelopes_lock = threading.Lock()

    @router.get("/modules")
    def fx_modules() -> dict[str, Any]:
        return describe_registry()

    @router.post("/sources/library")
    async def fx_source_library(body: LibrarySourceBody) -> dict[str, Any]:
        row = library.get_file_by_id_or_path(body.file_id)
        if row is None:
            raise HTTPException(status_code=404, detail=f"File not found: {body.file_id}")
        path = str(row["path"])
        if indexed_os_path(row) is None:
            raise HTTPException(status_code=404, detail="The sound's file is missing")
        try:
            audio, probe = await run_in_threadpool(
                decode_audio_planar_probed, path, cfg.paths.ffmpeg, cfg.paths.ffprobe
            )
        except DecodeError as exc:
            log.warning("Decoding %s for the Studio failed: %s", path, exc)
            raise HTTPException(status_code=422, detail=exc.reason) from exc
        return _source_json(fx_store.add_source(audio, probe.sample_rate), probe, path)

    async def _read_body(request: Request) -> bytes:
        """The request body, refused once it outgrows the Studio cache."""
        chunks: list[bytes] = []
        size = 0
        async for chunk in request.stream():
            size += len(chunk)
            if size > fx_store.budget_bytes:
                raise HTTPException(status_code=413, detail="The audio is too large for the Studio")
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
        tmp: str | None = None
        try:
            with tempfile.NamedTemporaryFile(prefix="sfx-fx-", suffix=suffix, delete=False) as f:
                tmp = f.name
                f.write(data)
            del data
            try:
                # An upload may hold no more audio than the Studio's whole cache.
                audio, probe = await run_in_threadpool(
                    decode_audio_planar_probed,
                    tmp,
                    cfg.paths.ffmpeg,
                    cfg.paths.ffprobe,
                    600.0,
                    min(decode_cap(tmp), fx_store.budget_bytes),
                )
            except DecodeError as exc:
                # Only the short reason: the full error names temp paths and other files.
                log.warning("Decoding an uploaded file failed: %s", exc)
                raise HTTPException(status_code=422, detail=exc.reason) from exc
        finally:
            if tmp is not None:
                with contextlib.suppress(OSError):
                    os.remove(tmp)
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
            raise HTTPException(status_code=400, detail="The audio holds invalid samples")
        audio = samples.reshape(channels, -1)
        return _source_json(fx_store.add_source(audio, sample_rate))

    @router.delete("/sources/{source_id}")
    def fx_source_delete(source_id: str) -> dict[str, bool]:
        with envelopes_lock:
            for key in [k for k in envelopes if k[0] == source_id]:
                del envelopes[key]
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
        started = fx_store.start_render(body.source_id)
        if started is None:
            # The client registers the source again (it was evicted or never existed).
            raise HTTPException(status_code=404, detail="source not found")
        src, generation = started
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
            "X-Fx-Info": json.dumps(result.info, separators=(",", ":"), allow_nan=False),
            "X-Fx-Output": json.dumps(
                result.output_info or {}, separators=(",", ":"), allow_nan=False
            ),
            "Cache-Control": "no-store",
        }
        return Response(content=payload, media_type="application/octet-stream", headers=headers)

    @router.post("/trace")
    def fx_trace(body: RenderBody) -> Response:
        src = fx_store.get_source(body.source_id)
        if src is None:
            raise HTTPException(status_code=404, detail="source not found")
        try:
            # No generation: the Studio asks for it after the module view's renders.
            result = module_trace(fx_store, src, body.chain)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except RenderError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        t = result.trace
        series = [t.level_db, t.gain_db, *(t.bands_db if t.bands_db is not None else [])]
        payload = np.concatenate(series).astype("<f4").tobytes()
        headers = {
            "X-Fx-Trace-Hop": str(t.hop),
            "X-Fx-Trace-Count": str(len(t.gain_db)),
            "X-Fx-Trace-Bands": str(len(series) - 2),
            "X-Fx-Trace-Min-Db": repr(t.min_gain_db),
            "X-Fx-Trace-Min-At": str(t.min_at),
            "Cache-Control": "no-store",
        }
        return Response(content=payload, media_type="application/octet-stream", headers=headers)

    @router.post("/variations")
    def fx_variations(body: VariationsBody, format: Literal["f32", "i16"] = "f32") -> Response:
        src = fx_store.get_source(body.source_id)
        if src is None:
            raise HTTPException(status_code=404, detail="source not found")
        if body.chain.stop_after is not None:
            raise HTTPException(status_code=422, detail="takes are made from the whole chain")
        if body.indices and max(body.indices) >= body.spec.count or min(body.indices or [0]) < 0:
            raise HTTPException(status_code=422, detail="take indices must be within the count")
        seed = new_seed() if body.seed is None else body.seed
        try:
            # No generation: this must not stop, or be stopped by, the Studio's own renders.
            result = render(fx_store, src, body.chain)
            takes = generate_variations(
                result.audio, result.sample_rate, body.spec, seed, body.indices
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except RenderError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        parts: list[bytes] = []
        described: list[dict[str, Any]] = []
        for t in takes:
            payload, s = encode_audio(t.audio, format)
            parts.append(payload)
            described.append(
                {
                    "index": t.index,
                    "name": take_name(body.base_name, t.index),
                    "seed": t.seed,
                    "channels": int(t.audio.shape[0]),
                    "frames": int(t.audio.shape[1]),
                    "scale": s,
                    "semitones": t.semitones,
                    "length_ratio": t.length_ratio,
                    "level_db": t.level_db,
                    "tilt_db": t.tilt_db,
                    "attack_db": t.attack_db,
                    "timing_ms": t.timing_ms,
                    "pitch_curve": t.pitch_curve,
                    "volume_curve": t.volume_curve,
                }
            )
        head = json.dumps(
            {"seed": seed, "sample_rate": result.sample_rate, "format": format, "takes": described},
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
        return Response(
            content=b"".join([len(head).to_bytes(4, "little"), head, *parts]),
            media_type="application/octet-stream",
            headers={"Cache-Control": "no-store"},
        )

    def split_input(src: Source, chain: ChainSpec) -> tuple[LevelEnvelope, Audio]:
        key = (src.id, chain.model_dump_json())
        with envelopes_lock:
            hit = envelopes.get(key)
            if hit is not None:
                envelopes.move_to_end(key)
                return hit
        # Usually a cache hit: the Studio rendered this chain to show it.
        result = render(fx_store, src, chain)
        made = (level_envelope(result.audio, result.sample_rate), result.audio)
        with envelopes_lock:
            envelopes[key] = made
            while len(envelopes) > SPLIT_ENVELOPES:
                envelopes.popitem(last=False)
        return made

    @router.post("/split")
    def fx_split(body: SplitBody) -> dict[str, Any]:
        src = fx_store.get_source(body.source_id)
        if src is None:
            raise HTTPException(status_code=404, detail="source not found")
        if body.chain.stop_after is not None:
            raise HTTPException(status_code=422, detail="the split runs on the whole chain")
        try:
            env, audio = split_input(src, body.chain)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except RenderError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        return plan_json(
            env,
            audio,
            body.spec,
            body.joined_at,
            (ManualCut(c.id, c.at, c.joined) for c in body.manual_cuts),
            body.left_out_at,
            body.base_name,
            (PieceName(n.at, n.name) for n in body.names),
            body.moved_at,
        )

    @router.post("/split/output")
    def fx_split_output(body: SplitOutputBody, format: Literal["f32", "i16"] = "f32") -> Response:
        src = fx_store.get_source(body.source_id)
        if src is None:
            raise HTTPException(status_code=404, detail="source not found")
        if body.chain.stop_after is not None:
            raise HTTPException(status_code=422, detail="the split runs on the whole chain")
        try:
            env, audio = split_input(src, body.chain)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except RenderError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        try:
            outputs = outputs_audio(
                env,
                audio,
                body.spec,
                body.joined_at,
                (ManualCut(c.id, c.at, c.joined) for c in body.manual_cuts),
                body.left_out_at,
                body.base_name,
                body.one_file,
                (PieceName(n.at, n.name) for n in body.names),
                body.moved_at,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        parts: list[bytes] = []
        described: list[dict[str, Any]] = []
        for name, out in outputs:
            payload, scale = encode_audio(out, format)
            parts.append(payload)
            described.append(
                {
                    "name": name,
                    "channels": int(out.shape[0]),
                    "frames": int(out.shape[1]),
                    "scale": scale,
                }
            )
        head = json.dumps(
            {"sample_rate": env.sample_rate, "format": format, "outputs": described},
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
        return Response(
            content=b"".join([len(head).to_bytes(4, "little"), head, *parts]),
            media_type="application/octet-stream",
            headers={"Cache-Control": "no-store"},
        )

    @router.post("/loop")
    def fx_loop(body: LoopBody, format: Literal["f32", "i16"] = "f32") -> Response:
        src = fx_store.get_source(body.source_id)
        if src is None:
            raise HTTPException(status_code=404, detail="source not found")
        if body.chain.stop_after is not None:
            raise HTTPException(status_code=422, detail="the loop is made of the whole chain")
        try:
            # Usually a cache hit: the Studio rendered this chain to show it.
            result = render(fx_store, src, body.chain)
            sr = result.sample_rate
            layout = layout_for(
                result.audio, sr, body.start, body.end, body.spec, body.snap, body.align
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except RenderError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        body_bytes = loop_answer(result.audio, sr, layout, body.spec, body.audio, format)
        return Response(
            content=body_bytes,
            media_type="application/octet-stream",
            headers={"Cache-Control": "no-store"},
        )

    @router.post("/loop-candidates")
    def fx_loop_candidates(body: LoopSearchBody) -> dict[str, Any]:
        src = fx_store.get_source(body.source_id)
        if src is None:
            raise HTTPException(status_code=404, detail="source not found")
        if body.chain.stop_after is not None:
            raise HTTPException(status_code=422, detail="loop search runs on the whole chain")
        try:
            # Usually a cache hit: the Studio rendered this chain to show it.
            result = render(fx_store, src, body.chain)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except RenderError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
        sr = result.sample_rate
        found = find_loop_candidates(
            result.audio,
            sr,
            mode=body.mode,
            loop_end=body.loop_end,
            min_length=max(2, js_round(body.min_length_s * sr)),
            max_length_s=cfg.studio.loop_max_length_s,
            window_ms=body.window_ms,
            count=body.count,
        )
        return {
            "frames": int(result.audio.shape[1]),
            "sample_rate": sr,
            "candidates": [
                {"start": c.start, "end": c.end, "score": c.score, "period": c.period}
                for c in found.candidates
            ],
            "reason": found.reason,
        }

    return router
