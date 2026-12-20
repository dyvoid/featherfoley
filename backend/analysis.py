"""Measurements of a sound for the `analyze` command: levels, loudness, silence, stereo image,
spectrum, onsets, envelope and pitch.

One implementation for every front end (ADR 0029): the CLI and MCP call it through the command
layer, and a Studio loudness meter or spectral view would read the same numbers. Everything here
is a pure function of planar float32 audio, shaped (channels, frames), and its sample rate.

Long sounds are processed in blocks, so memory stays near the size of the decoded audio itself.
Tunables are the module constants below.
"""

from __future__ import annotations

import math
from collections.abc import Iterator
from dataclasses import dataclass

import numpy as np
import numpy.typing as npt
from scipy import signal
from scipy.ndimage import maximum_filter1d, uniform_filter1d

from .fx.region import SILENCE_THRESHOLD_DB

Audio = npt.NDArray[np.float32]
F64 = npt.NDArray[np.float64]

#: The level reported for silence, in dB: no measurement goes below it.
FLOOR_DB = -120.0
#: Samples processed per block when filtering or oversampling a long channel.
BLOCK_FRAMES = 1 << 20

#: A sample at or above this magnitude counts as full scale (1 LSB of 16-bit below 1.0).
CLIP_LEVEL = 1.0 - 1.0 / 32768.0
#: Full-scale samples in a row needed to count as clipping: one sample at full scale is a
#: normalized peak, a run of them is a flattened waveform.
CLIP_RUN = 3

#: True peak oversampling: 4x below 96 kHz, as ITU-R BS.1770-4 asks.
TRUE_PEAK_MIN_RATE = 192000

#: Loudness (ITU-R BS.1770-4, EBU R 128): gating block hop, momentary and short-term windows.
LOUDNESS_HOP_S = 0.1
MOMENTARY_BLOCKS = 4
SHORT_TERM_BLOCKS = 30
ABSOLUTE_GATE_LUFS = -70.0
RELATIVE_GATE_LU = -10.0
#: Loudness range (EBU Tech 3342): relative gate and the percentiles it spans.
LRA_RELATIVE_GATE_LU = -20.0
LRA_LOW_PERCENTILE = 10.0
LRA_HIGH_PERCENTILE = 95.0

#: Leading and trailing silence: quieter than this (dBFS, any channel). The Trim silence level.
SILENCE_DB = SILENCE_THRESHOLD_DB
#: Noise floor: RMS windows of this length; the floor is this percentile of the non-silent ones.
NOISE_WINDOW_S = 0.05
NOISE_PERCENTILE = 10.0
#: Windows quieter than this are digital silence and say nothing about the noise floor.
DIGITAL_SILENCE_DB = -140.0

#: Spectrum: FFT size at 48 kHz (scaled with the rate), and the bands reported.
SPECTRUM_FFT_48K = 4096
BANDS: tuple[tuple[str, float, float], ...] = (
    ("infrasonic", 0.0, 20.0),
    ("sub", 20.0, 60.0),
    ("bass", 60.0, 250.0),
    ("low_mid", 250.0, 500.0),
    ("mid", 500.0, 2000.0),
    ("high_mid", 2000.0, 4000.0),
    ("presence", 4000.0, 6000.0),
    ("brilliance", 6000.0, 20000.0),
    ("air", 20000.0, math.inf),
)
#: Spectral rolloff: the frequency below which this share of the energy lies.
ROLLOFF_SHARE = 0.85

#: Onsets (spectral flux): FFT size at 48 kHz, peak-picking window, threshold above the local
#: mean as a share of the strongest flux, smallest gap between two onsets, and how many are listed.
ONSET_FFT_48K = 2048
ONSET_PEAK_WINDOW_S = 0.03
ONSET_MEAN_WINDOW_S = 0.1
ONSET_DELTA = 0.07
ONSET_MIN_GAP_S = 0.05
#: Frames quieter than this (windowed RMS, dBFS) start no onset: noise in a quiet tail.
ONSET_MIN_LEVEL_DB = -60.0
MAX_ONSETS = 200

