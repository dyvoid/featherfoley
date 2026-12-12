"""The Variations spec (ADR 0035): what the Studio, the CLI and MCP pass to the generator in
`variations.py`. Kept apart from it so the CLI can describe its options without importing the
signal code. Every spread is a ± range: the batch places its takes evenly inside it."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

MAX_TAKES = 12


class VariationSpec(BaseModel):
    """How the takes of a batch differ from the source and from each other."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    count: int = Field(default=6, ge=1, le=MAX_TAKES, description="Takes in a batch.")
    pitch_style: Literal["natural", "fixed_length"] = Field(
        default="natural",
        description="natural: pitch and length move together, as with a lighter or heavier "
        "object. fixed_length: every take keeps the source's length; only the body is stretched.",
    )
    pitch_cents: float = Field(
        default=100, ge=0, le=1200, description="Pitch spread, ± cents (100 is a semitone)."
    )
    snap_to_notes: bool = Field(
        default=False,
        description="Every take lands on a whole semitone from the source, so a tonal sound "
        "stays on notes; the pitch spread is then rounded down to whole semitones.",
    )
    movement_cents: float = Field(
        default=0, ge=0, le=300, description="Slow pitch drift over the body, ± cents."
    )
    level_db: float = Field(default=1.5, ge=0, le=6, description="Level spread, ± dB.")
    tone_db: float = Field(
        default=2, ge=0, le=9, description="Bright/dark tilt spread, ± dB; leans with the level."
    )
    attack_db: float = Field(
        default=2, ge=0, le=9, description="Level of the hit against the body, ± dB."
    )
    timing_ms: float = Field(
        default=2, ge=0, le=10, description="The body moved against the hit, ± ms."
    )
    tail_pct: float = Field(
        default=50,
        ge=0,
        le=100,
        description="How far each take's tail gets its own fine structure, so overlapping tails "
        "do not comb against each other (%).",
    )
