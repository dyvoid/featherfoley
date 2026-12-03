"""The module contract (ADR 0011): what every effects module declares.

A module is a type, a version, a pydantic parameter model and a `process` function. The
parameter model's JSON schema (ranges, defaults, plus `unit` / `scale` extras) is what the
client builds its controls from. Bump `version` when a module's parameters or sound change,
and add a migration from the previous version. The registry itself is `modules.MODULES`.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from . import dsp

ModuleInfo = dict[str, float]

#: The module picker's categories, in the order it shows them. Every module names
#: one; add a category here when none fits, and the picker needs no change.
CATEGORIES: tuple[str, ...] = ("Level", "Dynamics", "Tone", "Shape", "Cleanup", "Creative")


@dataclass(frozen=True)
class Processed:
    audio: dsp.Audio
    #: Values for display, e.g. the clip threshold; JSON numbers only.
    info: ModuleInfo = field(default_factory=dict)


class Params(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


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
        # Common values offered as buttons beside the control (this one parameter).
        extra["quick_values"] = quick_values
    return Field(
        default=default, ge=ge, le=le, title=title, description=tip or None, json_schema_extra=extra
    )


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
    #: migrations[v] turns version-v params into version v+1 params.
    migrations: dict[int, Callable[[dict[str, Any]], dict[str, Any]]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.category not in CATEGORIES:
            raise ValueError(f"{self.kind}: unknown category {self.category!r}")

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
            "params": self.params.model_json_schema(),
        }