#: Pitch (YIN): frame length at 48 kHz, search range, the dip that counts as periodic, the most
#: frames examined (spread over the sound), and the share of voiced frames needed to report one.
PITCH_FRAME_48K = 2048
PITCH_MIN_HZ = 50.0
PITCH_MAX_HZ = 2000.0
PITCH_THRESHOLD = 0.15
MAX_PITCH_FRAMES = 2000
MIN_PITCHED_SHARE = 0.2

#: Envelope: the level curve is the RMS (all channels) over a centred window this long, read every
#: hop. A shorter window resolves faster attacks but ripples on low tones; the hop is the precision
#: of every envelope time.
ENVELOPE_WINDOW_S = 0.005
ENVELOPE_HOP_S = 0.001
#: Attack: from this share of the peak level to that one (amplitude, not dB).
ATTACK_LOW_SHARE = 0.1
ATTACK_HIGH_SHARE = 0.9
#: Tail: the level counts as died away once it stays this far below the peak.
TAIL_DROP_DB = 30.0

NOTE_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")


def _db(power_or_amp: float, power: bool = False) -> float:
    """dB of an amplitude (or a power), never below `FLOOR_DB`."""
    if not math.isfinite(power_or_amp) or power_or_amp <= 0.0:
        return FLOOR_DB
    val = (10.0 if power else 20.0) * math.log10(power_or_amp)
    return max(FLOOR_DB, val)


def _scaled(size_48k: int, sr: int) -> int:
    """A power-of-two FFT or frame size covering the same time at `sr` as `size_48k` at 48 kHz."""
    return 1 << max(6, round(math.log2(size_48k * sr / 48000)))


def _mono(audio: Audio) -> npt.NDArray[np.float32]:
    return audio.mean(axis=0, dtype=np.float32) if audio.shape[0] > 1 else audio[0]


# --- Levels -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Levels:
    peak_dbfs: float
    true_peak_dbtp: float
    rms_dbfs: float
    crest_factor_db: float
    dc_offset_percent: float
    clipped_samples: int


def _true_peak(channel: npt.NDArray[np.float32], sr: int) -> float:
    """The highest magnitude of the channel reconstructed between its samples."""
    factor = 4 if sr < 96000 else 2 if sr < TRUE_PEAK_MIN_RATE else 1
    peak = float(np.max(np.abs(channel))) if channel.size else 0.0
    if factor == 1 or channel.size == 0:
        return peak
    pad = 64  # input samples of context on each side of a block, past the filter's reach
    n = channel.shape[0]
    for start in range(0, n, BLOCK_FRAMES):
        lo, hi = max(0, start - pad), min(n, start + BLOCK_FRAMES + pad)
        up = signal.resample_poly(channel[lo:hi].astype(np.float64), factor, 1)
        keep = up[(start - lo) * factor : (start - lo + min(BLOCK_FRAMES, n - start)) * factor]
        if keep.size:
            peak = max(peak, float(np.max(np.abs(keep))))
    return peak


def _clipped(channel: npt.NDArray[np.float32]) -> int:
    """Samples in runs of at least `CLIP_RUN` at full scale."""
    full = np.abs(channel) >= CLIP_LEVEL
    if not full.any():
        return 0
    edges = np.diff(np.concatenate(([0], full.view(np.int8), [0])))
    starts, ends = np.flatnonzero(edges == 1), np.flatnonzero(edges == -1)
    runs = ends - starts
    return int(runs[runs >= CLIP_RUN].sum())


