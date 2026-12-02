"""Which ffmpeg runs (ADR 0012).

ffmpeg comes with the Python environment (imageio-ffmpeg ships a static build per platform), so
`uv sync` is all a user installs. `[paths] ffmpeg` still overrides it: set it to an executable
path, or a name to look up on PATH. "auto" (the default) means the bundled build, so every
machine decodes and encodes with the same ffmpeg.
"""

from __future__ import annotations

import logging
import shutil
from functools import lru_cache
from pathlib import Path

import imageio_ffmpeg

AUTO = "auto"

log = logging.getLogger(__name__)


def bundled_ffmpeg() -> str:
    """The ffmpeg executable that ships with imageio-ffmpeg."""
    return imageio_ffmpeg.get_ffmpeg_exe()


def find_executable(configured: str) -> str | None:
    """`configured` as an existing file, or found on PATH; None for "auto", empty or missing."""
    if not configured or configured == AUTO:
        return None
    if Path(configured).is_file():
        return configured
    return shutil.which(configured)


@lru_cache(maxsize=8)
def resolve_ffmpeg(configured: str = AUTO) -> str:
    """The executable to run for a `[paths] ffmpeg` value (cached per value)."""
    found = find_executable(configured)
    if found:
        return found
    if configured and configured != AUTO:
        log.warning("ffmpeg %r not found; using the bundled ffmpeg", configured)
    return bundled_ffmpeg()


@lru_cache(maxsize=8)
def resolve_ffprobe(configured: str = AUTO) -> str | None:
    """The ffprobe to run for a `[paths] ffprobe` value, or None for the in-process probe
    (imageio-ffmpeg ships no ffprobe; "auto" means the in-process probe)."""
    found = find_executable(configured)
    if not found and configured and configured != AUTO:
        log.warning("ffprobe %r not found; probing in-process", configured)
    return found
