"""Multiband compressor: three bands, each pulled towards one level, for dense, loud results.

The sound is split at two crossover frequencies into a low, a mid and a high band. Every band is
pulled towards the same level: what is above it is turned down hard, what is below it is turned
up, each by its own amount per band. That level follows from the loudness of the whole sound, so
the module does the same to a quiet file as to a loud one and nothing needs a threshold. One
level for all three is what makes it work on a steady sound too: a band is measured against the
others, not against itself. The bands are then added back together, and the whole result gets the peak
level of the input again: denser, so usually louder, a band without amounts included.

Split: each band edge is a zero-phase 2nd-order Butterworth low-pass run forwards and backwards,
and the upper band is what is left of the sound after it. The bands therefore add back to the
input exactly, with no phase shift and no delay at the crossovers, and a band left alone
returns the sound unchanged.

Level and gain: one level curve per band is taken from all channels together (the image holds),
the RMS over a short window at about 1 ms steps. The turning down follows it with the attack and
release. The turning up lets go a few ms before a rise, whatever the attack: the lift from the
quiet part before a hit would otherwise land on the hit itself. The gain is read as a smooth
curve between the steps. Nothing is delayed and the length is kept.
"""

from __future__ import annotations

import numpy as np
import numpy.typing as npt
from scipy.ndimage import maximum_filter1d
from scipy.signal import butter, sosfiltfilt

from . import dsp
from .traces import Trace, hop_count, rms_level_db, trace_hop

#: The level every band is pulled towards (dB from the whole sound's RMS). Lower it to turn down
#: more and lift less.
TARGET_DB = -10.0
#: Levels this close around the target (dB from edge to edge) are left alone. Narrow it for a
#: denser, flatter result.
DEAD_ZONE_DB = 6.0
#: Compression ratio (n:1) above the zone at a full Down amount.
DOWN_RATIO = 20.0
#: Compression ratio (n:1) below the zone at a full Up amount. Raising it lifts more noise too.
UP_RATIO = 4.0
#: The most any band is turned up (dB); more would only raise noise.
MAX_UP_DB = 24.0
#: The most any band is turned down (dB).
MAX_DOWN_DB = 24.0
#: How long (ms) before a rise in level the lift lets go.
UP_LOOKAHEAD_MS = 5.0
#: The bands' names, low to high, as the Studio and `fx_trace` report them.
BANDS = ("low", "mid", "high")
#: The mid band is at least this wide (upper edge over lower edge): 2 is an octave. Narrower, it
#: holds next to nothing and its handles in the Studio have no room.
MIN_SPLIT_RATIO = 2.0
#: Levels under this (dBFS) count as silence: they are neither turned up nor read as the
#: sound's loudness, so a gap of digital silence stays silent.
SILENCE_DB = -80.0
#: The lift comes in over this many dB above silence.
LIFT_FADE_DB = 12.0

F64 = npt.NDArray[np.float64]
#: Per band, low to high: how much (%) it is turned up and turned down.
Amounts = tuple[tuple[float, float], tuple[float, float], tuple[float, float]]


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


def _linked(audio: F64) -> F64:
    """One curve for all channels: their RMS per sample."""
    return np.asarray(np.sqrt(np.mean(np.square(audio), axis=0)))


def _loudness_db(audio: F64, sample_rate: int) -> float | None:
    """The sound's RMS (dBFS) over the parts that are not silence, or None if it is all silence."""
    hop = trace_hop(sample_rate)
    linked = _linked(audio)
    audible = rms_level_db(linked, hop, sample_rate) > SILENCE_DB
    if not audible.any():
        return None
    heard = np.square(linked)[np.repeat(audible, hop)[: len(linked)]]
    return float(10.0 * np.log10(np.mean(heard) + 1e-18))


def _follow(level: F64, attack: float, release: float) -> F64:
    """`level` smoothed: it follows a rise with the attack and a fall with the release (one-pole
    coefficients per hop; a loop over hops, about a thousand per second of sound)."""
    env = np.empty(len(level))
    prev = float(level[0])
    for i, x in enumerate(level.tolist()):
        a = attack if x > prev else release
        prev = a * prev + (1.0 - a) * x
        env[i] = prev
    return env


