"""Ring modulator: the sound multiplied by a sine tone, for metallic, robotic or bell-like timbres.

Every frequency f in the sound comes out as the two frequencies carrier - f and carrier + f, so
the harmonic relations are replaced by sums and differences. A low carrier throbs and roughens,
a carrier around the pitch of the sound turns it metallic, a high one gives glassy, bell-like
partials. The tone starts at zero phase on the first frame and the sound is multiplied
frame for frame, so the length and the timing are kept. A sine never exceeds full scale, so the
output never passes the input's peak.
"""

from __future__ import annotations

import numpy as np

from . import dsp

#: Highest carrier as a share of the sample rate; a tone at or past half the rate would fold back.
MAX_CARRIER_SHARE = 0.49


def modulate(audio: dsp.Audio, sample_rate: int, freq_hz: float) -> dsp.Audio:
    frames = audio.shape[1]
    if frames == 0:
        return np.ascontiguousarray(audio, dtype=np.float32)
    freq = min(freq_hz, MAX_CARRIER_SHARE * sample_rate)
    # float64 phase: float32 loses the low bits within seconds at audio rates.
    phase = (2.0 * np.pi * freq / sample_rate) * np.arange(frames, dtype=np.float64)
    carrier = np.sin(phase).astype(np.float32)
    del phase
    return np.ascontiguousarray(audio * carrier[np.newaxis, :], dtype=np.float32)
