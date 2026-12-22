"""Multiband compressor: three bands, each evened out both ways, for dense, loud-sounding results.

The sound is split at two crossover frequencies into a low, a mid and a high band. Each band is
compressed downward (what rises above its own typical level is turned down) and upward (what
falls well below it is turned up), then the bands are added back together. Both directions
work from the band's own loudness, so the module behaves the same on a quiet sound as on a
loud one and nothing needs a threshold. On a short sound this fills the gaps between hits and
evens out the hits themselves.

Split: each band edge is a zero-phase 2nd-order Butterworth low-pass run forwards and backwards,
and the upper band is what is left of the sound after it. The bands therefore add back to the
input exactly, with no phase shift and no delay at the crossovers, and a band left alone
returns the sound unchanged.

Level and gain: one level curve per band is taken from all channels together (the image holds),
the RMS over a short window at about 1 ms steps. The attack and release smooth it. The
gain follows from it in dB and is read as a smooth curve between the steps. Nothing is delayed
and the length is kept.
"""

from __future__ import annotations

import numpy as np
import numpy.typing as npt
from scipy.signal import butter, sosfiltfilt

from . import dsp
from .traces import Trace, hop_count, rms_level_db, trace_hop

#: Levels more than this much (dB) above the band's own RMS are turned down. Lower it to
#: compress more of the louder parts.
DOWN_START_DB = 3.0
#: Levels more than this much (dB) below the band's own RMS are turned up. Raise it (towards 0)
#: to lift more of the quieter parts, which brings up more of the noise floor too.
UP_START_DB = 12.0
#: Compression ratio (n:1) both ways at full Amount and Depth.
RATIO = 4.0
#: The most any band is turned up (dB); more would only raise noise.
MAX_UP_DB = 18.0
#: The most any band is turned down (dB).
MAX_DOWN_DB = 24.0
#: The bands' names, low to high, as the Studio and `fx_trace` report them.
BANDS = ("low", "mid", "high")
#: The mid band is at least this wide (upper edge over lower edge): 2 is an octave. Narrower, it
#: holds next to nothing and its handles in the Studio have no room.
MIN_SPLIT_RATIO = 2.0
#: Levels under this (dBFS) count as silence: they are neither turned up nor read as the band's
#: loudness, so a gap of digital silence stays silent.
SILENCE_DB = -80.0

F64 = npt.NDArray[np.float64]


def split(audio: dsp.Audio, sample_rate: int, low_hz: float, high_hz: float) -> list[F64]:
    """The low, mid and high bands (float64), which add up to the input. The upper split is kept
    MIN_SPLIT_RATIO above the lower one."""
    x = np.asarray(audio, dtype=np.float64)
    nyquist = sample_rate / 2.0
    edges = [
        min(low_hz, 0.98 * nyquist),
        min(max(high_hz, MIN_SPLIT_RATIO * low_hz), 0.98 * nyquist),
    ]
    rest = x
    bands: list[F64] = []
    for hz in edges:
        sos = butter(2, hz / nyquist, btype="low", output="sos")
        # filtfilt needs room for its edge handling: a very short sound is passed whole.
        if rest.shape[1] > 24:
            low = sosfiltfilt(sos, rest, axis=1)
        else:
            low = rest.copy()
        bands.append(low)
        rest = rest - low
    bands.append(rest)
    return bands