def levels(audio: Audio, sr: int) -> Levels:
    peak = float(np.max(np.abs(audio))) if audio.size else 0.0
    power = float(np.mean(np.square(audio, dtype=np.float64))) if audio.size else 0.0
    true_peak = max((_true_peak(ch, sr) for ch in audio), default=0.0)
    dc = max((abs(float(np.mean(ch, dtype=np.float64))) for ch in audio), default=0.0)
    peak_db, rms_db = _db(peak), _db(power, power=True)
    return Levels(
        peak_dbfs=round(peak_db, 2),
        true_peak_dbtp=round(_db(true_peak), 2),
        rms_dbfs=round(rms_db, 2),
        crest_factor_db=round(peak_db - rms_db, 2) if power > 0 else 0.0,
        dc_offset_percent=round(dc * 100.0, 3),
        clipped_samples=sum(_clipped(ch) for ch in audio),
    )


@dataclass(frozen=True)
class Peaks:
    peak_dbfs: float
    true_peak_dbtp: float
    clipped_samples: int


def peaks(audio: Audio, sr: int) -> Peaks:
    """Sample peak, true peak and clipped samples: what a render reports about its output."""
    peak = float(np.max(np.abs(audio))) if audio.size else 0.0
    true_peak = max((_true_peak(ch, sr) for ch in audio), default=0.0)
    return Peaks(
        peak_dbfs=round(_db(peak), 2),
        true_peak_dbtp=round(_db(true_peak), 2),
        clipped_samples=sum(_clipped(ch) for ch in audio),
    )


def level_warnings(peak_dbfs: float, true_peak_dbtp: float, clipped: int) -> list[str]:
    """What a sound's levels say is wrong with it, for `analyze` and the render commands."""
    out: list[str] = []
    if peak_dbfs > 0.0:
        out.append(
            f"Peak {peak_dbfs:+.2f} dBFS is above full scale: it clips in any file but 32-bit "
            "float. Lower the level (Gain, Normalize or a Limiter)."
        )
    elif true_peak_dbtp > 0.0:
        out.append(
            f"True peak {true_peak_dbtp:+.2f} dBTP is above full scale: it may clip on playback "
            "or in MP3, Ogg and Opus. Leave about 1 dB of headroom."
        )
    if clipped and peak_dbfs <= 0.0:
        out.append(f"{clipped} samples are clipped: runs of samples flattened at full scale.")
    return out


# --- Loudness -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Loudness:
    integrated_lufs: float | None
    momentary_max_lufs: float | None
    short_term_max_lufs: float | None
    loudness_range_lu: float | None


def _k_weighting(sr: int) -> F64:
    """The BS.1770 K-weighting (high shelf, then high pass) as second-order sections for `sr`."""
    f0, gain_db, q = 1681.974450955533, 3.999843853973347, 0.7071752369554196
    k = math.tan(math.pi * f0 / sr)
    vh = 10.0 ** (gain_db / 20.0)
    vb = vh**0.4996667741545416
    a0 = 1.0 + k / q + k * k
    shelf = [
        (vh + vb * k / q + k * k) / a0,
        2.0 * (k * k - vh) / a0,
        (vh - vb * k / q + k * k) / a0,
        1.0,
        2.0 * (k * k - 1.0) / a0,
        (1.0 - k / q + k * k) / a0,
    ]
    f0, q = 38.13547087602444, 0.5003270373238773
    k = math.tan(math.pi * f0 / sr)
    a0 = 1.0 + k / q + k * k
    highpass = [1.0, -2.0, 1.0, 1.0, 2.0 * (k * k - 1.0) / a0, (1.0 - k / q + k * k) / a0]
    return np.array([shelf, highpass], dtype=np.float64)


def _channel_weights(channels: int) -> list[float]:
    """BS.1770 channel weights: surrounds count 1.41, the LFE of 5.1 not at all."""
    if channels == 6:
        return [1.0, 1.0, 1.0, 0.0, 1.41, 1.41]
    return [1.0] * channels


