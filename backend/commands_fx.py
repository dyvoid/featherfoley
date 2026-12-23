"""Audio commands (CLI4, ADR 0013): the effects chain of ADR 0011, run headlessly.

`fx_render` runs a chain file over one sound, `fx_apply` over many, writing encoded files
(ADR 0006 formats). Both run in the calling process: rendering needs neither the search model nor
the index, only the source audio. Writing the results into a library folder does not change the
index by itself; `index_files` indexes them, and as a library write it goes through the server
serving the library when one runs (`Command.writes`). The CLI chains the two.

The effects code (numpy, scipy, ffmpeg) is imported where a command runs, so the CLI's import
path stays light.
"""

from __future__ import annotations

import errno
import json
import logging
import os
from contextlib import suppress
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .commands import (
    MAX_SOUNDS,
    CommandContext,
    CommandError,
    Selection,
    SoundRef,
    command,
    select_sounds,
)
from .fx.loop_spec import LoopSpec
from .fx.region import SILENCE_THRESHOLD_DB
from .fx.split_spec import SplitSpec
from .fx.variation_spec import VariationSpec

if TYPE_CHECKING:
    from .analysis import Peaks
    from .fx.chain import ChainSpec
    from .transcode import EncodeSpec

log = logging.getLogger(__name__)

#: Extensions `fx_apply` picks up when it is given a folder (what the indexer reads).
AUDIO_EXTENSIONS = (
    ".wav",
    ".flac",
    ".mp3",
    ".ogg",
    ".opus",
    ".aif",
    ".aiff",
    ".m4a",
    ".wma",
    ".aac",
    ".wv",
)
#: Most files one `fx_apply` call renders, folders expanded.
MAX_APPLY_FILES = 5000


# --- fx_modules ---------------------------------------------------------------------------------


class FxModulesParams(BaseModel):
    pass


class FxModule(BaseModel):
    type: str
    version: int = Field(description="Put this in a chain file; older versions are migrated.")
    label: str
    description: str
    category: str
    changes_length: bool
    params: dict[str, Any] = Field(description="JSON Schema of the module's parameters.")
    presets: list[dict[str, Any]]


class FxModulesResult(BaseModel):
    categories: list[str]
    modules: list[FxModule]
    chain_schema: dict[str, Any] = Field(description="JSON Schema of a chain file.")


@command("fx_modules", FxModulesParams, FxModulesResult)
def fx_modules(ctx: CommandContext, p: FxModulesParams) -> FxModulesResult:
    """Every effect module: what it does, its parameters with ranges and defaults, presets."""
    from .fx.modules import describe_registry

    reg = describe_registry()
    return FxModulesResult(
        categories=list(reg["categories"]),
        modules=[FxModule.model_validate(m) for m in reg["modules"]],
        chain_schema=_chain_file_schema(),
    )


def _chain_file_schema() -> dict[str, Any]:
    from .fx.chain import ChainSpec

    schema = ChainSpec.model_json_schema()
    for key in ("region", "stop_after"):
        schema.get("properties", {}).pop(key, None)
    return schema


# --- Chains and output formats ------------------------------------------------------------------


def load_chain(chain: str | dict[str, Any], *, files: bool = True) -> ChainSpec:
    """A chain from a JSON file path or an object, validated. A chain file has no region (that
    is per sound) and no stop_after (a Studio view). `files=False` refuses a path (a caller that
    may read only the library)."""
    from .fx.chain import ChainSpec, prepare

    if isinstance(chain, str) and not files:
        raise CommandError("invalid_argument", "Give the chain as an object, not a file path.")
    if isinstance(chain, str):
        path = Path(chain)
        if not path.is_file():
            raise CommandError("not_found", f"Chain file not found: {chain}")
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            raise CommandError("invalid_argument", f"Not a JSON chain file: {exc}") from exc
    else:
        data = chain
    if not isinstance(data, dict):
        raise CommandError("invalid_argument", "A chain is a JSON object.")
    for key in ("region", "stop_after"):
        if data.get(key) is not None:
            raise CommandError("invalid_argument", f"A chain file cannot set {key}.")
    try:
        spec = ChainSpec.model_validate(data)
        prepare(spec)
    except ValueError as exc:  # pydantic's ValidationError is one
        raise CommandError("invalid_argument", f"Invalid chain: {_one_line(exc)}") from exc
    return spec


def _one_line(exc: Exception) -> str:
    return " ".join(str(exc).split())


# --- output_formats -----------------------------------------------------------------------------


class OutputFormatsParams(BaseModel):
    pass


class OutputFormat(BaseModel):
    format: str = Field(description="The value for `format`.")
    label: str
    extension: str
    lossless: bool = Field(description="Takes a bit depth; otherwise a bitrate.")
    bit_depths: list[int] = Field(description="Allowed `bit_depth` values; 32 is float.")
    bitrates_kbps: list[int] = Field(description="Allowed `bitrate_kbps` values.")
    sample_rates: list[int] = Field(description="Allowed `sample_rate` values in Hz.")


class OutputFormatsResult(BaseModel):
    formats: list[OutputFormat]
    default_bit_depth: int = Field(
        description="Bit depth when the source has none (lossy) or it is unknown."
    )
    default_bitrate_kbps: int


@command("output_formats", OutputFormatsParams, OutputFormatsResult)
def output_formats(ctx: CommandContext, p: OutputFormatsParams) -> OutputFormatsResult:
    """The output formats, bit depths, bitrates and sample rates renders can write."""
    from .transcode import (
        BIT_DEPTHS,
        BITRATES,
        DEFAULT_BIT_DEPTH,
        DEFAULT_BITRATE_KBPS,
        EXTENSIONS,
        FORMAT_SAMPLE_RATES,
        LABELS,
        SAMPLE_RATES,
    )

    return OutputFormatsResult(
        formats=[
            OutputFormat(
                format=fmt,
                label=LABELS[fmt],
                extension=ext,
                lossless=fmt in BIT_DEPTHS,
                bit_depths=list(BIT_DEPTHS.get(fmt, ())),
                bitrates_kbps=list(BITRATES.get(fmt, ())),
                sample_rates=list(FORMAT_SAMPLE_RATES.get(fmt, SAMPLE_RATES)),
            )
            for fmt, ext in EXTENSIONS.items()
        ],
        default_bit_depth=DEFAULT_BIT_DEPTH,
        default_bitrate_kbps=DEFAULT_BITRATE_KBPS,
    )


# --- shared output options ----------------------------------------------------------------------


class OutputParams(BaseModel):
    format: Literal["wav", "flac", "mp3", "ogg", "opus"] | None = Field(
        default=None,
        description="Output format. Default: from the output file's extension, else wav.",
    )
    bit_depth: int | None = Field(
        default=None,
        description=(
            "WAV 16, 24 or 32 (float); FLAC 16 or 24. Default: the source's, or the nearest the "
            "format takes (24 for a lossy source)."
        ),
    )
    bitrate_kbps: int | None = Field(
        default=None, description="MP3, Ogg and Opus bitrate in kbps. Default 192."
    )
    sample_rate: int | None = Field(
        default=None,
        description="Resample the output to this rate in Hz. Default: the source's rate.",
    )


