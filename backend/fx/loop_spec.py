"""The Loop page's crossfade settings (ADR 0029, ADR 0041): what the Studio, the CLI and MCP pass
to the loop bake in `loop.py`. Kept apart from it so the CLI can describe its options without
importing the signal code."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

#: Where the crossfade's material comes from: before the start, after the end, or the loop's own
#: head; auto takes the first of those the sound has room for.
Placement = Literal["auto", "pre", "post", "head"]
#: How the crossfade's sides are weighed: adaptive, or one of the fixed gain curves.
LoopCurve = Literal["adaptive", "equal-power", "cosine", "linear"]


class LoopSpec(BaseModel):
    """How a loop's end blends into its start."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    fade_ms: float = Field(
        default=350,
        ge=0,
        le=600_000,
        description="Crossfade length (ms) across the loop's seam; at most the loop.",
    )
    curve: LoopCurve = Field(
        default="adaptive",
        description="Testing override, for comparing by ear; leave it out. adaptive brings the "
        "two sides into phase and blends each frequency band so the level holds; equal-power, "
        "cosine and linear use that one gain curve and move nothing.",
    )
    placement: Placement = Field(
        default="auto",
        description="pre: the end blends into the audio just before the start; post: the start "
        "blends in from the audio just after the end; head: only the loop itself (it comes out "
        "one crossfade shorter); auto: pre, else post, else head, whichever has room.",
    )


def describe_loop_spec() -> dict[str, Any]:
    """The settings' defaults, as GET /api/fx/modules serves them to the Studio, which has no
    use for the curve override."""
    return LoopSpec().model_dump(exclude={"curve"})
