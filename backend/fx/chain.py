"""Chain specification and rendering (ADR 0011).

A chain is data: the source region plus an ordered list of modules. Rendering applies the
region, then each enabled module in order. Every stage's output is cached under a key that
hashes everything upstream of it, so a change to module k renders k to the end only.
"""

from __future__ import annotations

import hashlib
import json
import math
import time
from dataclasses import dataclass
from typing import Any, Literal

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from . import dsp
from .dsp import Audio
from .ffmpeg_filter import FilterError
from .moduledef import MixParams
from .modules import MODULES, ModuleDef, ModuleInfo, Params
from .store import FxStore, Source
from .traces import Trace

MAX_MODULES = 64
#: The shortest region rendered, as the client chain did (it never trims below 4 samples).
MIN_REGION = 4
#: The output fader's range: the top of the master scale, and the floor that means silence
#: (the fader's -inf; JSON cannot carry an infinity). The Studio reads them from the registry.
OUTPUT_GAIN_MAX_DB = 6.0
OUTPUT_GAIN_SILENT_DB = -90.0

#: The output's channel switch (ADR 0039): keep the channels, or fold them to one.
MonoMode = Literal["off", "mix", "left", "right"]
#: What each mode is called in the Studio and what its help says; the registry serves this.
MONO_MODES: dict[str, tuple[str, str]] = {
    "off": ("Stereo", "Keep the sound's channels."),
    "mix": ("Mono", "Mix the channels into one."),
    "left": ("Left", "Keep only the left channel, as mono."),
    "right": ("Right", "Keep only the right channel, as mono."),
}
#: A mono mix this much quieter than its channels (dB, on their mean power) is flagged: content
#: out of phase between the channels cancels. Unrelated channels lose 3 dB, identical ones none,
#: so the flag starts where the channels work against each other. Raise it to flag less.
MONO_CANCEL_WARN_DB = 4.5


def output_gain_factor(db: float) -> float:
    """The linear factor for the output fader; exactly 0 at the silent floor."""
    return 0.0 if db <= OUTPUT_GAIN_SILENT_DB else dsp.db_to_factor(db)


class ModuleSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    id: str = Field(min_length=1, max_length=64)
    type: str
    version: int = Field(ge=1)
    enabled: bool = True
    params: dict[str, Any] = Field(default_factory=dict)

    @field_validator("type")
    @classmethod
    def _known_type(cls, v: str) -> str:
        if v not in MODULES:
            raise ValueError(f"unknown module type {v!r}")
        return v


class ChainSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    version: Literal[1] = 1
    #: [start, end) in source frames; None renders the whole source.
    region: tuple[int, int] | None = None
    modules: list[ModuleSpec] = Field(default_factory=list, max_length=MAX_MODULES)
    #: Level after every module: the chain's output fader. At or below OUTPUT_GAIN_SILENT_DB
    #: the output is silence (the fader's -inf); the top is the master range's +6 dB.
    output_gain_db: float = Field(default=0.0, ge=OUTPUT_GAIN_SILENT_DB, le=OUTPUT_GAIN_MAX_DB)
    #: Render only through this module (its output, for the Studio's module view): the modules
    #: after it and the output fader are left out. A bypassed module's output is its input.
    stop_after: str | None = None
    #: Fold the output to one channel, after the fader: the channels mixed, or one of them.
    #: Not a module, so no module sees the channel count change (ADR 0039).
    mono: MonoMode = Field(
        default="off",
        description="Fold the output to mono: mix (both channels), left or right; off keeps "
        "the channels. Applied after the output gain.",
    )

    @model_validator(mode="after")
    def _unique_ids(self) -> ChainSpec:
        ids = [m.id for m in self.modules]
        if len(ids) != len(set(ids)):
            raise ValueError("module ids must be unique")
        if self.stop_after is not None and self.stop_after not in ids:
            raise ValueError(f"stop_after: no module {self.stop_after!r}")
        return self


class RenderError(Exception):
    """A module failed while rendering; the message names the module and is meant for users."""


class Superseded(Exception):
    """A newer render for the same source started; this one stopped early."""


@dataclass(frozen=True)
class PreparedModule:
    spec: ModuleSpec
    definition: ModuleDef
    params: Params


