"""The module contract (ADR 0011): what every effects module declares.

A module is a type, a version, a pydantic parameter model and a `process` function. The
parameter model's JSON schema (ranges, defaults, plus `unit` / `scale` extras) is what the
client builds its controls from. Bump `version` when a module's parameters or sound change,
and add a migration from the previous version. The registry itself is `modules.MODULES`.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from . import dsp

if TYPE_CHECKING:
    from .traces import Trace

ModuleInfo = dict[str, float]

#: The module picker's categories, in the order it shows them. Every module names
#: one; add a category here when none fits, and the picker needs no change.
CATEGORIES: tuple[str, ...] = ("Level", "Dynamics", "Tone", "Shape", "Cleanup", "Creative")


@dataclass(frozen=True)
class Processed:
    audio: dsp.Audio
    #: Values for display, e.g. the clip threshold; JSON numbers only.
    info: ModuleInfo = field(default_factory=dict)
    #: Frames by which the processed sound lags its input. The Mix stage delays the dry
    #: sound by this much so the two line up (ADR 0031); a module whose output is aligned
    #: with its input leaves it at 0.
    latency_frames: int = 0
    #: The fixed gain (dB) the module adds on top of what it removes, such as a compressor's
    #: makeup or a limiter's drive. The browser takes it back out of the delta so the delta is
    #: only what the module removes (ADR 0034); a module without a gain stage leaves it at 0.
    delta_gain_db: float = 0.0


class Params(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


def num_field(
    default: float,
    ge: float,
    le: float,
    title: str,
    unit: str = "",
    scale: Literal["linear", "log", "quad"] = "linear",
    step: float | None = None,
    quick_values: list[float] | None = None,
    tip: str = "",
    shown_when: dict[str, Any] | None = None,
) -> Any:
    extra: dict[str, Any] = {"unit": unit, "scale": scale}
    if shown_when:
        # The control only shows while these other parameters have these values (a control
        # that does nothing in the current state is hidden, not greyed out).
        extra["shown_when"] = shown_when
    if step is not None:
        extra["step"] = step
    if quick_values:
        # Common values offered as buttons beside the control (one parameter; a module's
        # presets, which set all of them, are ModuleDef.presets).
        extra["quick_values"] = quick_values
    return Field(
        default=default, ge=ge, le=le, title=title, description=tip or None, json_schema_extra=extra
    )


class MixParams(Params):
    """The parameters every module with `ModuleDef.mix` carries. The chain runner, not the
    module, applies both: it blends the processed sound with the dry one (ADR 0031), then
    raises or lowers that blend by the output gain (ADR 0045). Subclass this instead of
    declaring a mix or an output gain of a module's own; a gain inside the module (makeup,
    drive) is a different thing and stays with the module."""

    mix_pct: float = num_field(
        100.0,
        0.0,
        100.0,
        "Mix",
        "%",
        step=1,
        tip="How much of the processed sound you hear against the sound going in. 100% is"
        " fully processed; lower values blend the unprocessed sound back in.",
    )
    output_gain_db: float = num_field(
        0.0,
        -24.0,
        24.0,
        "Gain",
        "dB",
        step=0.5,
        tip="Raises or lowers what comes out of this module, after the Mix. A Limiter's ceiling"
        " and a Clipper's threshold apply before it.",
    )


@dataclass(frozen=True)
class Preset:
    """A named starting point for a module: a menu entry on its card that sets every
    parameter. `params` may be partial; whatever it leaves out takes the parameter's default,
    so a preset sounds the same whatever the module held before."""

    name: str
    params: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ModuleDef:
    kind: str
    version: int
    label: str
    description: str
    params: type[Params]
    process: Callable[[dsp.Audio, int, Any], Processed]
    #: One of CATEGORIES: where the module picker files it.
    category: str
    changes_length: bool = False
    #: The Studio can play the difference between this module's input and output (what it
    #: removes or adds). Only for modules where that difference means something on its own;
    #: not for level, length, order or pitch changes, whose difference is the whole sound.
    delta: bool = False
    #: A Mix control blends the processed sound with the dry one after this module, an output
    #: gain follows it (ADR 0045), and the render reports the level change the two leave
    #: (ADR 0031). Its parameter model must subclass MixParams. Only for processors, where a blend is a different sound and the level change
    #: is a side effect the controls don't state; not for level, fade, order or pitch modules.
    mix: bool = False
    #: migrations[v] turns version-v params into version v+1 params.
    migrations: dict[int, Callable[[dict[str, Any]], dict[str, Any]]] = field(default_factory=dict)
    #: Named settings offered in the card's Presets menu, in menu order (ADR 0022). Only for
    #: modules with enough interacting controls that a starting point saves real work.
    presets: tuple[Preset, ...] = ()
    #: Dynamics modules: their gain-reduction trace, measured from the module's input and output
    #: (fx/traces.py, ADR 0029): (input, output, sample rate, params) -> Trace.
    trace: Callable[[dsp.Audio, dsp.Audio, int, Any], Trace] | None = None
    #: Static data a live indicator in the Studio reads (ADR 0029 decision 5), served with the
    #: registry so the browser keeps no copy of it. JSON values only.
    tables: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.category not in CATEGORIES:
            raise ValueError(f"{self.kind}: unknown category {self.category!r}")
        if self.mix != issubclass(self.params, MixParams):
            raise ValueError(f"{self.kind}: mix=True if and only if its params subclass MixParams")
        names = [p.name for p in self.presets]
        if len(set(names)) != len(names):
            raise ValueError(f"{self.kind}: duplicate preset names")
        for preset in self.presets:
            # A preset outside the current ranges fails at import, not when someone picks it.
            self.params.model_validate(preset.params)

    def preset_params(self, preset: Preset) -> dict[str, Any]:
        """Every parameter of `preset`, defaults filled in, as JSON values."""
        return self.params.model_validate(preset.params).model_dump(mode="json")

    def parse_params(self, version: int, raw: dict[str, Any]) -> Params:
        if version > self.version or version < 1:
            raise ValueError(f"{self.kind}: unsupported version {version}")
        data = dict(raw)
        for v in range(version, self.version):
            migrate = self.migrations.get(v)
            if migrate is None:
                raise ValueError(f"{self.kind}: no migration from version {v}")
            data = migrate(data)
        return self.params.model_validate(data)

    def describe(self) -> dict[str, Any]:
        return {
            "type": self.kind,
            "version": self.version,
            "label": self.label,
            "description": self.description,
            "category": self.category,
            "changes_length": self.changes_length,
            "delta": self.delta,
            "trace": self.trace is not None,
            "tables": self.tables,
            "mix": self.mix,
            "params": self.params.model_json_schema(),
            "presets": [{"name": p.name, "params": self.preset_params(p)} for p in self.presets],
        }
