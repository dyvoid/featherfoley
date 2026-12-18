"""A picture of a sound for agents that read images: a waveform per channel over a spectrogram,
with time and frequency marks, encoded as PNG.

Drawn with numpy (the panels are pixel arrays); Pillow only adds the text marks and encodes the
PNG. Pure functions of planar float32 audio; the `picture` command in `commands_analysis.py`
calls `render_png`. Tunables are the module constants.
"""

from __future__ import annotations

import io
import math
from typing import Literal

import numpy as np
import numpy.typing as npt

Audio = npt.NDArray[np.float32]
RGB = npt.NDArray[np.uint8]
View = Literal["both", "waveform", "spectrogram"]

#: Space for the frequency marks on the left and the time marks below, in pixels.
MARGIN_LEFT = 48
MARGIN_BOTTOM = 18
#: Gap between the panels.
GAP = 4
#: Share of the plot height the waveform takes when both panels are drawn.
WAVEFORM_SHARE = 0.35

BACKGROUND = (18, 18, 20)
LANE = (28, 28, 32)
WAVE = (110, 200, 190)
WAVE_RMS = (60, 130, 125)
CENTER_LINE = (60, 60, 66)
CLIP = (230, 80, 70)
TEXT = (200, 200, 205)
TICK = (90, 90, 96)

#: Spectrogram: FFT size at 48 kHz (scaled with the rate), the lowest frequency shown, and the
#: level range drawn, in dB below the loudest point.
SPECTRO_FFT_48K = 2048
SPECTRO_MIN_HZ = 20.0
SPECTRO_RANGE_DB = 90.0
#: The colour map, dark (quiet) to bright (loud), as (position, rgb) stops.
COLOR_STOPS: tuple[tuple[float, tuple[int, int, int]], ...] = (
    (0.0, (0, 0, 4)),
    (0.25, (60, 15, 110)),
    (0.5, (170, 45, 110)),
    (0.75, (250, 130, 50)),
    (1.0, (252, 250, 190)),
)

#: Size limits of the picture, in pixels.
MIN_WIDTH, MAX_WIDTH = 200, 4000
MIN_HEIGHT, MAX_HEIGHT = 100, 2000

FREQ_MARKS = (50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000)


def _colormap(values: npt.NDArray[np.float64]) -> RGB:
    """`values` in 0..1 to colours along `COLOR_STOPS`."""
    pos = np.array([p for p, _ in COLOR_STOPS])
    cols = np.array([c for _, c in COLOR_STOPS], dtype=np.float64)
    v = np.clip(values, 0.0, 1.0)
    out = np.stack([np.interp(v, pos, cols[:, k]) for k in range(3)], axis=-1)
    return out.astype(np.uint8)


def _columns(n: int, width: int) -> npt.NDArray[np.int64]:
    """Edges splitting `n` samples (or frames) into `width` columns."""
    return np.linspace(0, n, width + 1).astype(np.int64)