def prepare(chain: ChainSpec) -> list[PreparedModule]:
    """Validate (and migrate) every enabled module's parameters. Raises ValueError."""
    out: list[PreparedModule] = []
    modules = chain.modules
    if chain.stop_after is not None:
        last = next(i for i, m in enumerate(modules) if m.id == chain.stop_after)
        modules = modules[: last + 1]
    for m in modules:
        if not m.enabled:
            continue
        d = MODULES[m.type]
        try:
            params = d.parse_params(m.version, m.params)
        except ValueError as exc:
            raise ValueError(f"module {m.id!r} ({m.type}): {exc}") from exc
        out.append(PreparedModule(m, d, params))
    return out


def clamp_region(region: tuple[int, int] | None, frames: int) -> tuple[int, int]:
    if region is None or frames <= MIN_REGION:
        return 0, frames
    start = max(0, min(region[0], frames - MIN_REGION))
    end = max(start + MIN_REGION, min(region[1], frames))
    return start, end


def _key(*parts: str) -> str:
    return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()


def stage_keys(source: Source, region: tuple[int, int], mods: list[PreparedModule]) -> list[str]:
    """keys[0] is the region of the source, keys[i] the output of the i-th enabled module."""
    keys = [_key("source", source.id, str(region[0]), str(region[1]))]
    for m in mods:
        params = json.dumps(m.params.model_dump(mode="json"), sort_keys=True)
        keys.append(_key(keys[-1], m.definition.kind, str(m.definition.version), params))
    return keys


def run_module(m: PreparedModule, audio: Audio, sample_rate: int) -> tuple[Audio, ModuleInfo]:
    """One module's stage: the module, its Mix (ADR 0031), its output gain (ADR 0045), and what its card shows (the
    peak going in and coming out, the level change, and the module's own values). A module with
    a delta also reports the gain its delta takes back out (`delta_gain_db`, ADR 0034)."""
    try:
        result = m.definition.process(audio, sample_rate, m.params)
    except FilterError as exc:
        raise RenderError(f"{m.definition.label}: {exc}") from exc
    out = result.audio
    if isinstance(m.params, MixParams):
        out = dsp.mix_dry_wet(audio, out, m.params.mix_pct / 100.0, result.latency_frames)
        if m.params.output_gain_db != 0.0:
            out = dsp.scale(out, dsp.db_to_factor(m.params.output_gain_db))
    if not np.all(np.isfinite(out)):
        raise RenderError(f"{m.definition.label}: audio level overflowed")
    info: ModuleInfo = {"in_peak": dsp.peak_of(audio), "out_peak": dsp.peak_of(out)}
    if isinstance(m.params, MixParams):
        change = dsp.level_change_db(audio, out, sample_rate)
        if change is not None and math.isfinite(change):
            info["level_change_db"] = change
    if m.definition.delta:
        info["delta_gain_db"] = result.delta_gain_db
    return out, {**info, **result.info}


@dataclass(frozen=True)
class RenderResult:
    audio: Audio
    sample_rate: int
    info: dict[str, ModuleInfo]
    render_ms: float
    #: Enabled modules rendered by this request (the rest came from the cache).
    rendered_modules: int
    #: What the output stage reports: with a mono mix, `mono_loss_db` (the mix's level against
    #: its channels') and `mono_cancels` (1 when that loss flags cancellation, else 0).
    output_info: dict[str, float] | None = None

    @property
    def warnings(self) -> list[str]:
        """What a user should hear about before keeping the result."""
        if self.output_info and self.output_info.get("mono_cancels"):
            loss = self.output_info["mono_loss_db"]
            return [f"Mono mix: out-of-phase content cancels ({loss:.1f} dB)."]
        return []


def mono_loss_db(audio: Audio, mixed: Audio) -> float:
    """How much quieter the mono mix is than its channels (dB on mean power, <= about 0)."""
    power = float(np.mean(np.square(audio, dtype=np.float64)))
    if power <= 1e-20:
        return 0.0
    mixed_power = float(np.mean(np.square(mixed, dtype=np.float64)))
    return 10.0 * math.log10(max(mixed_power / power, 1e-12))