def _block_powers(audio: Audio, sr: int) -> tuple[F64, float]:
    """Weighted K-filtered power summed per `LOUDNESS_HOP_S` block (the blocks' sums of squares,
    channels weighted), and the mean weighted power of the whole sound."""
    sos = _k_weighting(sr)
    hop = max(1, round(sr * LOUDNESS_HOP_S))
    frames = int(audio.shape[1])
    n_blocks = frames // hop
    sums = np.zeros(n_blocks, dtype=np.float64)
    total = 0.0
    for weight, ch in zip(_channel_weights(audio.shape[0]), audio, strict=True):
        if weight == 0.0:
            continue
        zi = np.zeros((sos.shape[0], 2), dtype=np.float64)
        squares = np.empty(frames, dtype=np.float64)
        for start in range(0, frames, BLOCK_FRAMES):
            y, zi = signal.sosfilt(sos, ch[start : start + BLOCK_FRAMES].astype(np.float64), zi=zi)
            squares[start : start + y.shape[0]] = y * y
        total += weight * float(squares.sum())
        if n_blocks:
            sums += weight * squares[: n_blocks * hop].reshape(n_blocks, hop).sum(axis=1)
    return sums, (total / frames if frames else 0.0)


def _lufs(power: float) -> float:
    return -0.691 + 10.0 * math.log10(power) if power > 0 else -math.inf


def _windows(sums: F64, blocks: int, hop: int) -> F64:
    """Mean power of every window of `blocks` consecutive hop blocks."""
    if sums.shape[0] < blocks:
        return np.zeros(0, dtype=np.float64)
    c = np.concatenate(([0.0], np.cumsum(sums)))
    return (c[blocks:] - c[:-blocks]) / (blocks * hop)


def _loudness_of(powers: F64) -> F64:
    with np.errstate(divide="ignore"):
        return -0.691 + 10.0 * np.log10(powers)


def _gated_mean(powers: F64, relative_lu: float) -> float | None:
    """BS.1770 gating: drop blocks below the absolute gate, then below `relative_lu` under the
    mean of the rest; the mean power of what is left."""
    kept = powers[_loudness_of(powers) > ABSOLUTE_GATE_LUFS]
    if kept.size == 0:
        return None
    gate = _lufs(float(kept.mean())) + relative_lu
    kept = kept[_loudness_of(kept) > gate]
    return float(kept.mean()) if kept.size else None


def _rounded_lufs(power: float | None) -> float | None:
    if power is None:
        return None
    val = _lufs(power)
    return round(val, 2) if val > ABSOLUTE_GATE_LUFS else None


def _integrated_power(momentary: F64, whole: float) -> float | None:
    """The gated mean power over the momentary windows; a sound shorter than one window is
    measured whole, ungated."""
    return _gated_mean(momentary, RELATIVE_GATE_LU) if momentary.size else whole


def integrated_lufs(audio: Audio, sr: int) -> float | None:
    """Integrated loudness (BS.1770, gated), unrounded; None below the absolute gate. What
    Normalize's loudness mode aims at; `loudness` reports the same figure, rounded."""
    sums, whole = _block_powers(audio, sr)
    hop = max(1, round(sr * LOUDNESS_HOP_S))
    power = _integrated_power(_windows(sums, MOMENTARY_BLOCKS, hop), whole)
    if power is None:
        return None
    val = _lufs(power)
    return val if val > ABSOLUTE_GATE_LUFS else None


def loudness(audio: Audio, sr: int) -> Loudness:
    """Integrated, momentary-max and short-term-max loudness and the loudness range. A sound
    shorter than a window is measured whole for it; the range needs one short-term window."""
    sums, whole = _block_powers(audio, sr)
    hop = max(1, round(sr * LOUDNESS_HOP_S))
    momentary = _windows(sums, MOMENTARY_BLOCKS, hop)
    short_term = _windows(sums, SHORT_TERM_BLOCKS, hop)
    integrated = _integrated_power(momentary, whole)
    lra: float | None = None
    if short_term.size:
        kept = short_term[_loudness_of(short_term) > ABSOLUTE_GATE_LUFS]
        if kept.size:
            gate = _lufs(float(kept.mean())) + LRA_RELATIVE_GATE_LU
            kept = kept[_loudness_of(kept) > gate]
            if kept.size:
                low, high = np.percentile(
                    _loudness_of(kept), [LRA_LOW_PERCENTILE, LRA_HIGH_PERCENTILE]
                )
                lra = round(float(high - low), 2)
    return Loudness(
        integrated_lufs=_rounded_lufs(integrated),
        momentary_max_lufs=_rounded_lufs(float(np.max(momentary)) if momentary.size else whole),
        short_term_max_lufs=_rounded_lufs(float(np.max(short_term)) if short_term.size else whole),
        loudness_range_lu=lra,
    )