def _encode_spec(p: OutputParams, default_format: str) -> EncodeSpec:
    from .transcode import BIT_DEPTHS, parse_spec

    # The Studio's dialog sends both and the unused one is ignored; here a wrong one is an error.
    fmt = p.format or default_format
    if fmt in BIT_DEPTHS and p.bitrate_kbps is not None:
        raise CommandError("invalid_argument", f"{fmt.upper()} is lossless: no bitrate.")
    if fmt not in BIT_DEPTHS and p.bit_depth is not None:
        raise CommandError("invalid_argument", f"{fmt.upper()} takes a bitrate, not a bit depth.")
    try:
        return parse_spec(p.format or default_format, p.bit_depth, p.bitrate_kbps, p.sample_rate)
    except ValueError as exc:
        raise CommandError("invalid_argument", str(exc)) from exc


#: What `silence_threshold_db` may be: from almost nothing to just under full scale.
SILENCE_THRESHOLD_RANGE_DB = (-120.0, -1.0)


def _silence_threshold_field() -> Any:
    low, high = SILENCE_THRESHOLD_RANGE_DB
    return Field(
        default=None,
        ge=low,
        le=high,
        description=f"With trim_silence: quieter than this counts as silence, in dBFS ({low:g} "
        f"to {high:g}). Default {SILENCE_THRESHOLD_DB:g}. Lower it for quiet recordings, raise "
        "it to cut a noise floor; a sound that never gets louder is left whole. analyze's "
        "silence measurement stays at the default.",
    )


def _check_threshold(trim_silence: bool, threshold: float | None) -> None:
    if threshold is not None and not trim_silence:
        raise ValueError("silence_threshold_db needs trim_silence")


