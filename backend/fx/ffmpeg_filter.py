"""Run audio through an ffmpeg filter graph (ADR 0016).

Modules built on ffmpeg's audio filters hand the audio and a filter graph to `run_filter`,
which pipes it through the ffmpeg that `[paths] ffmpeg` resolves to (ADR 0012) as raw float32
and reads the result back. The graph is built by the module from validated numbers and enum
choices only, so nothing a user typed reaches the command line.

Length is a contract: the result is trimmed or padded with silence to the input's length, so
a filter that adds or drops samples at the end cannot change it. Filters that delay the
signal must compensate inside the graph (each module's tests check that a click stays put).
"""

from __future__ import annotations

import logging
import subprocess

import numpy as np

from ..ffmpeg import AUTO, resolve_ffmpeg
from .dsp import Audio

#: Seconds a filter run may take before it is stopped; far above any real render.
TIMEOUT_S = 600.0

_configured = AUTO

log = logging.getLogger(__name__)


class FilterError(RuntimeError):
    """The filter run failed; the render reports it and nothing falls back. The message is
    for users (it names no tool); ffmpeg's own output goes to the log."""


def configure(ffmpeg: str) -> None:
    """Use this `[paths] ffmpeg` value for every filter run in this process. The API router
    calls it at start; any other entry point that renders chains (a CLI) must call it too, or
    runs use the bundled build."""
    global _configured
    _configured = ffmpeg or AUTO


def _layout(channels: int) -> str:
    if channels == 1:
        return "mono"
    if channels == 2:
        return "stereo"
    # Upper-case C: N channels in no particular speaker order. Lower-case "Nc" asks for the
    # standard layout of that size, which most counts above 8 do not have.
    return f"{channels}C"


def run_filter(audio: Audio, sample_rate: int, graph: str) -> Audio:
    """`audio` (channels, frames) through the filter graph `graph`, at the same rate, channel
    count and length. Raises FilterError when ffmpeg fails."""
    channels, frames = audio.shape
    if frames == 0:
        return audio.copy()
    try:
        exe = resolve_ffmpeg(_configured)
    except RuntimeError as exc:  # imageio-ffmpeg finds no bundled build
        log.error("no ffmpeg executable for filter runs: %s", exc)
        raise FilterError("the effect could not run") from exc
    cmd = [
        exe,
        "-nostdin",
        "-hide_banner",
        "-v",
        "error",
        "-f",
        "f32le",
        "-ar",
        str(sample_rate),
        "-ch_layout",
        _layout(channels),
        "-i",
        "pipe:0",
        "-af",
        graph,
        "-f",
        "f32le",
        "-c:a",
        "pcm_f32le",
        "-ar",
        str(sample_rate),
        "-ac",
        str(channels),
        "pipe:1",
    ]
    data = np.ascontiguousarray(audio.T, dtype="<f4").tobytes()
    try:
        # run() feeds stdin and drains stdout and stderr together (communicate), so a render
        # larger than the pipe buffers cannot deadlock.
        proc = subprocess.run(cmd, input=data, capture_output=True, timeout=TIMEOUT_S, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        log.error("ffmpeg filter run failed to start or timed out: %s (graph %s)", exc, graph)
        raise FilterError("the effect could not run") from exc
    if proc.returncode != 0:
        detail = proc.stderr.decode("utf-8", errors="replace").strip()
        log.error("ffmpeg filter run exited %d: %s (graph %s)", proc.returncode, detail, graph)
        raise FilterError("the effect could not process the sound")

    frame_bytes = 4 * channels
    usable = (len(proc.stdout) // frame_bytes) * frame_bytes
    if usable == 0:
        log.error("ffmpeg filter run returned no audio (graph %s)", graph)
        raise FilterError("the effect returned no audio")
    out = np.frombuffer(proc.stdout[:usable], dtype="<f4").reshape(-1, channels).T
    got = out.shape[1]
    result = np.zeros((channels, frames), dtype=np.float32)
    result[:, : min(got, frames)] = out[:, :frames]
    if not np.all(np.isfinite(result)):
        raise FilterError("the effect returned invalid samples")
    return result