# --- Silence and noise floor --------------------------------------------------------------------


@dataclass(frozen=True)
class Silence:
    silent: bool
    leading_silence_s: float
    trailing_silence_s: float
    noise_floor_dbfs: float | None


def silence(audio: Audio, sr: int) -> Silence:
    frames = int(audio.shape[1])
    loud = np.flatnonzero((np.abs(audio) >= 10.0 ** (SILENCE_DB / 20.0)).any(axis=0))
    if loud.size == 0:
        lead = trail = frames / sr
    else:
        lead, trail = int(loud[0]) / sr, (frames - 1 - int(loud[-1])) / sr
    win = max(1, round(sr * NOISE_WINDOW_S))
    n = frames // win
    floor: float | None = None
    if n:
        sq = np.square(audio[:, : n * win], dtype=np.float64).reshape(audio.shape[0], n, win)
        powers = sq.mean(axis=(0, 2))
        live = powers[powers > 10.0 ** (DIGITAL_SILENCE_DB / 10.0)]
        if live.size:
            floor = round(_db(float(np.percentile(live, NOISE_PERCENTILE)), power=True), 2)
    return Silence(
        silent=loud.size == 0,
        leading_silence_s=round(lead, 4),
        trailing_silence_s=round(trail, 4),
        noise_floor_dbfs=floor,
    )


# --- Stereo -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Stereo:
    correlation: float | None
    balance_db: float
    mono_level_change_db: float
    identical_channels: bool


def stereo(audio: Audio) -> Stereo | None:
    """For two channels: how alike they are (correlation, -1 to 1), which side is louder, and
    how much level a mono fold-down loses. None for any other channel count."""
    if audio.shape[0] != 2:
        return None
    left, right = audio[0].astype(np.float64), audio[1].astype(np.float64)
    pl, pr = float(np.mean(left * left)), float(np.mean(right * right))
    lc, rc = left - left.mean(), right - right.mean()
    denom = math.sqrt(float(np.sum(lc * lc)) * float(np.sum(rc * rc)))
    corr = round(float(np.sum(lc * rc)) / denom, 4) if denom > 0 else None
    mono = 0.25 * float(np.mean((left + right) ** 2))
    both = 0.5 * (pl + pr)
    return Stereo(
        correlation=corr,
        balance_db=round(_db(pl, power=True) - _db(pr, power=True), 2),
        mono_level_change_db=round(_db(mono, power=True) - _db(both, power=True), 2),
        identical_channels=bool(np.array_equal(audio[0], audio[1])),
    )


# --- Spectrum -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Band:
    name: str
    low_hz: float
    high_hz: float
    level_db: float


@dataclass(frozen=True)
class Spectrum:
    centroid_hz: float | None
    rolloff_hz: float | None
    flatness: float | None
    bands: list[Band]


