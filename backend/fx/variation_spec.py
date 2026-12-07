"""The Variations spec (ADR 0029): what the Studio, the CLI and MCP pass to the generator in
`variations.py`. Kept apart from it so the CLI can describe its options without importing the
signal code."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

MAX_TAKES = 12


class VariationSpec(BaseModel):
    """How the takes of a batch differ from the source and from each other."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    mode: Literal["foley", "melodic"] = Field(
        default="foley",
        description="foley: free pitch and movement. melodic: stays in key (detunes at low "
        "pitch settings, snaps to scale steps at high ones).",
    )
    count: int = Field(default=6, ge=1, le=MAX_TAKES, description="Takes in a batch.")
    pitch_shift: float = Field(
        default=35, ge=0, le=100, description="Spread of each take's overall pitch (%)."
    )
    drift_amount: float = Field(
        default=25, ge=0, le=100, description="Pitch bending over time within a take (%)."
    )
    volume_amount: float = Field(
        default=20, ge=0, le=100, description="Loudness contour and hit strength spread (%)."
    )
    control_points: int = Field(
        default=5, ge=2, le=16, description="Bends in the drift and volume curves."
    )
    link_pitch_and_volume: bool = Field(
        default=True, description="The volume follows the pitch drift (louder when higher)."
    )
    tone_spread: float = Field(
        default=35, ge=0, le=100, description="Tone (brightness, body, resonance) spread (%)."
    )
    protect_start_pct: float = Field(
        default=15, ge=0, le=50, description="Share of the start kept free of drift and swell (%)."
    )
    protect_end_pct: float = Field(
        default=10, ge=0, le=50, description="Share of the end kept free of drift and swell (%)."
    )
    length_spread_pct: float = Field(
        default=8, ge=0, le=25, description="Length spread, pitch unchanged (%); 0 keeps it."
    )
    preserve_formants: bool = Field(
        default=True, description="Counter the tone shift that a pitch shift brings."
    )
    attack_snap: float = Field(
        default=35, ge=0, le=100, description="Spread of the first ~30 ms's snap (%)."
    )
