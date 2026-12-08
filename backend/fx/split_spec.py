"""The Split settings (ADR 0009, ADR 0029): what the Studio, the CLI and MCP pass to the pause
finder in `split.py`. Kept apart from it so the CLI can describe its options without importing
the signal code."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class SplitSpec(BaseModel):
    """Where a long recording is cut into pieces: at its pauses."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    threshold_db: float = Field(
        default=-45, ge=-80, le=-20, description="Quieter than this (dBFS) counts as silence."
    )
    min_pause_ms: float = Field(
        default=600,
        ge=100,
        le=3000,
        description="A silence must last this long (ms) to become a cut; set it longer than "
        "the short pauses inside a line.",
    )
    padding_ms: float = Field(
        default=150,
        ge=0,
        le=1000,
        description="Pause kept before and after each piece (ms), never more than half the "
        "pause.",
    )
    min_piece_ms: float = Field(
        default=400,
        ge=0,
        le=5000,
        description="Pieces shorter than this (ms) merge into the neighbour across the shorter "
        "pause.",
    )
    fade: bool = Field(
        default=False,
        description="Fade each piece in and out at its cut edges, so a cut never clicks.",
    )
    fade_ms: float = Field(
        default=10,
        ge=1,
        le=500,
        description="Length (ms) of the fade at each cut edge, when fade is on.",
    )


def describe_split_spec() -> dict[str, dict[str, Any]]:
    """Each setting's default and range, as GET /api/fx/modules serves them to the Studio."""
    out: dict[str, dict[str, Any]] = {}
    for name, field in SplitSpec.model_fields.items():
        bounds: dict[str, Any] = {}
        for m in field.metadata:
            for key, attr in (("min", "ge"), ("max", "le")):
                if getattr(m, attr, None) is not None:
                    bounds[key] = getattr(m, attr)
        out[name] = {"default": field.default, **bounds}
    return out