def fold_to_mono(audio: Audio, mode: MonoMode) -> tuple[Audio, dict[str, float] | None]:
    """The output folded to one channel, and with a mix, how much it lost to cancellation.
    A one-channel sound is returned as it is."""
    if mode == "off" or audio.shape[0] < 2:
        return audio, None
    if mode == "left":
        return np.ascontiguousarray(audio[:1]), None
    if mode == "right":
        return np.ascontiguousarray(audio[1:2]), None
    mixed = np.mean(audio, axis=0, keepdims=True, dtype=np.float64).astype(np.float32)
    loss = mono_loss_db(audio, mixed)
    return mixed, {"mono_loss_db": loss, "mono_cancels": float(loss <= -MONO_CANCEL_WARN_DB)}


def render(
    store: FxStore,
    source: Source,
    chain: ChainSpec,
    generation: int | None = None,
) -> RenderResult:
    """Render `chain` over `source`. With `generation`, stop with `Superseded` between modules
    once a newer render of the same source has started."""
    t0 = time.perf_counter()
    store.get_source(source.id)  # a render is a use: keep the source recent in the LRU
    mods = prepare(chain)
    region = clamp_region(chain.region, source.audio.shape[1])
    keys = stage_keys(source, region, mods)

    start = len(mods)
    cached = store.get_stage(keys[start])
    while cached is None and start > 0:
        start -= 1
        cached = store.get_stage(keys[start])

    if cached is not None and len(cached.infos) == start:
        audio = cached.audio
        infos: list[ModuleInfo] = list(cached.infos)
    else:
        start = 0
        audio = source.audio[:, region[0] : region[1]]
        infos = []

    for i in range(start, len(mods)):
        if generation is not None and not store.is_current(source.id, generation):
            raise Superseded()
        m = mods[i]
        out, module_info = run_module(m, audio, source.sample_rate)
        infos.append(module_info)
        audio = out
        store.put_stage(keys[i + 1], audio, tuple(infos), source.id)

    info = {mods[i].spec.id: infos[i] for i in range(len(mods))}

    if chain.stop_after is None:
        factor = output_gain_factor(chain.output_gain_db)
        if dsp.applied_factor(factor) != 1.0:
            audio = dsp.scale(audio, factor)
            if not np.all(np.isfinite(audio)):
                raise RenderError("Output: audio level overflowed")
        audio, output_info = fold_to_mono(audio, chain.mono)
    else:
        output_info = None

    return RenderResult(
        audio=audio,
        sample_rate=source.sample_rate,
        info=info,
        render_ms=(time.perf_counter() - t0) * 1000.0,
        rendered_modules=len(mods) - start,
        output_info=output_info,
    )


@dataclass(frozen=True)
class ModuleTrace:
    module: PreparedModule
    trace: Trace
    sample_rate: int


def module_trace(store: FxStore, source: Source, chain: ChainSpec) -> ModuleTrace:
    """The gain-reduction trace of the module `chain.stop_after` names, measured from its input
    and output stages (both usually in the cache after the Studio's module view). Raises
    ValueError when that module is off or has no trace."""
    target = chain.stop_after
    if target is None:
        raise ValueError("stop_after must name the module to trace")
    spec = next(m for m in chain.modules if m.id == target)
    definition = MODULES[spec.type]
    if definition.trace is None:
        raise ValueError(f"{definition.label} has no gain-reduction trace")
    if not spec.enabled:
        raise ValueError(f"module {target!r} is off")
    # The module alone: its output before the Mix and the output gain (ADR 0031, 0045), so the
    # trace shows what the module does whatever comes after it.
    wet = chain.model_copy(
        update={
            "modules": [
                (
                    m.model_copy(
                        update={"params": {**m.params, "mix_pct": 100.0, "output_gain_db": 0.0}}
                    )
                    if m.id == target and definition.mix
                    else m
                )
                for m in chain.modules
            ]
        }
    )
    out = render(store, source, wet)
    # With the module bypassed, the output through it is its input: the same stage keys as
    # everything before it, so this is a cache hit.
    bypassed = chain.model_copy(
        update={
            "modules": [
                m.model_copy(update={"enabled": False}) if m.id == target else m
                for m in chain.modules
            ]
        }
    )
    inp = render(store, source, bypassed)
    prepared = next(m for m in prepare(wet) if m.spec.id == target)
    trace = definition.trace(inp.audio, out.audio, source.sample_rate, prepared.params)
    return ModuleTrace(prepared, trace, source.sample_rate)