class RegionParams(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    start: float | None = Field(
        default=None, ge=0, description="Start of the part to render, in seconds. Default 0."
    )
    end: float | None = Field(
        default=None, gt=0, description="End of the part to render, in seconds. Default: the end."
    )
    trim_silence: bool = Field(
        default=False,
        description="Cut the silence (below -50 dBFS, or silence_threshold_db) from the start "
        "and end of the part.",
    )
    silence_threshold_db: float | None = _silence_threshold_field()

    @model_validator(mode="after")
    def _ordered(self) -> RegionParams:
        if self.start is not None and self.end is not None and self.end <= self.start:
            raise ValueError("end must be after start")
        _check_threshold(self.trim_silence, self.silence_threshold_db)
        return self


def _decode(ctx: CommandContext, source_path: str) -> tuple[Any, Any]:
    """The sound at `source_path` as planar float32, and what ffprobe found about it."""
    from .decode import DecodeError, decode_audio_planar_probed

    cfg = ctx.config
    try:
        return decode_audio_planar_probed(source_path, cfg.paths.ffmpeg, cfg.paths.ffprobe)
    except DecodeError as exc:
        raise CommandError("invalid_argument", f"Could not decode {source_path}: {exc}") from exc


def _source_depth(spec: EncodeSpec, probe: Any, depth_from_source: bool) -> EncodeSpec:
    """With `depth_from_source`, a lossless output takes the source's bit depth."""
    from .transcode import source_bit_depth

    depth = source_bit_depth(spec.format, probe.bit_depth, probe.float_samples)
    if depth_from_source and depth is not None:
        return replace(spec, bit_depth=depth)
    return spec


def _run_chain(
    ctx: CommandContext,
    chain: ChainSpec,
    audio: Any,
    sr: int,
    name: str,
    warnings: list[str] | None = None,
) -> Any:
    """`chain` rendered over `audio`; what the render warns about (a mono mix that cancels) is
    added to `warnings`, named after the sound."""
    from .fx import ffmpeg_filter
    from .fx.chain import RenderError, render
    from .fx.store import FxStore

    ffmpeg_filter.configure(ctx.config.paths.ffmpeg)
    store = FxStore(ctx.config.studio.fx_cache_mb * 1024 * 1024)
    try:
        result = render(store, store.add_source(audio, sr), chain)
    except RenderError as exc:
        raise CommandError("failed", f"{name}: {exc}") from exc
    if warnings is not None:
        warnings += [f"{name}: {w}" for w in result.warnings]
    return result.audio


def _write_audio(
    ctx: CommandContext,
    audio: Any,
    sr: int,
    target: str,
    spec: EncodeSpec,
    source: Any,
    markers: list[Any] | None = None,
) -> tuple[float, int]:
    """Encode `audio` to `target`, which must not exist; written through a temporary file, so
    a failure leaves nothing. `source` (a SourceLink) says where it comes from, for the
    exported metadata; `markers` (export_metadata.Marker, WAV only) become cue points. Returns
    the output's duration in seconds and its sample rate."""
    import soundfile as sf

    from .scan import to_os_path
    from .transcode import TranscodeError, transcode_file

    cfg = ctx.config
    os_target = to_os_path(target)
    # Both temporaries sit next to the target: same drive (the render can be GBs; the system temp
    # drive may be small), and the final rename stays atomic. RF64 has no 4 GB limit.
    # Not named .wav: an index run scanning this folder meanwhile must not pick it up.
    wav_tmp = f"{os_target}.{os.getpid()}.render.tmp"
    out_tmp = f"{os_target}.{os.getpid()}.partial"
    try:
        sf.write(wav_tmp, audio.T, sr, subtype="FLOAT", format="RF64")
        transcode_file(
            wav_tmp,
            out_tmp,
            spec,
            cfg.paths.ffmpeg,
            dither=cfg.output.dither,
            source=source,
            markers=markers,
        )
        # A hard link, not a rename: os.rename replaces an existing target silently on POSIX.
        # os.link refuses one atomically on every OS, even one that appeared while this file
        # was rendering; the finally below removes the temporary name.
        try:
            os.link(out_tmp, os_target)
        except FileExistsError:
            raise
        except OSError as exc:
            # Filesystems without hard-link support (e.g. exFAT/FAT32 or some network shares):
            # fall back to replace only if the target still does not exist.
            unsupported = exc.errno in (
                errno.EPERM,
                errno.ENOTSUP,
                errno.EINVAL,
                errno.EXDEV,
            ) or getattr(exc, "winerror", None) in (1, 50)
            if unsupported and not os.path.exists(os_target):
                os.replace(out_tmp, os_target)
            else:
                raise CommandError("failed", f"Could not write {Path(target).name}: {exc}") from exc
    except FileExistsError as exc:
        raise CommandError(
            "invalid_argument", f"Already exists, not overwritten: {target}"
        ) from exc
    except TranscodeError as exc:
        log.warning("Encoding %s failed: %s", Path(target).name, exc)
        raise CommandError("failed", f"Encoding {Path(target).name} failed: {exc.reason}") from exc
    except OSError as exc:
        raise CommandError("failed", f"Could not write {Path(target).name}: {exc}") from exc
    finally:
        for leftover in (wav_tmp, out_tmp):
            with suppress(OSError):
                os.remove(leftover)
    frames = audio.shape[1]
    out_rate = spec.sample_rate or sr
    return round(frames / sr, 3), out_rate


def _render_to(
    ctx: CommandContext,
    chain: ChainSpec,
    source_path: str,
    target: str,
    spec: EncodeSpec,
    region: RegionParams,
    depth_from_source: bool = False,
) -> tuple[float, int, Peaks, list[str]]:
    """Decode `source_path`, render `chain` over it and encode the result to `target` (see
    `_write_audio`). With `depth_from_source`, a lossless output takes the source's bit depth.
    Also returns the rendered audio's peaks, measured before encoding, and what the render
    warned about."""
    from .analysis import peaks
    from .export_metadata import SourceLink
    from .fx.chain import clamp_region
    from .fx.region import resolve_region

    audio, probe = _decode(ctx, source_path)
    sr = probe.sample_rate
    spec = _source_depth(spec, probe, depth_from_source)
    try:
        span = resolve_region(
            audio,
            sr,
            region.start,
            region.end,
            region.trim_silence,
            region.silence_threshold_db,
        )
    except ValueError as exc:
        raise CommandError("invalid_argument", f"{Path(source_path).name}: {exc}") from exc
    if span is not None:
        chain = chain.model_copy(update={"region": span})
    warnings: list[str] = []
    out = _run_chain(ctx, chain, audio, sr, Path(source_path).name, warnings)
    audio_frames = int(audio.shape[-1])
    del audio
    # A reversed output is not a stretch of the source: its place in it is unknown.
    reversed_ = sum(m.enabled and m.type == "reverse" for m in chain.modules) % 2 == 1
    start = clamp_region(chain.region, audio_frames)[0]
    link = SourceLink(path=source_path, start_s=None if reversed_ else start / sr)
    measured = peaks(out, sr)
    duration, rate = _write_audio(ctx, out, sr, target, spec, link)
    return duration, rate, measured, warnings


def _source_path(ctx: CommandContext, ref: str) -> tuple[str, str | None]:
    """The file to read for `ref` (a file_id, an indexed path or any audio file) and its
    file_id when it is indexed."""
    from .scan import indexed_os_path, to_os_path

    row = ctx.store.get_file_by_id_or_path(ref)
    if row is None and ctx.library_only:
        raise CommandError("not_found", f"Not a sound in the library: {ref}")
    path = os.path.normpath(str(row["path"])) if row is not None else ref
    # An indexed sound must still be the file that was indexed (a swapped-in link is refused).
    readable = indexed_os_path(row) is not None if row is not None else None
    if readable is False or (row is None and not os.path.isfile(to_os_path(path))):
        what = "Not on disk" if row is not None else "Not a file or a sound in the library"
        raise CommandError("not_found", f"{what}: {ref}")
    return path, (str(row["file_id"]) if row is not None else None)


def _configured_roots(ctx: CommandContext) -> list[str]:
    """Current library roots, refreshing from `settings.json` when present so long-lived
    processes (MCP) see roots added or removed through the server or CLI."""
    return ctx.config.reload_library_roots()


def _library_root(ctx: CommandContext, path: str) -> str | None:
    """The configured library root `path` lies under, or None."""
    from .scan import normalize_path

    key = normalize_path(path).lower()
    roots = [normalize_path(r) for r in _configured_roots(ctx)]
    for root in sorted(roots, key=len, reverse=True):
        if key.startswith(root.lower().rstrip("/") + "/"):
            return root
    return None


class RenderedFile(BaseModel):
    source: str
    source_file_id: str | None = Field(description="Set when the source is in the library.")
    target: str | None = Field(description="The file written; null when this one failed.")
    duration_s: float | None = None
    sample_rate: int | None = None
    error: str | None = Field(default=None, description="Why this file failed.")
    peak_dbfs: float | None = Field(
        default=None, description="fx_render and fx_apply: the output's sample peak."
    )
    true_peak_dbtp: float | None = Field(
        default=None, description="fx_render and fx_apply: the output's true peak."
    )


class IndexedFile(BaseModel):
    file_id: str
    path: str
    status: str = Field(description="ok, or error with the reason in `error`.")
    error: str | None = None


class IndexFilesResult(BaseModel):
    count: int
    files: list[IndexedFile]


class FxRenderResult(BaseModel):
    file: RenderedFile
    in_library: bool = Field(
        description="The output is inside a library root, so `index_files` can index it."
    )
    indexed: IndexFilesResult | None = Field(
        default=None, description="Set when the CLI indexed the output right away."
    )
    warnings: list[str] = Field(
        default_factory=list, description="Clipping in the output, for one."
    )


# --- fx_render ----------------------------------------------------------------------------------


class FxRenderParams(OutputParams, RegionParams):
    chain: str | dict[str, Any] = Field(description="A chain file's path, or the chain itself.")
    sound: SoundRef = Field(
        min_length=1, description="A file_id, an indexed path or any audio file."
    )
    output: str = Field(min_length=1, description="The file to write; must not exist.")


@command("fx_render", FxRenderParams, FxRenderResult)
def fx_render(ctx: CommandContext, p: FxRenderParams) -> FxRenderResult:
    """Run an effects chain over one sound and write the result."""
    from .transcode import EXTENSIONS

    chain = load_chain(p.chain, files=not ctx.library_only)
    source, fid = _source_path(ctx, p.sound)
    target = os.path.abspath(p.output)
    ext = Path(target).suffix.lower().lstrip(".")
    spec = _encode_spec(p, ext if ext in EXTENSIONS else "wav")
    if Path(target).suffix.lower() != spec.extension:
        raise CommandError(
            "invalid_argument", f"{spec.format.upper()} output needs a {spec.extension} name."
        )
    from .scan import to_os_path

    if os.path.exists(to_os_path(target)):
        raise CommandError("invalid_argument", f"Already exists, not overwritten: {target}")
    if not os.path.isdir(to_os_path(os.path.dirname(target))):
        raise CommandError("not_found", f"Folder not found: {os.path.dirname(target)}")
    duration, rate, measured, chain_warnings = _render_to(
        ctx, chain, source, target, spec, p, p.bit_depth is None
    )
    return FxRenderResult(
        file=RenderedFile(
            source=source,
            source_file_id=fid,
            target=target,
            duration_s=duration,
            sample_rate=rate,
            peak_dbfs=measured.peak_dbfs,
            true_peak_dbtp=measured.true_peak_dbtp,
        ),
        in_library=_library_root(ctx, target) is not None,
        warnings=_peak_warnings(measured) + chain_warnings,
    )


def _peak_warnings(measured: Peaks, name: str = "") -> list[str]:
    from .analysis import level_warnings

    found = level_warnings(measured.peak_dbfs, measured.true_peak_dbtp, measured.clipped_samples)
    return [f"{name}: {w}" if name else w for w in found]


# --- fx_apply -----------------------------------------------------------------------------------


class FxApplyParams(OutputParams):
    chain: str | dict[str, Any] = Field(description="A chain file's path, or the chain itself.")
    sounds: list[str] = Field(
        default_factory=list,
        max_length=MAX_SOUNDS,
        description="file_ids, indexed paths, audio files or folders (their audio files); or "
        "leave out and give select.",
    )
    select: Selection | None = Field(
        None, description="Instead of sounds: a search or filters that pick library sounds."
    )
    destination: str = Field(
        min_length=1, description="The folder to write into (created if needed)."
    )
    recursive: bool = Field(
        default=False, description="Take audio files in subfolders of folders too."
    )
    suffix: str = Field(
        default="", max_length=64, description="Added to each file's name before the extension."
    )
    trim_silence: bool = Field(
        default=False,
        description="Cut the silence (below -50 dBFS, or silence_threshold_db) from the start "
        "and end of each sound.",
    )
    silence_threshold_db: float | None = _silence_threshold_field()

    @field_validator("suffix")
    @classmethod
    def _plain_suffix(cls, v: str) -> str:
        from .filenames import usable_in_name

        if not usable_in_name(v):
            raise ValueError("suffix must be usable in a file name")
        return v

    @model_validator(mode="after")
    def _no_blank_sounds(self) -> FxApplyParams:
        if any(not s.strip() for s in self.sounds):
            raise ValueError("sounds must not be empty")
        if bool(self.sounds) == (self.select is not None):
            raise ValueError("give sounds or select, not both")
        _check_threshold(self.trim_silence, self.silence_threshold_db)
        return self


class FxApplyResult(BaseModel):
    destination: str
    count: int = Field(description="Files written.")
    failed: int = Field(description="Files that failed; each has its error in `files`.")
    files: list[RenderedFile]
    in_library: bool = Field(
        description="The destination is inside a library root, so `index_files` can index it."
    )
    indexed: IndexFilesResult | None = Field(
        default=None, description="Set when the CLI indexed the outputs right away."
    )
    warnings: list[str] = Field(default_factory=list)


def _expand(ctx: CommandContext, refs: list[str], recursive: bool) -> list[str]:
    """Folders become their audio files (sorted); everything else stays as given."""
    from .scan import normalize_path, to_os_path

    out: list[str] = []
    for ref in refs:
        os_ref = to_os_path(ref) if os.path.isabs(ref) else ref
        if os.path.isdir(os_ref):
            walker = (
                (os.path.join(d, f) for d, _, fs in os.walk(os_ref) for f in fs)
                if recursive
                else (e.path for e in os.scandir(os_ref) if e.is_file())
            )
            # Back to the plain form (no \\?\ prefix) for messages and results.
            found = (os.path.normpath(normalize_path(f)) for f in walker)
            lib_exts = [
                e.lower() if e.startswith(".") else f".{e.lower()}"
                for e in ctx.config.library.extensions
            ]
            exts = {e.lower() for e in AUDIO_EXTENSIONS} | set(lib_exts)
            out += sorted((f for f in found if Path(f).suffix.lower() in exts), key=str.lower)
        else:
            out.append(ref)
    if len(out) > MAX_APPLY_FILES:
        raise CommandError(
            "invalid_argument", f"{len(out)} files; one call takes at most {MAX_APPLY_FILES}."
        )
    if not out:
        raise CommandError("not_found", "No audio files in what was given.")
    return out


@command("fx_apply", FxApplyParams, FxApplyResult)
def fx_apply(ctx: CommandContext, p: FxApplyParams) -> FxApplyResult:
    """Run an effects chain over many sounds or folders, one output file each."""
    from .commands import _unique_name

    chain = load_chain(p.chain, files=not ctx.library_only)
    spec = _encode_spec(p, "wav")
    from .scan import to_os_path

    dest = os.path.abspath(p.destination)
    os_dest = to_os_path(dest)
    if os.path.exists(os_dest) and not os.path.isdir(os_dest):
        raise CommandError("invalid_argument", f"Not a folder: {dest}")
    picked = p.sounds if p.select is None else select_sounds(ctx, p.select)[0]
    refs = _expand(ctx, picked, p.recursive)
    taken: set[str] | None = None

    files: list[RenderedFile] = []
    clip_warnings: list[str] = []
    for i, ref in enumerate(refs, start=1):
        try:
            source, fid = _source_path(ctx, ref)
            if taken is None:
                os.makedirs(os_dest, exist_ok=True)
                taken = {n.lower() for n in os.listdir(os_dest)}
            name = _unique_name(Path(source).stem + p.suffix + spec.extension, taken)
            target = os.path.join(dest, name)
            duration, rate, measured, chain_warnings = _render_to(
                ctx,
                chain,
                source,
                target,
                spec,
                RegionParams(
                    trim_silence=p.trim_silence, silence_threshold_db=p.silence_threshold_db
                ),
                p.bit_depth is None,
            )
            files.append(
                RenderedFile(
                    source=source,
                    source_file_id=fid,
                    target=target,
                    duration_s=duration,
                    sample_rate=rate,
                    peak_dbfs=measured.peak_dbfs,
                    true_peak_dbtp=measured.true_peak_dbtp,
                )
            )
            clip_warnings += _peak_warnings(measured, name) + chain_warnings
            ctx.log(f"[{i}/{len(refs)}] {name}")
        except Exception as exc:  # noqa: BLE001 - one file's failure is reported, the rest go on
            reason = (
                exc.message if isinstance(exc, CommandError) else f"{type(exc).__name__}: {exc}"
            )
            files.append(RenderedFile(source=ref, source_file_id=None, target=None, error=reason))
            ctx.log(f"[{i}/{len(refs)}] failed: {reason}")
    failed = sum(1 for f in files if f.error is not None)
    if failed == len(files):
        first = files[0].error
        more = f" (and {failed - 1} more)" if failed > 1 else ""
        raise CommandError("failed", f"No file was written: {first}{more}")
    return FxApplyResult(
        destination=dest,
        count=len(files) - failed,
        failed=failed,
        files=files,
        in_library=_library_root(ctx, os.path.join(dest, "x")) is not None,
        warnings=([f"{failed} of {len(files)} files failed; see their error."] if failed else [])
        + _clip_summary(clip_warnings),
    )


#: Clipping warnings listed one by one in an `fx_apply` result; past this, one line sums them up.
MAX_CLIP_WARNINGS = 10


def _clip_summary(found: list[str]) -> list[str]:
    if len(found) <= MAX_CLIP_WARNINGS:
        return found
    rest = len(found) - MAX_CLIP_WARNINGS
    return [*found[:MAX_CLIP_WARNINGS], f"... and {rest} more level warnings: see each peak_dbfs."]


# --- variations_generate ------------------------------------------------------------------------


class VariationsParams(OutputParams):
    sound: SoundRef = Field(
        min_length=1, description="A file_id, an indexed path or any audio file."
    )
    destination: str = Field(
        min_length=1, description="The folder to write the takes into (created if needed)."
    )

    chain: str | dict[str, Any] | None = Field(
        default=None,
        description="A chain file's path, or the chain itself, run over the sound first: the "
        "takes are made from its output.",
    )
    spec: VariationSpec = Field(
        default_factory=VariationSpec, description="How the takes differ; count is how many."
    )
    seed: int | None = Field(
        default=None,
        ge=0,
        le=0xFFFFFFFF,
        description="The batch seed: the same sound, spec and seed give the same takes. "
        "Default: a new one (the result gives it).",
    )


class VariationFile(RenderedFile):
    take: int = Field(description="The take's number in the batch, from 1.")
    semitones: float = Field(description="The take's overall pitch shift.")
    length_ratio: float = Field(description="Take length / source length.")
    level_db: float = Field(description="The take's level change.")
    tilt_db: float = Field(description="The take's bright (+) or dark (-) tilt.")
    attack_db: float = Field(description="The hit's level change against the body.")
    timing_ms: float = Field(description="How far the body moved against the hit.")


class VariationsResult(BaseModel):
    destination: str
    seed: int = Field(description="The batch seed; pass it again to make the same takes.")
    count: int = Field(description="Files written.")
    files: list[VariationFile]
    in_library: bool = Field(
        description="The destination is inside a library root, so `index_files` can index it."
    )
    indexed: IndexFilesResult | None = Field(
        default=None, description="Set when the CLI indexed the outputs right away."
    )


@command("variations_generate", VariationsParams, VariationsResult)
def variations_generate(ctx: CommandContext, p: VariationsParams) -> VariationsResult:
    """Make round-robin takes of one sound: copies spread evenly in pitch, level, tone, attack
    and timing, each with its own tail, one file each, named <name>_var_01 and on."""
    from .commands import _unique_name
    from .export_metadata import SourceLink
    from .fx.variations import generate, new_seed, take_name
    from .scan import to_os_path

    chain = load_chain(p.chain, files=not ctx.library_only) if p.chain is not None else None
    spec = _encode_spec(p, "wav")
    source, fid = _source_path(ctx, p.sound)
    dest = os.path.abspath(p.destination)
    os_dest = to_os_path(dest)
    if os.path.exists(os_dest) and not os.path.isdir(os_dest):
        raise CommandError("invalid_argument", f"Not a folder: {dest}")

    audio, probe = _decode(ctx, source)
    sr = probe.sample_rate
    spec = _source_depth(spec, probe, p.bit_depth is None)
    if chain is not None:
        audio = _run_chain(ctx, chain, audio, sr, Path(source).name)
    seed = new_seed() if p.seed is None else p.seed
    takes = generate(audio, sr, p.spec, seed)
    del audio

    os.makedirs(os_dest, exist_ok=True)
    taken = {n.lower() for n in os.listdir(os_dest)}
    files: list[VariationFile] = []
    for t in takes:
        name = _unique_name(take_name(Path(source).stem, t.index) + spec.extension, taken)
        target = os.path.join(dest, name)
        # A take keeps the source's description, but it is not a stretch of it.
        link = SourceLink(path=source, start_s=None)
        duration, rate = _write_audio(ctx, t.audio, sr, target, spec, link)
        files.append(
            VariationFile(
                source=source,
                source_file_id=fid,
                target=target,
                duration_s=duration,
                sample_rate=rate,
                take=t.index + 1,
                semitones=round(t.semitones, 3),
                length_ratio=round(t.length_ratio, 4),
                level_db=t.level_db,
                tilt_db=t.tilt_db,
                attack_db=t.attack_db,
                timing_ms=t.timing_ms,
            )
        )
        ctx.log(f"[{t.index + 1}/{len(takes)}] {name}")
    return VariationsResult(
        destination=dest,
        seed=seed,
        count=len(files),
        files=files,
        in_library=_library_root(ctx, os.path.join(dest, "x")) is not None,
    )


# --- split_plan, split_write --------------------------------------------------------------------


# Defined before the params that use it: the MCP adapter builds tool signatures from the
# field annotations, and a forward reference would not resolve there.
class SplitNameParam(BaseModel):
    model_config = ConfigDict(extra="forbid")

    number: int = Field(ge=1, description="The piece's number, from 1, as split_plan lists it.")
    name: str = Field(
        min_length=1,
        max_length=255,
        description="The name its file gets, without extension; letters, digits and . _ - space "
        "are kept, anything else is dropped (a name left empty is ignored). Names are made unique, "
        "so a repeated one gets _2, _3.",
    )


class SplitParams(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    sound: SoundRef = Field(
        min_length=1, description="A file_id, an indexed path or any audio file."
    )
    chain: str | dict[str, Any] | None = Field(
        default=None,
        description="A chain file's path, or the chain itself, run over the sound first: the "
        "split is made of its output.",
    )
    spec: SplitSpec = Field(
        default_factory=SplitSpec, description="Where the pauses are and how pieces are made."
    )
    joins_s: list[float] = Field(
        default_factory=list,
        max_length=10000,
        description="Join the pieces at these cuts: a time (s) inside the cut's pause, such as "
        "a cut's at_s from split_plan, or the time of one of cuts_s. The pieces become one file, "
        "the pause between them kept, and the ranges joined stay listed in it.",
    )
    cuts_s: list[float] = Field(
        default_factory=list,
        max_length=10000,
        description="Also cut at these times (s), moved onto the nearest zero crossing; no "
        "padding, and the minimum piece length does not merge them away.",
    )
    names: list[SplitNameParam] = Field(
        default_factory=list,
        max_length=10000,
        description="Names for pieces, by number in split_plan; the others are named "
        "<sound>_01 and on. In one file, a piece's name is its marker label.",
    )


class SplitRange(BaseModel):
    start_s: float
    end_s: float
    duration_s: float


class SplitPiece(BaseModel):
    """One output file."""

    number: int = Field(description="The piece's number, from 1.")
    name: str = Field(description="The name its file gets, without extension.")
    start_s: float
    end_s: float
    duration_s: float = Field(description="Its whole length, the pauses inside included.")
    ranges: list[SplitRange] = Field(
        description="What was joined into it by joins_s, in order; one range when nothing was."
    )


class SplitCutInfo(BaseModel):
    at_s: float = Field(description="Where the cut is (the middle of its pause).")
    pause_start_s: float
    pause_end_s: float
    state: Literal["cut", "joined", "merged", "manual"] = Field(
        description="cut: splits here; joined: joined by joins_s; merged: joined because a side "
        "is shorter than min_piece_ms; manual: from cuts_s."
    )


class SplitPlanResult(BaseModel):
    duration_s: float = Field(description="Length of the sound split.")
    sample_rate: int
    count: int = Field(description="Pieces.")
    pieces: list[SplitPiece]
    cuts: list[SplitCutInfo]


def _chain_output(
    ctx: CommandContext, sound: str, chain_ref: str | dict[str, Any] | None
) -> tuple[str, str | None, Any, int, Any, int | None]:
    """Decode a sound and run a chain over it, for commands that work on a chain's output: the
    source path, its file_id, the audio, its rate, the probe, and the source frame the audio
    starts at (None when the chain plays it backwards)."""
    from .fx.chain import clamp_region

    chain = load_chain(chain_ref, files=not ctx.library_only) if chain_ref is not None else None
    source, fid = _source_path(ctx, sound)
    audio, probe = _decode(ctx, source)
    sr = probe.sample_rate
    origin: int | None = 0
    if chain is not None:
        reversed_ = sum(m.enabled and m.type == "reverse" for m in chain.modules) % 2 == 1
        origin = None if reversed_ else clamp_region(chain.region, int(audio.shape[1]))[0]
        audio = _run_chain(ctx, chain, audio, sr, Path(source).name)
    return source, fid, audio, sr, probe, origin


def _split(
    ctx: CommandContext, p: SplitParams
) -> tuple[str, str | None, Any, int, Any, Any, int | None]:
    """Decode the sound, run the chain and plan the split: the source path, its file_id, the
    audio split, its rate, the probe, the plan, and the source frame the audio starts at (None
    when the chain plays it backwards)."""
    from .fx.dsp import js_round
    from .fx.split import (
        ManualCut,
        join_manual_cuts,
        level_envelope,
        snap_manual_cuts,
        split_plan,
    )

    source, fid, audio, sr, probe, origin = _chain_output(ctx, p.sound, p.chain)
    manual = snap_manual_cuts(
        audio, sr, (ManualCut(i, js_round(t * sr)) for i, t in enumerate(p.cuts_s))
    )
    joins = [js_round(t * sr) for t in p.joins_s]
    env = level_envelope(audio, sr)
    pauses = [c.pause for c in split_plan(env, p.spec).cuts] if manual and joins else []
    manual = join_manual_cuts(manual, joins, sr, pauses)
    plan = split_plan(env, p.spec, joins, manual)
    return source, fid, audio, sr, probe, plan, origin


def _piece_names(plan: Any, stem: str, named: list[SplitNameParam]) -> list[str]:
    """The pieces' output names, with the names given by number applied."""
    from .fx.split import PieceName, piece_names

    count = len(plan.segments)
    for n in named:
        if n.number > count:
            raise CommandError(
                "invalid_argument", f"No piece {n.number}: the split has {count} piece(s)."
            )
    return piece_names(
        plan.segments,
        stem,
        (
            PieceName(
                (plan.segments[n.number - 1].start + plan.segments[n.number - 1].end) // 2, n.name
            )
            for n in named
        ),
    )


def _seconds(frames: int, sr: int) -> float:
    return round(frames / sr, 4)


def _split_pieces(plan: Any, names: list[str], sr: int) -> list[SplitPiece]:
    """Every piece of the plan as the commands list it."""
    return [
        SplitPiece(
            number=i + 1,
            name=names[i],
            start_s=_seconds(s.start, sr),
            end_s=_seconds(s.end, sr),
            duration_s=_seconds(s.end - s.start, sr),
            ranges=[
                SplitRange(
                    start_s=_seconds(r.start, sr),
                    end_s=_seconds(r.end, sr),
                    duration_s=_seconds(r.end - r.start, sr),
                )
                for r in rows
            ],
        )
        for i, (s, rows) in enumerate(zip(plan.segments, plan.pieces, strict=True))
    ]


@command("split_plan", SplitParams, SplitPlanResult)
def split_plan_command(ctx: CommandContext, p: SplitParams) -> SplitPlanResult:
    """Find where a long recording (e.g. a dialogue session) splits into pieces at its pauses,
    without writing anything: each piece's time span and name, and every cut. Adjust the spec,
    joins_s and cuts_s, then write the pieces with split_write."""
    source, _, audio, sr, _, plan, _ = _split(ctx, p)
    names = _piece_names(plan, Path(source).stem, p.names)
    return SplitPlanResult(
        duration_s=_seconds(int(audio.shape[1]), sr),
        sample_rate=sr,
        count=len(plan.segments),
        pieces=_split_pieces(plan, names, sr),
        cuts=[
            SplitCutInfo(
                at_s=_seconds(c.at, sr),
                pause_start_s=_seconds(c.pause.start, sr),
                pause_end_s=_seconds(c.pause.end, sr),
                state=c.state,
            )
            for c in plan.cuts
        ],
    )


class SplitWriteParams(SplitParams, OutputParams):
    destination: str = Field(
        min_length=1, description="The folder to write into (created if needed)."
    )
    leave_out: list[int] = Field(
        default_factory=list,
        max_length=10000,
        description="Piece numbers (from 1, as split_plan lists them) not to write.",
    )
    one_file: bool = Field(
        default=False,
        description="Write one WAV, <name>.split.wav, with a marker per piece instead of a file "
        "per piece; a left-out piece is cut out of it together with the pause after it.",
    )


class SplitWriteResult(BaseModel):
    destination: str
    count: int = Field(description="Files written.")
    files: list[RenderedFile]
    pieces: list[SplitPiece] = Field(description="The pieces written.")
    in_library: bool = Field(
        description="The destination is inside a library root, so `index_files` can index it."
    )
    indexed: IndexFilesResult | None = Field(
        default=None, description="Set when the CLI indexed the outputs right away."
    )


@command("split_write", SplitWriteParams, SplitWriteResult)
def split_write(ctx: CommandContext, p: SplitWriteParams) -> SplitWriteResult:
    """Split a long recording at its pauses and write the pieces, one file each named
    <name>_01 and on (or as `names` says), or one WAV with a marker per piece. Takes the same
    settings as split_plan."""
    from .commands import _unique_name
    from .export_metadata import Marker, SourceLink
    from .fx.split import included, join_layout, join_pieces, piece_audio
    from .scan import to_os_path

    spec = _encode_spec(p, "wav")
    if p.one_file and spec.format != "wav":
        raise CommandError("invalid_argument", "One file with markers is written as WAV.")
    dest = os.path.abspath(p.destination)
    os_dest = to_os_path(dest)
    if os.path.exists(os_dest) and not os.path.isdir(os_dest):
        raise CommandError("invalid_argument", f"Not a folder: {dest}")

    source, fid, audio, sr, probe, plan, origin = _split(ctx, p)
    spec = _source_depth(spec, probe, p.bit_depth is None)
    count = len(plan.segments)
    wrong = [n for n in p.leave_out if not 1 <= n <= count]
    if wrong:
        raise CommandError(
            "invalid_argument", f"No piece {wrong[0]}: the split has {count} piece(s)."
        )
    stem = Path(source).stem
    names = _piece_names(plan, stem, p.names)
    left_out = [(plan.segments[n - 1].start + plan.segments[n - 1].end) // 2 for n in p.leave_out]
    keep = included(plan.segments, left_out)
    written = [pc for pc, k in zip(_split_pieces(plan, names, sr), keep, strict=True) if k]
    if not written:
        raise CommandError("invalid_argument", "No pieces to write.")

    os.makedirs(os_dest, exist_ok=True)
    taken = {n.lower() for n in os.listdir(os_dest)}
    files: list[RenderedFile] = []
    if p.one_file:
        layout = join_layout(plan.segments, keep, int(audio.shape[1]))
        joined = join_pieces(audio, layout, p.spec, sr)
        del audio
        markers = [Marker(at, w.name) for at, w in zip(layout.starts, written, strict=True)]
        target = os.path.join(dest, _unique_name(f"{stem}.split{spec.extension}", taken))
        # With a piece cut out, the file is no longer one stretch of the source.
        placed = origin is not None and not layout.cut
        link = SourceLink(
            path=source, start_s=origin / sr if origin is not None and placed else None
        )
        duration, rate = _write_audio(ctx, joined, sr, target, spec, link, markers)
        files.append(
            RenderedFile(
                source=source,
                source_file_id=fid,
                target=target,
                duration_s=duration,
                sample_rate=rate,
            )
        )
    else:
        segments = plan.segments
        for w in written:
            seg = segments[w.number - 1]
            target = os.path.join(dest, _unique_name(w.name + spec.extension, taken))
            place = None if origin is None else (origin + seg.start) / sr
            link = SourceLink(path=source, start_s=place)
            duration, rate = _write_audio(
                ctx, piece_audio(audio, seg, sr, p.spec), sr, target, spec, link
            )
            files.append(
                RenderedFile(
                    source=source,
                    source_file_id=fid,
                    target=target,
                    duration_s=duration,
                    sample_rate=rate,
                )
            )
            ctx.log(f"[{w.number}/{count}] {Path(target).name}")
    return SplitWriteResult(
        destination=dest,
        count=len(files),
        files=files,
        pieces=written,
        in_library=_library_root(ctx, os.path.join(dest, "x")) is not None,
    )


# --- loop_find, loop_write ----------------------------------------------------------------------


class LoopSoundParams(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    sound: SoundRef = Field(
        min_length=1, description="A file_id, an indexed path or any audio file."
    )
    chain: str | dict[str, Any] | None = Field(
        default=None,
        description="A chain file's path, or the chain itself, run over the sound first: the "
        "loop is made of its output.",
    )


class LoopFindParams(LoopSoundParams):
    min_length_s: float = Field(
        default=1.5, gt=0, le=3600, description="Shortest loop to suggest, in seconds."
    )
    end_s: float | None = Field(
        default=None,
        ge=0,
        description="Keep the loop's end here (s) and find starts for it; both ends are free "
        "when left out.",
    )
    window_ms: float = Field(
        default=400, ge=20, le=4000, description="Audio compared on each side of a join (ms)."
    )
    count: int = Field(default=8, ge=1, le=32, description="Most suggestions to return.")


class LoopCandidateInfo(BaseModel):
    number: int = Field(description="The suggestion's number, from 1, best first.")
    start_s: float
    end_s: float
    duration_s: float
    score: float = Field(description="How cleanly the end joins the start, 0 to 1.")
    period: bool = Field(description="The length is the sound's own repetition period.")


class LoopFindResult(BaseModel):
    duration_s: float = Field(description="Length of the sound searched.")
    sample_rate: int
    candidates: list[LoopCandidateInfo]
    reason: str | None = Field(default=None, description="Why there are none.")


@command("loop_find", LoopFindParams, LoopFindResult)
def loop_find(ctx: CommandContext, p: LoopFindParams) -> LoopFindResult:
    """Suggest where a sound loops cleanly: start and end times, best first, each with how
    cleanly its end joins its start. Then write one with loop_write."""
    from .fx.dsp import js_round
    from .loop_search import find_loop_candidates

    _, _, audio, sr, _, _ = _chain_output(ctx, p.sound, p.chain)
    frames = int(audio.shape[1])
    end = None if p.end_s is None else max(1, min(frames, js_round(p.end_s * sr)))
    found = find_loop_candidates(
        audio,
        sr,
        mode="pairs" if end is None else "fixed_end",
        loop_end=end,
        min_length=max(2, js_round(p.min_length_s * sr)),
        max_length_s=ctx.config.studio.loop_max_length_s,
        window_ms=p.window_ms,
        count=p.count,
    )
    return LoopFindResult(
        duration_s=_seconds(frames, sr),
        sample_rate=sr,
        candidates=[
            LoopCandidateInfo(
                number=i + 1,
                start_s=_seconds(c.start, sr),
                end_s=_seconds(c.end, sr),
                duration_s=_seconds(c.end - c.start, sr),
                score=round(c.score, 3),
                period=c.period,
            )
            for i, c in enumerate(found.candidates)
        ],
        reason=found.reason,
    )


class LoopWriteParams(LoopSoundParams, OutputParams):
    destination: str = Field(
        min_length=1, description="The folder to write into (created if needed)."
    )
    start_s: float = Field(default=0, ge=0, description="Loop start (s). Default the start.")
    end_s: float | None = Field(
        default=None, ge=0, description="Loop end (s). Default the end of the sound."
    )
    snap: bool = Field(
        default=True,
        description="Move the points given (start_s above 0, end_s) onto the nearest rising "
        "zero crossing first; the sound's own start and end stay where they are. With a "
        "crossfade, one point may then move up to 25 ms to bring its two sides into phase.",
    )
    spec: LoopSpec = Field(default_factory=LoopSpec, description="How the seam is blended.")


class LoopWriteResult(BaseModel):
    destination: str
    file: RenderedFile
    start_s: float = Field(description="Where the loop starts, once snapped and aligned.")
    end_s: float = Field(description="Where the loop ends, once snapped and aligned.")
    duration_s: float = Field(description="The loop's length (head placement: one fade shorter).")
    placement: Literal["pre", "post", "head"] = Field(
        description="The crossfade placement used (auto, or one without room, falls back)."
    )
    fade_ms: float = Field(description="The crossfade used (head placement: at most half).")
    seam_score: float = Field(
        description="How smooth the wrap is and how well the crossfade holds the level, 0 to 1."
    )
    level_continuity: float = Field(
        description="How well the level holds through the crossfade, 0 to 1 (1 without one)."
    )
    level_dev_db: float = Field(
        description="The crossfade's largest departure (dB) from the level of its two sides: "
        "negative is a dip."
    )
    in_library: bool = Field(
        description="The destination is inside a library root, so `index_files` can index it."
    )
    indexed: IndexFilesResult | None = Field(
        default=None, description="Set when the CLI indexed the outputs right away."
    )


@command("loop_write", LoopWriteParams, LoopWriteResult)
def loop_write(ctx: CommandContext, p: LoopWriteParams) -> LoopWriteResult:
    """Bake a loop of a sound and write it as <name>.loop: the region between start_s and end_s
    with its end crossfaded into its start, so it repeats without a click. A WAV gets loop points
    a sampler reads. Use loop_find for good start and end times."""
    from .commands import _unique_name
    from .export_metadata import SourceLink
    from .fx.dsp import js_round
    from .fx.loop import (
        BakedEdges,
        bake,
        crossfade,
        layout_for,
        level_deviation,
        seam_metrics,
    )
    from .scan import to_os_path

    spec = _encode_spec(p, "wav")
    dest = os.path.abspath(p.destination)
    os_dest = to_os_path(dest)
    if os.path.exists(os_dest) and not os.path.isdir(os_dest):
        raise CommandError("invalid_argument", f"Not a folder: {dest}")
    source, fid, audio, sr, probe, origin = _chain_output(ctx, p.sound, p.chain)
    spec = _source_depth(spec, probe, p.bit_depth is None)
    frames = int(audio.shape[1])
    end = frames if p.end_s is None else js_round(p.end_s * sr)
    start = js_round(p.start_s * sr)
    if end - start < 2 or start >= frames:
        raise CommandError(
            "invalid_argument", "The loop must end after it starts, inside the sound."
        )
    try:
        layout = layout_for(audio, sr, start, end, p.spec, p.snap, align=True)
    except ValueError as exc:
        raise CommandError("invalid_argument", str(exc)) from exc
    faded = crossfade(audio, layout, sr)
    level_dev = level_deviation(audio, layout, faded, sr)
    baked = bake(audio, layout, faded)
    del audio
    metrics = seam_metrics(BakedEdges.of(baked), sr, level_dev)

    os.makedirs(os_dest, exist_ok=True)
    taken = {n.lower() for n in os.listdir(os_dest)}
    target = os.path.join(dest, _unique_name(f"{Path(source).stem}.loop{spec.extension}", taken))
    first = layout.start + layout.head_skip
    link = SourceLink(
        path=source, start_s=None if origin is None else (origin + first) / sr, loop=True
    )
    duration, rate = _write_audio(ctx, baked, sr, target, spec, link)
    return LoopWriteResult(
        destination=dest,
        file=RenderedFile(
            source=source,
            source_file_id=fid,
            target=target,
            duration_s=duration,
            sample_rate=rate,
        ),
        start_s=_seconds(layout.start, sr),
        end_s=_seconds(layout.end, sr),
        duration_s=_seconds(layout.length, sr),
        placement=layout.mode,
        fade_ms=round(layout.fade / sr * 1000, 1),
        seam_score=round(metrics.seam_score, 3),
        level_continuity=round(metrics.level_continuity, 3),
        level_dev_db=round(metrics.level_dev_db, 1) + 0.0,
        in_library=_library_root(ctx, os.path.join(dest, "x")) is not None,
    )


# --- fx_trace -----------------------------------------------------------------------------------

#: Most values `fx_trace` returns per series; a longer sound gets a coarser step.
MAX_TRACE_POINTS = 20000


class FxTraceParams(RegionParams):
    chain: str | dict[str, Any] = Field(description="A chain file's path, or the chain itself.")
    sound: SoundRef = Field(
        min_length=1, description="A file_id, an indexed path or any audio file."
    )

    module: str = Field(
        min_length=1,
        description="The id of the dynamics module to trace (compressor, gate, de_esser, "
        "limiter or multiband_compressor), as the chain names it. It must be on.",
    )
    step_ms: float = Field(
        default=10.0,
        ge=1.0,
        le=1000.0,
        description="One value per this many ms (the most reduction and the highest level in "
        "it). Longer sounds get a coarser step, so no series passes "
        f"{MAX_TRACE_POINTS} values.",
    )


class FxTraceBand(BaseModel):
    band: str = Field(description="low, mid or high.")
    most_down_db: float = Field(description="The most the band is turned down (dB, <= 0).")
    most_up_db: float = Field(description="The most the band is turned up (dB, >= 0).")
    gain_db: list[float] = Field(
        description="The band's gain per step (dB, either way): the furthest from 0 in the step."
    )


class FxTraceResult(BaseModel):
    module: str
    type: str
    duration_s: float = Field(description="Length of the part traced.")
    most_reduction_db: float = Field(description="The most the module turns down (dB, <= 0).")
    most_reduction_at_s: float = Field(description="Where, from the start of the part traced.")
    step_s: float = Field(description="Seconds per value in the series.")
    reduction_db: list[float] = Field(
        description="What the module turns down per step (dB, <= 0): the most in the step."
    )
    level_db: list[float] = Field(
        description="The level the module reacts to per step (dB): the highest in the step. "
        "For the de-esser, the level above its frequency."
    )
    bands: list[FxTraceBand] = Field(
        default_factory=list,
        description="The multiband compressor's bands; empty for other modules. For it, "
        "reduction_db is the most any band is turned down. The level it gives the whole result "
        "back at the end is not in either.",
    )


@command("fx_trace", FxTraceParams, FxTraceResult)
def fx_trace(ctx: CommandContext, p: FxTraceParams) -> FxTraceResult:
    """How much a dynamics module in a chain turns the sound down over time (its gain
    reduction), measured from what it did to the sound."""
    import numpy as np

    from .fx import ffmpeg_filter, multiband
    from .fx.chain import RenderError, clamp_region, module_trace
    from .fx.region import resolve_region
    from .fx.store import FxStore

    ffmpeg_filter.configure(ctx.config.paths.ffmpeg)
    chain = load_chain(p.chain, files=not ctx.library_only)
    ids = [m.id for m in chain.modules]
    if p.module not in ids:
        raise CommandError("invalid_argument", f"The chain has no module {p.module!r}.")
    source, _ = _source_path(ctx, p.sound)
    audio, probe = _decode(ctx, source)
    sr = probe.sample_rate
    try:
        span = resolve_region(audio, sr, p.start, p.end, p.trim_silence, p.silence_threshold_db)
    except ValueError as exc:
        raise CommandError("invalid_argument", f"{Path(source).name}: {exc}") from exc
    chain = chain.model_copy(update={"region": span, "stop_after": p.module})
    store = FxStore(ctx.config.studio.fx_cache_mb * 1024 * 1024)
    try:
        result = module_trace(store, store.add_source(audio, sr), chain)
    except ValueError as exc:
        raise CommandError("invalid_argument", _one_line(exc)) from exc
    except RenderError as exc:
        raise CommandError("failed", f"{Path(source).name}: {exc}") from exc
    t = result.trace
    gain_db, level_db, min_at = t.gain_db, t.level_db, t.min_at
    bands_db = t.bands_db
    # An odd number of Reverse modules before it runs its input backwards: put the series and
    # the time back in the sound's own direction.
    before = chain.modules[: ids.index(p.module)]
    if sum(m.enabled and m.type == "reverse" for m in before) % 2 == 1:
        gain_db, level_db = gain_db[::-1], level_db[::-1]
        min_at = len(gain_db) - 1 - min_at
        bands_db = None if bands_db is None else bands_db[:, ::-1]
    hop_s = t.hop / sr
    per = max(1, round(p.step_ms / 1000 / hop_s), -(-len(gain_db) // MAX_TRACE_POINTS))
    n = -(-len(gain_db) // per)
    pad = n * per - len(gain_db)
    gains = np.pad(gain_db, (0, pad), constant_values=0.0).reshape(n, per).min(axis=1)
    levels = np.pad(level_db, (0, pad), constant_values=-180.0).reshape(n, per).max(axis=1)
    start, end = clamp_region(chain.region, int(audio.shape[1]))
    frames = end - start
    bands = []
    if bands_db is not None:
        for name, series in zip(multiband.BANDS, bands_db, strict=True):
            steps = np.pad(series, (0, pad), constant_values=0.0).reshape(n, per)
            furthest = steps[np.arange(n), np.abs(steps).argmax(axis=1)]
            bands.append(
                FxTraceBand(
                    band=name,
                    most_down_db=round(float(min(0.0, series.min(initial=0.0))), 2),
                    most_up_db=round(float(max(0.0, series.max(initial=0.0))), 2),
                    gain_db=[round(float(v), 2) for v in furthest],
                )
            )
    return FxTraceResult(
        module=p.module,
        type=result.module.spec.type,
        duration_s=round(frames / sr, 3),
        most_reduction_db=round(t.min_gain_db, 2),
        most_reduction_at_s=round(min_at * hop_s, 3),
        step_s=round(per * hop_s, 6),
        reduction_db=[round(float(v), 2) for v in gains],
        level_db=[round(float(v), 1) for v in levels],
        bands=bands,
    )


# --- index_files --------------------------------------------------------------------------------


class IndexFilesParams(BaseModel):
    paths: list[str] = Field(
        min_length=1,
        max_length=MAX_SOUNDS,
        description="Absolute paths of audio files inside library roots.",
    )


@command("index_files", IndexFilesParams, IndexFilesResult, server=True, writes=True)
def index_files(ctx: CommandContext, p: IndexFilesParams) -> IndexFilesResult:
    """Index specific files inside the library now, e.g. the outputs of `fx apply`."""
    from .indexer import index_single_file
    from .scan import compute_file_id, normalize_path, to_os_path

    rooted: list[tuple[str, str]] = []
    for path in p.paths:
        norm = normalize_path(path)
        root = _library_root(ctx, norm)
        if root is None:
            raise CommandError("invalid_argument", f"Not inside a library root: {path}")
        if not os.path.isfile(to_os_path(norm)):
            raise CommandError("not_found", f"File not found: {path}")
        rooted.append((norm, root))
    out: list[IndexedFile] = []
    with ctx.engine.model.lazy(ctx.store) as model:
        for norm, root in rooted:
            try:
                rec = index_single_file(
                    path=norm,
                    root=root,
                    config=ctx.config,
                    store=ctx.store,
                    embedder=model,
                    rebuild_fts=False,
                )
            except Exception as exc:  # noqa: BLE001 - reported per file, the rest go on
                out.append(
                    IndexedFile(
                        file_id=compute_file_id(norm), path=norm, status="error", error=str(exc)
                    )
                )
                continue
            out.append(
                IndexedFile(
                    file_id=rec.file_id, path=rec.path, status=rec.status, error=rec.error or None
                )
            )
    if any(f.status == "ok" for f in out):
        ctx.store.rebuild_fts_index()  # once for the batch, not per file
    return IndexFilesResult(count=len(out), files=out)