def _frames(mono: npt.NDArray[np.float32], size: int, hop: int) -> Iterator[F64]:
    """Hann-windowed frames of `mono` in blocks (rows): the frames that fit whole, or one
    zero-padded frame for a sound shorter than `size`."""
    n = mono.shape[0]
    count = 1 + (n - size) // hop if n >= size else 1
    padded = np.zeros(max(n, size), dtype=np.float32)
    padded[:n] = mono
    window = np.hanning(size)
    per_block = max(1, BLOCK_FRAMES // size)
    view = np.lib.stride_tricks.sliding_window_view(padded, size)[::hop]
    for i in range(0, count, per_block):
        yield view[i : i + per_block].astype(np.float64) * window


def _power_spectrum(audio: Audio, sr: int) -> tuple[F64, F64]:
    """The mean power spectrum over the sound, summed over channels, and its frequencies."""
    size = _scaled(SPECTRUM_FFT_48K, sr)
    acc = np.zeros(size // 2 + 1, dtype=np.float64)
    count = 0
    for ch in audio:
        for block in _frames(ch, size, size // 2):
            acc += np.sum(np.abs(np.fft.rfft(block, axis=1)) ** 2, axis=0)
            count += block.shape[0]
    return acc / max(1, count), np.fft.rfftfreq(size, 1.0 / sr)


def spectrum(audio: Audio, sr: int) -> Spectrum:
    """Where the energy sits: centroid, rolloff, flatness (0 tonal to 1 noise-like) and the
    level of each band against the whole, in dB."""
    power, freqs = _power_spectrum(audio, sr)
    total = float(power.sum())
    nyquist = sr / 2.0
    bands: list[Band] = []
    for name, low, high in BANDS:
        if low >= nyquist:
            continue
        mask = (freqs >= low) & (freqs < high)
        share = float(power[mask].sum()) / total if total > 0 else 0.0
        bands.append(Band(name, low, min(high, nyquist), round(_db(share, power=True), 2)))
    if total <= 0:
        return Spectrum(centroid_hz=None, rolloff_hz=None, flatness=None, bands=bands)
    cumulative = np.cumsum(power)
    rolloff = float(freqs[int(np.searchsorted(cumulative, ROLLOFF_SHARE * total))])
    positive = power[1:] + 1e-30
    flatness = float(np.exp(np.mean(np.log(positive))) / np.mean(positive))
    return Spectrum(
        centroid_hz=round(float(np.sum(freqs * power) / total), 1),
        rolloff_hz=round(rolloff, 1),
        flatness=round(flatness, 4),
        bands=bands,
    )


# --- Onsets -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Onsets:
    count: int
    times_s: list[float]


def onsets(audio: Audio, sr: int) -> Onsets:
    """Where new events start (hits, steps, syllables), from rises in spectral energy. Times are
    listed up to `MAX_ONSETS`; `count` is all of them."""
    size = _scaled(ONSET_FFT_48K, sr)
    hop = size // 4
    mono = _mono(audio)
    flux_parts: list[F64] = []
    rms_parts: list[F64] = []
    prev: F64 | None = None
    for block in _frames(mono, size, hop):
        mag = np.log1p(100.0 * np.abs(np.fft.rfft(block, axis=1)))
        # The first frame is compared with silence, so a sound that starts at once has an onset.
        before = np.vstack(([np.zeros_like(mag[0])] if prev is None else [prev], mag[:-1]))
        flux_parts.append(np.maximum(mag - before, 0.0).sum(axis=1))
        rms_parts.append(np.sqrt(np.mean(block * block, axis=1)))
        prev = mag[-1]
    flux, rms = np.concatenate(flux_parts), np.concatenate(rms_parts)
    peak = float(np.max(flux)) if flux.size else 0.0
    if peak <= 0:
        return Onsets(count=0, times_s=[])
    flux = flux / peak
    frame_s = hop / sr
    peak_w = max(1, round(ONSET_PEAK_WINDOW_S / frame_s))
    mean_w = max(1, round(ONSET_MEAN_WINDOW_S / frame_s))
    local_max = maximum_filter1d(flux, size=2 * peak_w + 1, mode="nearest")
    local_mean = uniform_filter1d(flux, size=2 * mean_w + 1, mode="nearest")
    audible = rms >= 10.0 ** (ONSET_MIN_LEVEL_DB / 20.0)
    picks = np.flatnonzero((flux >= local_max) & (flux >= local_mean + ONSET_DELTA) & audible)
    times: list[float] = []
    for i in picks:
        # A frame's flux describes the change into it; place the onset at the frame's centre.
        t = float(i * hop + size / 2) / sr
        if not times or t - times[-1] >= ONSET_MIN_GAP_S:
            times.append(t)
    return Onsets(count=len(times), times_s=[round(t, 3) for t in times[:MAX_ONSETS]])


# --- Envelope -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Envelope:
    time_to_peak_s: float | None
    attack_s: float | None
    tail_s: float | None
    tail_cut: bool


def level_curve(audio: Audio, sr: int) -> tuple[F64, int]:
    """The RMS level per `ENVELOPE_HOP_S` hop over a centred `ENVELOPE_WINDOW_S` window (power
    averaged over the channels), and the hop in frames. The last, partial hop is zero-padded.
    `envelope` and the hit finder (`backend/hits.py`) read the same curve."""
    hop = max(1, round(sr * ENVELOPE_HOP_S))
    frames = int(audio.shape[1])
    n_hops = -(-frames // hop)
    sums = np.zeros(n_hops, dtype=np.float64)
    block = max(1, BLOCK_FRAMES // hop) * hop
    for ch in audio:
        for start in range(0, frames, block):
            part = ch[start : start + block].astype(np.float64)
            whole = part.shape[0] // hop
            first = start // hop
            if whole:
                sq = np.square(part[: whole * hop]).reshape(whole, hop).sum(axis=1)
                sums[first : first + whole] += sq
            if part.shape[0] % hop:
                sums[first + whole] += float(np.square(part[whole * hop :]).sum())
    width = max(1, round(ENVELOPE_WINDOW_S / ENVELOPE_HOP_S))
    # "nearest": a sound loud from its first sample reads loud there, not as a rise from silence.
    power = uniform_filter1d(sums, size=width, mode="nearest") / (hop * audio.shape[0])
    return np.sqrt(np.maximum(power, 0.0)), hop


def envelope(audio: Audio, sr: int) -> Envelope:
    """How the level moves: when it peaks, how fast it rises (`ATTACK_LOW_SHARE` to
    `ATTACK_HIGH_SHARE` of the peak) and how long it takes after the peak to fall `TAIL_DROP_DB`
    below it for good. `tail_cut`: still above that at the end, so `tail_s` is a minimum. Times
    are seconds from the start of the audio given; null for silence."""
    if audio.shape[1] == 0:
        return Envelope(time_to_peak_s=None, attack_s=None, tail_s=None, tail_cut=False)
    level, hop = level_curve(audio, sr)
    peak_i = int(np.argmax(level))
    peak = float(level[peak_i])
    if peak <= 10.0 ** (FLOOR_DB / 20.0):
        return Envelope(time_to_peak_s=None, attack_s=None, tail_s=None, tail_cut=False)
    hop_s = hop / sr
    rise = level[: peak_i + 1]
    # The first hops to reach each share on the way to the peak (the peak hop reaches both).
    low_i = int(np.argmax(rise >= ATTACK_LOW_SHARE * peak))
    high_i = int(np.argmax(rise >= ATTACK_HIGH_SHARE * peak))
    above = np.flatnonzero(level[peak_i:] >= peak * 10.0 ** (-TAIL_DROP_DB / 20.0))
    last = peak_i + int(above[-1])  # never empty: the peak hop itself is above
    tail_cut = last == level.shape[0] - 1
    peak_s = (peak_i + 0.5) * hop_s
    tail_end_s = audio.shape[1] / sr if tail_cut else (last + 1) * hop_s
    return Envelope(
        time_to_peak_s=round(peak_s, 4),
        attack_s=round((high_i - low_i) * hop_s, 4),
        tail_s=round(max(0.0, tail_end_s - peak_s), 4),
        tail_cut=tail_cut,
    )


# --- Pitch --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Pitch:
    pitched_share: float
    pitch_hz: float | None
    note: str | None
    cents: float | None


def note_name(hz: float) -> tuple[str, float]:
    """The nearest equal-tempered note (A4 = 440 Hz) and how many cents `hz` is off it."""
    midi = 69.0 + 12.0 * math.log2(hz / 440.0)
    nearest = round(midi)
    return f"{NOTE_NAMES[nearest % 12]}{nearest // 12 - 1}", round((midi - nearest) * 100.0, 1)


def _yin(frames: F64, sr: int) -> F64:
    """The YIN period estimate (in Hz) per frame, NaN for frames without a clear period."""
    size = frames.shape[1]
    half = size // 2
    tau_min = max(2, int(sr / PITCH_MAX_HZ))
    tau_max = min(half - 1, int(sr / PITCH_MIN_HZ))
    seg = frames[:, :half]
    n_fft = 1 << int(math.ceil(math.log2(2 * size)))
    cross = np.fft.irfft(
        np.fft.rfft(frames, n_fft) * np.conj(np.fft.rfft(seg, n_fft)), n_fft, axis=1
    )[:, :half]
    sq = np.concatenate((np.zeros((frames.shape[0], 1)), np.cumsum(frames**2, axis=1)), axis=1)
    e0 = sq[:, half : half + 1]
    e_tau = sq[:, half : half + half] - sq[:, :half]
    diff = np.maximum(e0 + e_tau - 2.0 * cross, 0.0)
    cum = np.cumsum(diff[:, 1:], axis=1)
    taus = np.arange(1, half)
    with np.errstate(divide="ignore", invalid="ignore"):
        cmnd = np.ones_like(diff)
        cmnd[:, 1:] = np.where(cum > 0, diff[:, 1:] * taus / cum, 1.0)
    out = np.full(frames.shape[0], np.nan)
    for i, row in enumerate(cmnd):
        below = np.flatnonzero(row[tau_min : tau_max + 1] < PITCH_THRESHOLD)
        if below.size == 0:
            continue
        tau = tau_min + int(below[0])
        while tau + 1 <= tau_max and row[tau + 1] < row[tau]:
            tau += 1
        shift = 0.0
        if tau_min < tau < tau_max:
            a, b, c = row[tau - 1], row[tau], row[tau + 1]
            den = a - 2.0 * b + c
            shift = 0.5 * (a - c) / den if den > 0 else 0.0
        out[i] = sr / (tau + shift)
    return out


def pitch(audio: Audio, sr: int) -> Pitch:
    """The sound's dominant pitch: the median over its audible frames that have a clear period,
    when at least `MIN_PITCHED_SHARE` of them do. `pitched_share` is that share."""
    size = _scaled(PITCH_FRAME_48K, sr)
    mono = _mono(audio)
    n = mono.shape[0]
    if n < size:
        mono = np.pad(mono, (0, size - n))
        n = size
    starts = np.arange(0, n - size + 1, size // 2)
    view = np.lib.stride_tricks.sliding_window_view(mono, size)
    rms = np.sqrt(np.mean(np.square(view[starts], dtype=np.float64), axis=1))
    audible = starts[rms >= 10.0 ** (SILENCE_DB / 20.0)]
    if audible.size == 0:
        return Pitch(pitched_share=0.0, pitch_hz=None, note=None, cents=None)
    if audible.size > MAX_PITCH_FRAMES:
        audible = audible[np.linspace(0, audible.size - 1, MAX_PITCH_FRAMES).astype(np.int64)]
    found: list[F64] = []
    for i in range(0, audible.size, 256):
        found.append(_yin(view[audible[i : i + 256]].astype(np.float64), sr))
    f0 = np.concatenate(found)
    voiced = f0[np.isfinite(f0)]
    share = voiced.size / f0.size
    if share < MIN_PITCHED_SHARE:
        return Pitch(pitched_share=round(share, 3), pitch_hz=None, note=None, cents=None)
    hz = float(np.median(voiced))
    name, cents = note_name(hz)
    return Pitch(pitched_share=round(share, 3), pitch_hz=round(hz, 2), note=name, cents=cents)
