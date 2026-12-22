"""Gain-reduction traces of the dynamics modules, measured from what they did (ADR 0029).

A trace compares a module's input with its output over short hops: how far the module turned
the sound down in each, and the input's level there. It is measured from the two stages the
render already produced, never by re-running the module's detector, so it is what the render
did by construction. The Multiband compressor is the exception: its bands overlap in the
output, so it reports the gains it applied (ADR 0042). Each dynamics module turns these
measurements into its own trace (`ModuleDef.trace` in ffmpeg_modules.py); the Studio draws it on
the module's card and over the waveform, and `fx_trace` reports it.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

from .dsp import Audio, js_round

F64 = npt.NDArray[np.float64]

#: Reported for "no level" and for a hop the module silences.
FLOOR_DB = -180.0
#: Samples quieter than this going in (about -100 dBFS) are too quiet to read a gain from; a
#: hop with none keeps the previous hop's gain.
MIN_INPUT = 1e-5
#: The window (ms) the RMS level is measured over, centred on each hop.
RMS_WINDOW_MS = 10.0


@dataclass(frozen=True)
class Trace:
    #: Samples per value.
    hop: int
    #: The input's level (dB) per hop.
    level_db: npt.NDArray[np.float32]
    #: What the module takes off (dB, <= 0) per hop.
    gain_db: npt.NDArray[np.float32]
    #: The most taken off anywhere (dB, <= 0), and where (hop index).
    min_gain_db: float
    min_at: int
    #: A module that works in bands: each band's gain (dB, either way) per hop, bands by hops
    #: (ADR 0042). `gain_db` is then the most any band is turned down.
    bands_db: npt.NDArray[np.float32] | None = None


def trace_hop(sample_rate: int) -> int:
    """One trace value per this many samples: about 1 ms."""
    return max(1, js_round(sample_rate / 1000))


def hop_count(frames: int, hop: int) -> int:
    return -(-frames // hop)


def gain_per_hop(out: F64, inp: F64, hop: int) -> F64:
    """The lowest |out| / |inp| per hop (linear), over every channel and every sample loud
    enough going in (MIN_INPUT); NaN for a hop with none (see `hold`). For a module that
    multiplies its input by a gain, that is the gain itself."""
    frames = inp.shape[-1]
    n = hop_count(frames, hop)
    readable = np.abs(inp) >= MIN_INPUT
    with np.errstate(divide="ignore", invalid="ignore"):
        ratio = np.where(readable, np.abs(out) / np.where(readable, np.abs(inp), 1.0), np.inf)
    padded = np.full(n * hop, np.inf)
    padded[:frames] = ratio.min(axis=0) if frames else padded[:0]
    mins: F64 = padded.reshape(n, hop).min(axis=1)
    mins[~np.isfinite(mins)] = np.nan
    return mins


def peak_gain_per_hop(out: F64, inp: F64, hop: int) -> F64:
    """The output's peak over the input's peak per hop (linear), over every channel; NaN for a
    hop whose input peak is under MIN_INPUT (see `hold`). For a waveshaper such as the Clipper,
    which bends samples instead of multiplying them by a gain, that is how much it took off the
    hop's peak: a per-sample ratio would read noise at the zero crossings around a clip."""
    frames = inp.shape[-1]
    n = hop_count(frames, hop)

    def peaks(a: F64) -> F64:
        padded = np.zeros(n * hop)
        padded[:frames] = np.abs(a).max(axis=0) if frames else padded[:0]
        m: F64 = padded.reshape(n, hop).max(axis=1)
        return m

    pin = peaks(inp)
    with np.errstate(divide="ignore", invalid="ignore"):
        ratio: F64 = np.where(pin >= MIN_INPUT, peaks(out) / np.maximum(pin, MIN_INPUT), np.nan)
    return ratio


def hold(values: F64) -> F64:
    """`values` with each NaN (a hop with nothing to measure) taking the previous hop's value,
    and 1 (no change) before the first measured hop."""
    n = len(values)
    idx = np.where(np.isnan(values), -1, np.arange(n))
    np.maximum.accumulate(idx, out=idx)
    held: F64 = np.where(idx >= 0, values[np.maximum(idx, 0)], 1.0)
    return held


def to_db(linear: F64) -> npt.NDArray[np.float32]:
    """Linear amplitude to dB, FLOOR_DB at or near zero."""
    with np.errstate(divide="ignore"):
        db = 20.0 * np.log10(np.maximum(linear, 1e-9))
    return np.maximum(db, FLOOR_DB).astype(np.float32)


def averaged_abs(x: Audio) -> F64:
    """The channels' absolute values averaged: the level a linked detector reads."""
    out: F64 = np.abs(np.asarray(x, dtype=np.float64)).mean(axis=0)
    return out


def peak_level_db(a: F64, hop: int) -> npt.NDArray[np.float32]:
    """The highest value of `a` (one channel, >= 0) per hop, in dB."""
    n = hop_count(len(a), hop)
    padded = np.zeros(n * hop)
    padded[: len(a)] = a
    return to_db(padded.reshape(n, hop).max(axis=1))


def rms_level_db(a: F64, hop: int, sample_rate: int) -> npt.NDArray[np.float32]:
    """The RMS of `a` (one channel) over RMS_WINDOW_MS centred on each hop, in dB."""
    n = hop_count(len(a), hop)
    if n == 0:
        return np.zeros(0, dtype=np.float32)
    half = max(1, js_round(RMS_WINDOW_MS / 1000 * sample_rate / 2))
    csum = np.concatenate(([0.0], np.cumsum(np.square(a))))
    centres = np.minimum(np.arange(n) * hop + hop // 2, len(a) - 1)
    lo = np.maximum(centres - half, 0)
    hi = np.minimum(centres + half + 1, len(a))
    mean_sq = (csum[hi] - csum[lo]) / np.maximum(hi - lo, 1)
    return to_db(np.sqrt(np.maximum(mean_sq, 0.0)))


def finish(hop: int, level_db: npt.NDArray[np.float32], gain: F64) -> Trace:
    """A trace from per-hop levels and gains (linear, clamped to at most 1)."""
    gain_db = np.minimum(to_db(np.minimum(gain, 1.0)), 0.0).astype(np.float32)
    if len(gain_db) == 0:
        return Trace(hop, level_db, gain_db, 0.0, 0)
    at = int(np.argmin(gain_db))
    return Trace(hop, level_db, gain_db, min(0.0, float(gain_db[at])), at)


def time_varying_one_pole(x: F64, a: F64, b: F64) -> F64:
    """y[n] = a[n] * y[n - 1] + b[n] * x[n] from y[-1] = 0, vectorised per block: within a block
    y = P * (y0 + cumsum(b * x / P)) with P the running product of `a` (every `a` > 0). Blocks
    are as long as P stays well inside float64's range (within about 1e+-280)."""
    y = np.empty_like(x)
    if len(x) == 0:
        return y
    # `a` may pass 1 (the de-esser's split on input above full scale): size the blocks by the
    # largest step of the running product either way.
    with np.errstate(divide="ignore", invalid="ignore"):
        spread = float(np.max(np.abs(np.log10(a))))
    block = (
        4096 if not math.isfinite(spread) or spread <= 0.0 else int(min(4096, max(1, 280 / spread)))
    )
    y0 = 0.0
    for s in range(0, len(x), block):
        p = np.cumprod(a[s : s + block])
        y[s : s + block] = p * (y0 + np.cumsum(b[s : s + block] * x[s : s + block] / p))
        y0 = float(y[min(s + block, len(x)) - 1])
    return y
