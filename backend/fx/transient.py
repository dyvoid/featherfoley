"""The Transient shaper: raise or lower a sound's attack and its sustain apart, keeping its length.

Written in numpy/scipy (ADR 0011 item 10): no stock filter separates the two. One level curve
is taken from all channels together, so the stereo image holds. Three smoothed copies of it
follow the sound at different speeds:

- the attack is where a fast copy runs ahead of a slower one (the level is rising faster than
  `attack_ms` follows), so it is found on any sound whatever its level;
- the sustain is where a slow copy (`sustain_ms`) stays above the fast one (the level is
  falling, and the slow copy still remembers it).

How far each pair is apart, in dB, sets how much of the Attack or Sustain gain applies: nothing
within `DEAD_ZONE_DB` (the level of noise and other steady texture wanders that much, and
would otherwise pump), then up to the full amount `FULL_AMOUNT_DB` past it. A sound is taken to
start from silence, so a hit right at its start (a tightly trimmed one-shot) is an attack too.
The gain curve is read slightly ahead (`LOOKAHEAD_MS`), so the first moments of a hit are
shaped too; nothing is delayed.
"""

from __future__ import annotations

import math

import numpy as np
import numpy.typing as npt
from scipy.ndimage import maximum_filter1d
from scipy.signal import lfilter, lfilter_zi

from . import dsp

#: The detector holds each peak this long (ms), so a low tone's own wave is not read as a
#: string of attacks. Lower it to catch hits closer together; tones below 1000 / this Hz start
#: to flutter.
HOLD_MS = 20.0
#: How fast the "fast" level copy follows (ms): the shortest attack the shaper can see.
FAST_MS = 2.0
#: dB a pair of level copies may differ by without any shaping: steady noise wanders about
#: this much. Lower it to shape subtler attacks, at the cost of pumping on noisy textures.
DEAD_ZONE_DB = 1.5
#: dB past the dead zone for the full Attack or Sustain gain to apply. Lower it to shape gentler
#: attacks and tails as much as sharp ones.
FULL_AMOUNT_DB = 6.0
#: Smoothing of the gain itself (ms), against clicks where it changes.
GAIN_SMOOTH_MS = 0.5
#: The gain is read this far ahead (ms), so the shaping starts with the hit, not after it.
LOOKAHEAD_MS = 1.0
#: Levels under this (dBFS) count as this level, so silence holds no attacks.
FLOOR_DB = -120.0

F64 = npt.NDArray[np.float64]


def _smooth(x: F64, ms: float, sample_rate: int, start: float = 0.0) -> F64:
    """A one-pole smoother with a time constant of `ms`, settled at `start` before the first
    frame."""
    a = math.exp(-1.0 / max(ms * 1e-3 * sample_rate, 1e-9))
    b, den = [1.0 - a], [1.0, -a]
    out, _ = lfilter(b, den, x, zi=lfilter_zi(b, den) * start)
    return np.asarray(out, dtype=np.float64)


def _db(x: F64) -> F64:
    return 20.0 * np.log10(np.maximum(x, 10.0 ** (FLOOR_DB / 20.0)))


def shaper_gain_db(
    audio: dsp.Audio,
    sample_rate: int,
    attack_db: float,
    sustain_db: float,
    attack_ms: float,
    sustain_ms: float,
) -> F64:
    """The gain (dB) the shaper applies at every frame, the same on all channels."""
    frames = audio.shape[1]
    level = np.max(np.abs(audio), axis=0).astype(np.float64)
    hold = max(1, int(round(HOLD_MS * 1e-3 * sample_rate)))
    if hold > 1:
        # Each frame takes the highest level of the `hold` frames up to it.
        level = maximum_filter1d(level, size=hold, origin=(hold - 1) // 2, mode="nearest")
    fast = _db(_smooth(level, FAST_MS, sample_rate))
    rising = fast - _db(_smooth(level, attack_ms, sample_rate)) - DEAD_ZONE_DB
    rising = np.clip(rising, 0.0, FULL_AMOUNT_DB)
    falling = _db(_smooth(level, sustain_ms, sample_rate)) - fast - DEAD_ZONE_DB
    falling = np.clip(falling, 0.0, FULL_AMOUNT_DB)
    gain = (attack_db * rising + sustain_db * falling) / FULL_AMOUNT_DB
    gain = _smooth(gain, GAIN_SMOOTH_MS, sample_rate, float(gain[0]))
    ahead = min(frames, int(round(LOOKAHEAD_MS * 1e-3 * sample_rate)))
    if ahead > 0:
        gain = np.concatenate([gain[ahead:], np.full(ahead, gain[-1])])
    return gain


def shape(
    audio: dsp.Audio,
    sample_rate: int,
    attack_db: float,
    sustain_db: float,
    attack_ms: float,
    sustain_ms: float,
) -> dsp.Audio:
    """`audio` with its attack and sustain raised or lowered by these many dB."""
    if audio.shape[1] == 0 or (attack_db == 0.0 and sustain_db == 0.0):
        return audio.copy()
    gain = shaper_gain_db(audio, sample_rate, attack_db, sustain_db, attack_ms, sustain_ms)
    factor = np.power(10.0, gain / 20.0).astype(np.float32)
    del gain
    return audio * factor