def _band_gain_db(
    band: F64,
    sample_rate: int,
    target_db: float,
    up: float,
    down: float,
    attack_ms: float,
    release_ms: float,
) -> F64:
    """The gain (dB) per 1 ms hop for one band, pulled towards `target_db`: `up` and `down` (0 to
    1) are how much of each direction it gets."""
    hop = trace_hop(sample_rate)
    level = rms_level_db(_linked(band), hop, sample_rate).astype(np.float64)
    attack, release = (
        float(np.exp(-hop / (max(ms, 0.01) * 1e-3 * sample_rate))) for ms in (attack_ms, release_ms)
    )
    gain = np.zeros(len(level))
    if down > 0.0:
        over = np.maximum(_follow(level, attack, release) - (target_db + DEAD_ZONE_DB / 2.0), 0.0)
        gain -= down * np.minimum(over * (1.0 - 1.0 / DOWN_RATIO), MAX_DOWN_DB)
    if up > 0.0:
        ahead = max(1, round(UP_LOOKAHEAD_MS * 1e-3 * sample_rate / hop))
        rises = maximum_filter1d(level, 2 * ahead + 1, mode="nearest")
        around = _follow(rises, 0.0, release)
        under = np.maximum((target_db - DEAD_ZONE_DB / 2.0) - around, 0.0)
        lift = np.minimum(under * (1.0 - 1.0 / UP_RATIO), MAX_UP_DB)
        # Silence stays silent. The lift fades out towards it: a switch would cut off a tail.
        gain += up * lift * np.clip((around - SILENCE_DB) / LIFT_FADE_DB, 0.0, 1.0)
    return gain


def band_gains_db(
    audio: dsp.Audio,
    bands: list[F64],
    sample_rate: int,
    amounts_pct: Amounts,
    depth_pct: float,
    attack_ms: float,
    release_ms: float,
) -> list[F64]:
    """The gain (dB, either way) each of `audio`'s bands gets per 1 ms hop. `compress` applies
    these and the trace reports them, so the two cannot differ."""
    loudness = _loudness_db(np.asarray(audio, dtype=np.float64), sample_rate)
    if loudness is None:
        return [np.zeros(hop_count(audio.shape[1], trace_hop(sample_rate))) for _ in bands]
    return [
        _band_gain_db(
            band,
            sample_rate,
            loudness + TARGET_DB,
            up / 100.0 * depth_pct / 100.0,
            down / 100.0 * depth_pct / 100.0,
            attack_ms,
            release_ms,
        )
        for band, (up, down) in zip(bands, amounts_pct, strict=True)
    ]


def trace(
    audio: dsp.Audio,
    sample_rate: int,
    low_hz: float,
    high_hz: float,
    amounts_pct: Amounts,
    depth_pct: float,
    attack_ms: float,
    release_ms: float,
) -> Trace:
    """What `compress` does to `audio` per hop: every band's gain, and as the overall reduction
    the most any band is turned down (ADR 0042). The level brought back afterwards is the same
    for all bands and not in it."""
    hop = trace_hop(sample_rate)
    level = rms_level_db(_linked(np.asarray(audio, dtype=np.float64)), hop, sample_rate)
    gains = band_gains_db(
        audio,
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
    amounts_pct: Amounts,
    depth_pct: float,
    attack_ms: float,
    release_ms: float,
) -> tuple[dsp.Audio, float]:
    """The compressed sound, and the gain (dB) that gave all of it the input's peak level."""
    frames = audio.shape[1]
    if frames == 0 or depth_pct <= 0.0 or not any(map(any, amounts_pct)):
        return np.ascontiguousarray(audio, dtype=np.float32), 0.0
    hop = trace_hop(sample_rate)
    bands = split(audio, sample_rate, low_hz, high_hz)
    # The hop-rate gain sits at the centre of its hop; read between the steps for a smooth curve.
    centres = np.arange(hop_count(frames, hop)) * hop + hop / 2.0
    at = np.arange(frames, dtype=np.float64)
    out = np.zeros_like(bands[0])
    gains = band_gains_db(audio, bands, sample_rate, amounts_pct, depth_pct, attack_ms, release_ms)
    for band, gain_db in zip(bands, gains, strict=True):
        if np.any(gain_db != 0.0):
            gain = np.power(10.0, np.interp(at, centres, gain_db) / 20.0)
            out += band * gain[np.newaxis, :]
        else:
            out += band
    # Pulled down to one level the sound is quieter: give it the peak level it came in with.
    peak, wanted = float(np.max(np.abs(out))), float(np.max(np.abs(audio)))
    if peak <= 0.0 or wanted <= 0.0:
        return np.ascontiguousarray(out, dtype=np.float32), 0.0
    level = wanted / peak
    return np.ascontiguousarray(out * level, dtype=np.float32), float(20.0 * np.log10(level))