def _band_gain_db(band: F64, sample_rate: int, attack_ms: float, release_ms: float) -> F64:
    """The gain (dB) per 1 ms hop for one band at full Amount, before Amount and Depth."""
    hop = trace_hop(sample_rate)
    frames = band.shape[1]
    n = hop_count(frames, hop)
    if n == 0:
        return np.zeros(0)
    linked = np.sqrt(np.mean(np.square(band), axis=0))
    level = rms_level_db(linked, hop, sample_rate).astype(np.float64)
    audible = level > SILENCE_DB
    if not audible.any():
        return np.zeros(n)
    # The band's own loudness over the parts that are not silence.
    ref = float(
        10.0 * np.log10(np.mean(np.square(linked)[np.repeat(audible, hop)[:frames]]) + 1e-18)
    )
    # Attack and release smooth the level, in dB at hop rate: it follows a rise with the attack
    # and a fall with the release (a loop over hops, about a thousand per second of sound).
    a_att = float(np.exp(-hop / (max(attack_ms, 0.01) * 1e-3 * sample_rate)))
    a_rel = float(np.exp(-hop / (max(release_ms, 0.01) * 1e-3 * sample_rate)))
    env = np.empty(n)
    prev = level[0]
    for i in range(n):
        x = level[i]
        a = a_att if x > prev else a_rel
        prev = a * prev + (1.0 - a) * x
        env[i] = prev
    over = np.maximum(env - (ref + DOWN_START_DB), 0.0)
    under = np.maximum((ref - UP_START_DB) - env, 0.0)
    down = -np.minimum(over * (1.0 - 1.0 / RATIO), MAX_DOWN_DB)
    up = np.minimum(under * (1.0 - 1.0 / RATIO), MAX_UP_DB)
    # Silence stays silent: no upward gain where there is nothing to lift.
    up = np.where(env > SILENCE_DB, up, 0.0)
    return down + up


def band_gains_db(
    bands: list[F64],
    sample_rate: int,
    amounts_pct: tuple[float, float, float],
    depth_pct: float,
    attack_ms: float,
    release_ms: float,
) -> list[F64]:
    """The gain (dB, either way) each band gets per 1 ms hop. `compress` applies these and the
    trace reports them, so the two cannot differ."""
    return [
        amount / 100.0 * depth_pct / 100.0 * _band_gain_db(band, sample_rate, attack_ms, release_ms)
        for band, amount in zip(bands, amounts_pct, strict=True)
    ]


def trace(
    audio: dsp.Audio,
    sample_rate: int,
    low_hz: float,
    high_hz: float,
    amounts_pct: tuple[float, float, float],
    depth_pct: float,
    attack_ms: float,
    release_ms: float,
) -> Trace:
    """What `compress` does to `audio` per hop: every band's gain, and as the overall reduction
    the most any band is turned down (ADR 0042)."""
    hop = trace_hop(sample_rate)
    linked = np.sqrt(np.mean(np.square(np.asarray(audio, dtype=np.float64)), axis=0))
    level = rms_level_db(linked, hop, sample_rate)
    gains = band_gains_db(
        split(audio, sample_rate, low_hz, high_hz),
        sample_rate,
        amounts_pct,
        depth_pct,
        attack_ms,
        release_ms,
    )
    bands_db = np.stack(gains).astype(np.float32)
    down = np.minimum(bands_db.min(axis=0), 0.0).astype(np.float32)
    at = int(np.argmin(down)) if len(down) else 0
    return Trace(hop, level, down, float(down[at]) if len(down) else 0.0, at, bands_db)


def compress(
    audio: dsp.Audio,
    sample_rate: int,
    low_hz: float,
    high_hz: float,
    amounts_pct: tuple[float, float, float],
    depth_pct: float,
    attack_ms: float,
    release_ms: float,
) -> dsp.Audio:
    frames = audio.shape[1]
    if frames == 0 or depth_pct <= 0.0 or max(amounts_pct) <= 0.0:
        return np.ascontiguousarray(audio, dtype=np.float32)
    hop = trace_hop(sample_rate)
    bands = split(audio, sample_rate, low_hz, high_hz)
    # The hop-rate gain sits at the centre of its hop; read between the steps for a smooth curve.
    centres = np.arange(hop_count(frames, hop)) * hop + hop / 2.0
    at = np.arange(frames, dtype=np.float64)
    out = np.zeros_like(bands[0])
    gains = band_gains_db(bands, sample_rate, amounts_pct, depth_pct, attack_ms, release_ms)
    for band, gain_db in zip(bands, gains, strict=True):
        if np.any(gain_db != 0.0):
            gain = np.power(10.0, np.interp(at, centres, gain_db) / 20.0)
            out += band * gain[np.newaxis, :]
        else:
            out += band
    return np.ascontiguousarray(out, dtype=np.float32)