def _lane_height(channels: int, height: int) -> int:
    """Each channel's lane height; lanes that do not fit in `height` are not drawn."""
    return max(2, (height - GAP * (channels - 1)) // channels)


def waveform_panel(audio: Audio, width: int, height: int) -> RGB:
    """Each channel in its own lane: the peak range per column, and the RMS inside it darker.
    Samples at full scale are marked red."""
    img = np.empty((height, width, 3), dtype=np.uint8)
    img[:] = BACKGROUND
    channels = max(1, audio.shape[0])
    lane_h = _lane_height(channels, height)
    edges = _columns(audio.shape[1], width)
    rows = np.arange(lane_h)[:, None]
    for c in range(audio.shape[0]):
        top = c * (lane_h + GAP)
        if top + lane_h > height:
            break  # more channels than fit: the rest are left out
        lane = img[top : top + lane_h]
        lane[:] = LANE
        mid = (lane_h - 1) / 2.0
        ch = audio[c]
        frames = ch.shape[0]
        edges_c = np.minimum(edges[:-1], max(0, frames - 1))
        if frames == 0:
            lo = hi = rms = np.zeros(width)
            clipped = np.zeros(width, dtype=bool)
        else:
            lo = np.minimum.reduceat(ch, edges_c).astype(np.float64)
            hi = np.maximum.reduceat(ch, edges_c).astype(np.float64)
            sq = np.add.reduceat(np.square(ch, dtype=np.float64), edges_c)
            counts = np.maximum(1, np.diff(np.append(edges_c, frames)))
            rms = np.sqrt(sq / counts)
            clipped = np.maximum(np.abs(lo), np.abs(hi)) >= 1.0
        y_hi = np.round(mid - np.clip(hi, -1, 1) * mid)
        y_lo = np.round(mid - np.clip(lo, -1, 1) * mid)
        y_rt = np.round(mid - np.clip(rms, 0, 1) * mid)
        y_rb = np.round(mid + np.clip(rms, 0, 1) * mid)
        peak_mask = (rows >= y_hi) & (rows <= y_lo)
        rms_mask = (rows >= y_rt) & (rows <= y_rb) & peak_mask
        lane[round(mid)] = CENTER_LINE
        lane[peak_mask] = WAVE
        lane[rms_mask] = WAVE_RMS
        lane[0, clipped] = CLIP
        lane[-1, clipped] = CLIP
    return img


def _fft_size(sr: int) -> int:
    return 1 << max(8, round(math.log2(SPECTRO_FFT_48K * sr / 48000)))


def spectrogram_panel(audio: Audio, sr: int, width: int, height: int) -> RGB:
    """Level over time and frequency, frequency on a log scale from `SPECTRO_MIN_HZ` (bottom) to
    half the sample rate (top), loudest bright."""
    mono = audio.mean(axis=0) if audio.shape[0] > 1 else audio[0]
    size = _fft_size(sr)
    n = mono.shape[0]
    hop = max(1, min(size // 2, n // max(1, width)))
    if n < size:
        mono = np.pad(mono, (0, size - n))
        n = size
    starts = np.arange(0, n - size + 1, hop)
    window = np.hanning(size)
    freqs = np.fft.rfftfreq(size, 1.0 / sr)
    nyquist = sr / 2.0
    # Each pixel row averages the bins it covers on a log axis (at least the nearest one).
    edges_hz = np.geomspace(SPECTRO_MIN_HZ, nyquist, height + 1)
    lo = np.minimum(np.searchsorted(freqs, edges_hz[:-1]), freqs.size - 1)
    hi = np.maximum(np.minimum(np.searchsorted(freqs, edges_hz[1:]), freqs.size), lo + 1)
    bins = np.arange(freqs.size)
    rows = ((bins >= lo[:, None]) & (bins < hi[:, None])).astype(np.float64)
    rows /= rows.sum(axis=1, keepdims=True)
    # Each pixel column averages the frames that start in it.
    col_of = np.minimum((np.arange(starts.size) * width) // max(1, starts.size), width - 1)
    sums = np.zeros((width, freqs.size))
    view = np.lib.stride_tricks.sliding_window_view(mono, size)
    for b in range(0, starts.size, 512):
        frames = view[starts[b : b + 512]].astype(np.float64) * window
        np.add.at(sums, col_of[b : b + 512], np.abs(np.fft.rfft(frames, axis=1)) ** 2)
    counts = np.bincount(col_of, minlength=width).astype(np.float64)
    filled = counts > 0
    sums[filled] /= counts[filled, None]
    # A column with no frame of its own (a sound shorter than the picture) takes its neighbour's.
    if not filled.all():
        idx = np.maximum.accumulate(np.where(filled, np.arange(width), 0))
        sums = sums[idx]
    power = (rows @ sums.T)[::-1]
    top = float(power.max())
    if top <= 0:
        return _colormap(np.zeros((height, width)))
    with np.errstate(divide="ignore"):
        db = 10.0 * np.log10(power / top)
    return _colormap((db + SPECTRO_RANGE_DB) / SPECTRO_RANGE_DB)


def _time_marks(duration_s: float, width: int) -> list[float]:
    """Round times for about one mark per 100 pixels."""
    if duration_s <= 0:
        return [0.0]
    raw = duration_s / max(1, width // 100)
    step = 10 ** math.floor(math.log10(raw))
    for mult in (1, 2, 5, 10):
        if step * mult >= raw:
            step *= mult
            break
    count = int(duration_s / step) + 1
    return [round(i * step, 6) for i in range(count)]


def _label(t: float, step: float) -> str:
    if step >= 1:
        return f"{t:g}s" if t < 60 else f"{int(t // 60)}:{t % 60:02.0f}"
    digits = max(0, -math.floor(math.log10(step)))
    return f"{t:.{digits}f}s"


def render_png(
    audio: Audio,
    sr: int,
    width: int = 1200,
    height: int = 600,
    view: View = "both",
    start_s: float = 0.0,
) -> bytes:
    """The picture as PNG bytes. Time marks count from `start_s` (where the part drawn starts in
    the sound)."""
    from PIL import Image, ImageDraw, ImageFont

    plot_w = width - MARGIN_LEFT
    plot_h = height - MARGIN_BOTTOM
    canvas = np.empty((height, width, 3), dtype=np.uint8)
    canvas[:] = BACKGROUND
    spectro_top = 0
    if view == "both":
        wave_h = max(20, round(plot_h * WAVEFORM_SHARE))
        spectro_top = wave_h + GAP
    elif view == "waveform":
        wave_h = plot_h
    if view in ("both", "waveform"):
        canvas[:wave_h, MARGIN_LEFT:] = waveform_panel(audio, plot_w, wave_h)
    spectro_h = plot_h - spectro_top
    if view in ("both", "spectrogram") and spectro_h > 0:
        canvas[spectro_top:plot_h, MARGIN_LEFT:] = spectrogram_panel(audio, sr, plot_w, spectro_h)

    img = Image.fromarray(canvas)
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=11)
    duration = audio.shape[1] / sr
    marks = _time_marks(duration, plot_w)
    step = marks[1] - marks[0] if len(marks) > 1 else max(duration, 1e-3)
    for t in marks:
        x = MARGIN_LEFT + round(t / duration * (plot_w - 1)) if duration > 0 else MARGIN_LEFT
        draw.line([(x, plot_h), (x, plot_h + 3)], fill=TICK)
        draw.text((x + 2, plot_h + 2), _label(start_s + t, step), fill=TEXT, font=font)
    if view in ("both", "spectrogram") and spectro_h > 0:
        nyquist = sr / 2.0
        span = math.log(nyquist / SPECTRO_MIN_HZ)
        for hz in FREQ_MARKS:
            if hz >= nyquist:
                break
            y = spectro_top + round((1 - math.log(hz / SPECTRO_MIN_HZ) / span) * (spectro_h - 1))
            draw.line([(MARGIN_LEFT - 4, y), (MARGIN_LEFT - 1, y)], fill=TICK)
            text = f"{hz // 1000}k" if hz >= 1000 else str(hz)
            draw.text((4, y - 6), text, fill=TEXT, font=font)
    if view in ("both", "waveform"):
        lanes = max(1, audio.shape[0])
        lane_h = _lane_height(lanes, wave_h)
        names = ["L", "R"] if lanes == 2 else [str(i + 1) for i in range(lanes)]
        if lanes > 1:
            for i, name in enumerate(names):
                if i * (lane_h + GAP) + lane_h > wave_h:
                    break
                draw.text((4, i * (lane_h + GAP) + lane_h // 2 - 6), name, fill=TEXT, font=font)
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()
