"""Effects module registry (ADR 0011) and the modules written in numpy/scipy.

The module contract (ModuleDef, Params, the `num_field` helper) is in `moduledef.py`; modules
built on ffmpeg's audio filters are in `ffmpeg_modules.py` (ADR 0016) and register here.
"""

from __future__ import annotations

from typing import Any, Literal

import numpy as np
from pydantic import Field, model_validator

from . import (
    bitcrush,
    comb,
    dsp,
    freqshift,
    multiband,
    pitch,
    ringmod,
    saturation,
    traces,
    transient,
)
from .ffmpeg_modules import FILTER_MODULES
from .moduledef import CATEGORIES, MixParams, ModuleDef, ModuleInfo, Params, Preset, Processed
from .moduledef import num_field as _num

__all__ = ["CATEGORIES", "MODULES", "ModuleDef", "ModuleInfo", "Params", "Processed"]


# ----- Level -----


class GainParams(Params):
    gain_db: float = _num(
        0.0,
        -24.0,
        24.0,
        "Gain",
        "dB",
        step=0.5,
        tip="Raises or lowers the level by this many dB. Past 0 dBFS the result clips when it is"
        " saved; the Output meter shows it.",
    )


def _scaled(x: dsp.Audio, factor: float) -> Processed:
    """Scale, reporting the factor applied so later display can follow levels through it."""
    return Processed(dsp.scale(x, factor), {"scale": dsp.applied_factor(factor)})


def _gain(x: dsp.Audio, sr: int, p: GainParams) -> Processed:
    return _scaled(x, dsp.db_to_factor(p.gain_db))


class NormalizeParams(Params):
    mode: Literal["peak", "loudness"] = Field(
        default="peak",
        title="Normalize to",
        description="Peak lines up the loudest sample; Loudness lines up how loud the sound"
        " sounds (integrated LUFS), so sounds normalized this way play at an even level.",
        json_schema_extra={"labels": {"peak": "Peak", "loudness": "Loudness"}},
    )
    peak_dbfs: float = _num(
        -1.0,
        -24.0,
        0.0,
        "Peak",
        "dBFS",
        step=0.1,
        quick_values=[0.0, -0.1, -0.3, -1.0, -3.0, -6.0],
        tip="Scales the sound so its loudest peak lands exactly here. Around -1 dBFS leaves room"
        " for MP3 and Ogg encoding, which can push peaks up a little.",
        shown_when={"mode": "peak"},
    )
    target_lufs: float = _num(
        -16.0,
        -40.0,
        -5.0,
        "Loudness",
        "LUFS",
        step=0.5,
        quick_values=[-12.0, -14.0, -16.0, -18.0, -20.0, -23.0],
        tip="Scales the sound so its integrated loudness lands here; the length stays the same."
        " Peaks can pass 0 dBFS on a quiet, peaky sound: put a Limiter after it. A sound"
        " shorter than 0.4 s is measured whole, without gating, so treat it as approximate."
        " Silence is left alone.",
        shown_when={"mode": "loudness"},
    )


def _normalize(x: dsp.Audio, sr: int, p: NormalizeParams) -> Processed:
    if p.mode == "peak":
        return _scaled(x, dsp.normalize_factor(x, p.peak_dbfs))
    from ..analysis import integrated_lufs

    lufs = integrated_lufs(x, sr)
    return _scaled(x, 1.0 if lufs is None else dsp.db_to_factor(p.target_lufs - lufs))


class ClipperParams(MixParams):
    reduction_db: float = _num(
        3.0,
        0.0,
        dsp.CLIP_MAX_REDUCTION_DB,
        "Peak reduction",
        "dB",
        step=0.5,
        tip="Shaves this much off the loudest peaks of the sound reaching the Clipper, so a few"
        " stray peaks no longer hold a Normalize after it down. More than a few dB on sustained"
        " sound starts to distort.",
    )
    knee: float = _num(
        0.5,
        0.0,
        1.0,
        "Knee",
        step=0.05,
        tip="0 is a hard clip at the threshold; higher values start bending earlier (up to 8 dB"
        " below it) for a rounder, less audible clip.",
    )
    oversample: bool = Field(
        default=True,
        title="4x oversampling",
        description="Clips at four times the sample rate so its harmonics don't fold back as"
        " aliasing (audible on hard clips of bright sounds). Off is a fast draft for long files;"
        " the save dialog says so while it is off.",
    )


def _clipper(x: dsp.Audio, sr: int, p: ClipperParams) -> Processed:
    out, threshold = dsp.clip_peaks(x, p.reduction_db, p.knee, p.oversample)
    return Processed(out, {"threshold": threshold} if threshold is not None else {})


def clipper_trace(x: dsp.Audio, y: dsp.Audio, sr: int, p: ClipperParams) -> traces.Trace:
    """The Clipper's trace: per hop, the input's peak and how far the clip took that peak down.
    `y` is the Clipper's own output, before the Mix (chain.module_trace)."""
    hop = traces.trace_hop(sr)
    x64 = np.asarray(x, np.float64)
    gain = traces.hold(traces.peak_gain_per_hop(np.asarray(y, np.float64), x64, hop))
    level = traces.peak_level_db(np.abs(x64).max(axis=0), hop)
    return traces.finish(hop, level, gain)


# ----- Shape -----


class FadesParams(Params):
    # "quad": a knob turns finely near zero, where most fades are.
    fade_in_ms: float = _num(
        0.0,
        0.0,
        60_000.0,
        "Fade in",
        "ms",
        "quad",
        step=5,
        tip="Ramps the level up from silence over this long at the start of the sound reaching"
        " this module.",
    )
    fade_out_ms: float = _num(
        0.0,
        0.0,
        60_000.0,
        "Fade out",
        "ms",
        "quad",
        step=5,
        tip="Ramps the level down to silence over this long at the end of the sound reaching"
        " this module.",
    )
    curve: Literal["cosine", "equal-power", "linear"] = Field(
        default="cosine",
        title="Curve",
        description="S-curve starts and ends gently; Fast attack rises quickly and holds the level"
        " up (equal power); Linear is a straight ramp.",
        # Display names, as the edit page called them before the chain.
        json_schema_extra={
            "labels": {"cosine": "S-curve", "equal-power": "Fast attack", "linear": "Linear"}
        },
    )


def _fades(x: dsp.Audio, sr: int, p: FadesParams) -> Processed:
    return Processed(dsp.fades(x, sr, p.fade_in_ms, p.fade_out_ms, p.curve))


class NoParams(Params):
    pass


def _reverse(x: dsp.Audio, sr: int, p: NoParams) -> Processed:
    return Processed(dsp.reverse(x))


class UtilityParams(Params):
    dc_remove: bool = Field(
        default=False,
        title="Remove DC offset",
        description="Centers the waveform on zero by removing a constant offset: avoids clicks at"
        " cuts and loop seams, and frees headroom.",
    )
    invert_left: bool = Field(
        default=False,
        title="Invert left",
        description="Flips the left channel's polarity (on a mono file: the channel). Inverting"
        " one side of a stereo pair cancels what both sides share when summed to mono.",
    )
    invert_right: bool = Field(
        default=False,
        title="Invert right",
        description="Flips the right channel's polarity. Both inverted sounds the same as none.",
    )
    swap: bool = Field(
        default=False, title="Swap left and right", description="Mirrors the stereo image."
    )
    width_pct: float = _num(
        100.0,
        0.0,
        200.0,
        "Width",
        "%",
        step=5,
        tip="Stereo width: 100% leaves it as is, 0% folds it to mono, 200% doubles the difference"
        " between left and right. Stereo files only.",
    )


def _utility(x: dsp.Audio, sr: int, p: UtilityParams) -> Processed:
    out = dsp.utility(x, p.dc_remove, p.invert_left, p.invert_right, p.swap, p.width_pct / 100)
    info: ModuleInfo = {}
    for tag, audio in (("in", x), ("out", out)):
        stats = dsp.stereo_stats(audio)
        if stats is not None:
            info[f"correlation_{tag}"], info[f"side_mid_{tag}"] = stats
    return Processed(out, info)


# ----- Pitch -----


class PitchParams(Params):
    semitones: float = _num(
        0.0,
        -24.0,
        24.0,
        "Semitones",
        "st",
        step=1,
        tip="Shifts the pitch by this many semitones (12 is an octave) without changing the"
        " length.",
    )
    cents: float = _num(
        0.0,
        -100.0,
        100.0,
        "Fine",
        "ct",
        step=1,
        tip="Fine pitch in cents (100 cents is a semitone), added to the semitones.",
    )


def _pitch(x: dsp.Audio, sr: int, p: PitchParams) -> Processed:
    semis = p.semitones + p.cents / 100
    if abs(semis) < 1e-3:
        return Processed(x)
    return Processed(pitch.shift(x, sr, semis))


# ----- Transient shaper -----

TRANSIENT_MAX_DB = 24.0


class TransientParams(MixParams):
    attack_db: float = _num(
        0.0,
        -TRANSIENT_MAX_DB,
        TRANSIENT_MAX_DB,
        "Attack",
        "dB",
        step=0.5,
        tip="Raises (punchier, snappier) or lowers (softer, further away) the start of each"
        " hit, whatever its level.",
    )
    sustain_db: float = _num(
        0.0,
        -TRANSIENT_MAX_DB,
        TRANSIENT_MAX_DB,
        "Sustain",
        "dB",
        step=0.5,
        tip="Raises (fuller, more room and ring) or lowers (tighter, drier) what follows each"
        " hit while it dies away.",
    )
    attack_ms: float = _num(
        20.0,
        5.0,
        100.0,
        "Attack time",
        "ms",
        scale="log",
        step=1,
        tip="How long the start of a hit counts as its attack. Short shapes only the click;"
        " longer takes in more of the body.",
    )
    sustain_ms: float = _num(
        200.0,
        50.0,
        2000.0,
        "Sustain time",
        "ms",
        scale="log",
        step=1,
        tip="How long the dying-away part counts as sustain after the level starts to fall."
        " Longer reaches further into the tail.",
    )


def _transient(x: dsp.Audio, sr: int, p: TransientParams) -> Processed:
    return Processed(transient.shape(x, sr, p.attack_db, p.sustain_db, p.attack_ms, p.sustain_ms))


TRANSIENT_PRESETS = (
    Preset("Punch", {"attack_db": 6.0}),
    Preset("Soften attack", {"attack_db": -6.0}),
    Preset("Tighten tail", {"sustain_db": -9.0}),
    Preset("Longer tail", {"sustain_db": 6.0, "sustain_ms": 400.0}),
    Preset("Snappy and dry", {"attack_db": 6.0, "sustain_db": -6.0, "attack_ms": 10.0}),
)


# ----- Saturation -----

SAT_MAX_DRIVE_DB = 36.0


class SaturationParams(MixParams):
    character: saturation.Character = Field(
        default="soft",
        title="Character",
        description="Soft rounds the peaks off gently. Tape is rounder still, with a lift of"
        " the low end and a roll-off of the highs. Hard flattens the peaks: pushed far, it is"
        " distortion.",
        json_schema_extra={"labels": {"soft": "Soft", "tape": "Tape", "hard": "Hard"}},
    )
    drive_db: float = _num(
        12.0,
        0.0,
        SAT_MAX_DRIVE_DB,
        "Drive",
        "dB",
        step=0.5,
        tip="How hard the sound is pushed into the saturation. At 0 dB only the loudest peak"
        " reaches it; more adds more harmonics and squashes more of the sound.",
    )
    tone_pct: float = _num(
        0.0,
        -100.0,
        100.0,
        "Tone",
        "%",
        step=1,
        tip="Where the saturation lands: down saturates the low end (warm, thick), up the"
        " highs (bright, edgy). The sound's own balance is kept.",
    )
    output_db: float = _num(
        0.0,
        -24.0,
        12.0,
        "Output",
        "dB",
        step=0.5,
        tip="Level after the saturation. The sound comes back at its own peak level first;"
        " this raises or lowers it from there.",
    )
    low_lift_db: float = _num(
        2.0,
        0.0,
        6.0,
        "Low lift",
        "dB",
        step=0.5,
        tip="Tape only: a gentle lift of the low end, as tape gives it.",
    )
    high_cut_hz: float = _num(
        12000.0,
        2000.0,
        20000.0,
        "High roll-off",
        "Hz",
        scale="log",
        step=1,
        tip="Tape only: where the highs start to roll off, as tape softens them. At the top"
        " of the range nothing is rolled off.",
    )


def _saturation(x: dsp.Audio, sr: int, p: SaturationParams) -> Processed:
    out, quiet_gain_db = saturation.saturate(
        x,
        sr,
        p.character,
        p.drive_db,
        p.tone_pct,
        p.output_db,
        p.low_lift_db,
        p.high_cut_hz,
    )
    # Under the knee the curve is a plain gain: the delta takes it back out and plays what the
    # saturation added, Tape's lift and roll-off included (ADR 0034).
    return Processed(out, delta_gain_db=quiet_gain_db)


def _sat(character: str, drive_db: float, tone_pct: float = 0.0) -> dict[str, object]:
    return {"character": character, "drive_db": drive_db, "tone_pct": tone_pct}


SATURATION_PRESETS = (
    Preset("Warm", _sat("soft", 9.0, -40.0)),
    Preset("Tape", _sat("tape", 12.0)),
    Preset("Edge", _sat("soft", 15.0, 60.0)),
    Preset("Crunch", _sat("hard", 12.0)),
    Preset("Fuzz", _sat("hard", 30.0, 20.0)),
)


# ----- Bitcrusher -----


class BitcrusherParams(MixParams):
    bits: float = _num(
        8.0,
        1.0,
        bitcrush.TRANSPARENT_BITS,
        "Bits",
        "bit",
        step=0.1,
        tip="How finely each sample's level is stored. Fewer bits add a hiss and grit that"
        " follow the sound, harshest on its quiet parts; at the top nothing is lost.",
    )
    rate_hz: float = _num(
        11025.0,
        500.0,
        192000.0,
        "Rate",
        "Hz",
        scale="log",
        step=1,
        tip="The lower sample rate the sound is held at. Lower loses more highs and folds"
        " them back as a metallic ring; at the sound's own rate or above, nothing changes.",
    )


def _bitcrusher(x: dsp.Audio, sr: int, p: BitcrusherParams) -> Processed:
    return Processed(bitcrush.crush(x, sr, p.bits, p.rate_hz))


BITCRUSHER_PRESETS = (
    Preset("8-bit", {"bits": 8.0, "rate_hz": 16000.0}),
    Preset("Old sampler", {"bits": 12.0, "rate_hz": 26000.0}),
    Preset("Crushed", {"bits": 4.0, "rate_hz": 48000.0}),
    Preset("Downsampled", {"bits": 24.0, "rate_hz": 4000.0}),
    Preset("Broken toy", {"bits": 3.0, "rate_hz": 2500.0}),
)


# ----- Ring modulator -----


class RingModulatorParams(MixParams):
    freq_hz: float = _num(
        440.0,
        1.0,
        8000.0,
        "Tone",
        "Hz",
        scale="log",
        step=1,
        tip="The frequency of the tone the sound is multiplied by. Low values throb and roughen"
        " it, values near its own pitch turn it metallic, high ones add glassy, bell-like"
        " partials. Never above what the sound's sample rate can hold.",
    )


def _ring_modulator(x: dsp.Audio, sr: int, p: RingModulatorParams) -> Processed:
    return Processed(ringmod.modulate(x, sr, p.freq_hz))


RING_MODULATOR_PRESETS = (
    Preset("Throb", {"freq_hz": 8.0}),
    Preset("Robot", {"freq_hz": 50.0}),
    Preset("Metallic", {"freq_hz": 440.0}),
    Preset("Bell", {"freq_hz": 1250.0}),
    Preset("Glass", {"freq_hz": 3000.0}),
)


# ----- Frequency shifter -----


class FrequencyShifterParams(MixParams):
    shift_hz: float = _num(
        20.0,
        -500.0,
        500.0,
        "Shift",
        "Hz",
        step=0.1,
        tip="How far every frequency in the sound is moved, up (positive) or down (negative),"
        " by the same number of Hz. Unlike a pitch shift this breaks the harmonic relations: a"
        " few Hz beats slowly against the original, tens to hundreds sound eerie and bell-like.",
    )


def _frequency_shifter(x: dsp.Audio, sr: int, p: FrequencyShifterParams) -> Processed:
    return Processed(freqshift.shift(x, sr, p.shift_hz))


FREQUENCY_SHIFTER_PRESETS = (
    Preset("Slow beat", {"shift_hz": 3.0}),
    Preset("Detune", {"shift_hz": 15.0}),
    Preset("Eerie", {"shift_hz": 60.0}),
    Preset("Sci-fi down", {"shift_hz": -120.0}),
    Preset("Alien", {"shift_hz": 300.0}),
)


# ----- Comb / resonator -----


class CombResonatorParams(MixParams):
    pitch_hz: float = _num(
        220.0,
        20.0,
        5000.0,
        "Pitch",
        "Hz",
        scale="log",
        step=1,
        tip="The pitch the sound rings at: the short feedback delay lasts one cycle of it. Low"
        " values give a pipe or a hum, high ones a metallic buzz. Never above what the sound's"
        " sample rate can hold.",
    )
    amount_pct: float = _num(
        80.0,
        0.0,
        95.0,
        "Amount",
        "%",
        step=1,
        tip="How much of the ring is fed back, which sets how long it lasts and how strong the"
        " pitch stands out. 0 changes nothing. At the highest values a tone at the pitch gets"
        " much louder, so follow it with a Limiter if it peaks. The ring is cut where the"
        " sound ends.",
    )


def _comb_resonator(x: dsp.Audio, sr: int, p: CombResonatorParams) -> Processed:
    return Processed(comb.resonate(x, sr, p.pitch_hz, p.amount_pct))


COMB_RESONATOR_PRESETS = (
    Preset("Pipe", {"pitch_hz": 110.0, "amount_pct": 85.0}),
    Preset("Tuned noise", {"pitch_hz": 330.0, "amount_pct": 92.0}),
    Preset("Metal", {"pitch_hz": 880.0, "amount_pct": 90.0}),
    Preset("Bell ring", {"pitch_hz": 1760.0, "amount_pct": 95.0}),
    Preset("Subtle colour", {"pitch_hz": 220.0, "amount_pct": 45.0}),
)


# ----- Multiband compressor -----


class MultibandCompressorParams(MixParams):
    low_up_pct: float = _num(
        80.0,
        0.0,
        100.0,
        "Low up",
        "%",
        step=1,
        tip="How much the quiet parts of the low band are turned up, towards one level shared by all"
        " bands. 100 lifts them the most, noise included; 0 lifts nothing.",
    )
    low_down_pct: float = _num(
        80.0,
        0.0,
        100.0,
        "Low down",
        "%",
        step=1,
        tip="How much the loud parts of the low band are turned down, towards one level shared by all"
        " bands. 100 holds them nearly flat; 0 turns nothing down.",
    )
    mid_up_pct: float = _num(
        80.0,
        0.0,
        100.0,
        "Mid up",
        "%",
        step=1,
        tip="How much the quiet parts of the mid band are turned up, towards one level shared by all"
        " bands. 100 lifts them the most, noise included; 0 lifts nothing.",
    )
    mid_down_pct: float = _num(
        80.0,
        0.0,
        100.0,
        "Mid down",
        "%",
        step=1,
        tip="How much the loud parts of the mid band are turned down, towards one level shared by all"
        " bands. 100 holds them nearly flat; 0 turns nothing down.",
    )
    high_up_pct: float = _num(
        80.0,
        0.0,
        100.0,
        "High up",
        "%",
        step=1,
        tip="How much the quiet parts of the high band are turned up, towards one level shared by all"
        " bands. 100 lifts them the most, noise included; 0 lifts nothing.",
    )
    high_down_pct: float = _num(
        80.0,
        0.0,
        100.0,
        "High down",
        "%",
        step=1,
        tip="How much the loud parts of the high band are turned down, towards one level shared by all"
        " bands. 100 holds them nearly flat; 0 turns nothing down.",
    )
    depth_pct: float = _num(
        100.0,
        0.0,
        100.0,
        "Depth",
        "%",
        step=1,
        tip="Scales all three bands together, both ways. Lower values keep more of the original dynamics;"
        " it changes how much each band is evened out, where Mix blends the whole sound back. The result always"
        " gets its peak level back, so more depth usually sounds louder.",
    )
    low_hz: float = _num(
        120.0,
        40.0,
        1000.0,
        "Low / mid split",
        "Hz",
        scale="log",
        step=1,
        tip="Where the low band ends and the mid band begins.",
    )
    high_hz: float = _num(
        2500.0,
        500.0,
        12000.0,
        "Mid / high split",
        "Hz",
        scale="log",
        step=1,
        tip="Where the mid band ends and the high band begins. Kept at least an octave"
        " above the low / mid split.",
    )
    attack_ms: float = _num(
        2.0,
        0.1,
        100.0,
        "Attack",
        "ms",
        scale="log",
        step=0.1,
        tip="How fast the turning down follows a rise in level. Short ones catch every hit but"
        " can sound grabby; longer ones let the start of each hit through.",
    )
    release_ms: float = _num(
        120.0,
        5.0,
        1000.0,
        "Release",
        "ms",
        scale="log",
        step=1,
        tip="How fast the gain lets go after a fall in level. Short ones sound dense and lively"
        " (and can pump); longer ones sound smoother.",
    )


def _multiband_settings(
    p: MultibandCompressorParams,
) -> tuple[float, float, multiband.Amounts, float, float, float]:
    amounts = (
        (p.low_up_pct, p.low_down_pct),
        (p.mid_up_pct, p.mid_down_pct),
        (p.high_up_pct, p.high_down_pct),
    )
    return p.low_hz, p.high_hz, amounts, p.depth_pct, p.attack_ms, p.release_ms


def _multiband_compressor(x: dsp.Audio, sr: int, p: MultibandCompressorParams) -> Processed:
    out, level_db = multiband.compress(x, sr, *_multiband_settings(p))
    return Processed(out, delta_gain_db=level_db)


def _multiband_trace(
    x: dsp.Audio, _y: dsp.Audio, sr: int, p: MultibandCompressorParams
) -> traces.Trace:
    return multiband.trace(x, sr, *_multiband_settings(p))


MULTIBAND_COMPRESSOR_PRESETS = (
    Preset(
        "Dense and loud",
        {
            "low_up_pct": 100.0,
            "low_down_pct": 100.0,
            "mid_up_pct": 100.0,
            "mid_down_pct": 100.0,
            "high_up_pct": 100.0,
            "high_down_pct": 100.0,
            "attack_ms": 1.0,
            "release_ms": 80.0,
        },
    ),
    Preset(
        "Even out",
        {
            "low_up_pct": 40.0,
            "low_down_pct": 40.0,
            "mid_up_pct": 40.0,
            "mid_down_pct": 40.0,
            "high_up_pct": 40.0,
            "high_down_pct": 40.0,
        },
    ),
    Preset(
        "Bring up detail",
        {
            "low_up_pct": 30.0,
            "low_down_pct": 20.0,
            "mid_up_pct": 80.0,
            "mid_down_pct": 20.0,
            "high_up_pct": 100.0,
            "high_down_pct": 20.0,
        },
    ),
    Preset(
        "Hold the peaks",
        {
            "low_up_pct": 0.0,
            "low_down_pct": 80.0,
            "mid_up_pct": 0.0,
            "mid_down_pct": 80.0,
            "high_up_pct": 0.0,
            "high_down_pct": 80.0,
        },
    ),
    Preset(
        "Tight low end",
        {
            "low_up_pct": 30.0,
            "low_down_pct": 100.0,
            "mid_up_pct": 20.0,
            "mid_down_pct": 20.0,
            "high_up_pct": 20.0,
            "high_down_pct": 20.0,
        },
    ),
    Preset(
        "Gentle glue",
        {
            "low_up_pct": 50.0,
            "low_down_pct": 50.0,
            "mid_up_pct": 50.0,
            "mid_down_pct": 50.0,
            "high_up_pct": 50.0,
            "high_down_pct": 50.0,
            "depth_pct": 50.0,
            "attack_ms": 10.0,
            "release_ms": 200.0,
        },
    ),
)


# ----- EQ -----

EQ_MIN_HZ = 20.0
EQ_MAX_HZ = 20000.0
EQ_MAX_GAIN_DB = 18.0
EQ_MIN_Q = 0.3
EQ_MAX_BELL_Q = 10.0
#: Shelves above this Q overshoot into a bump/dip either side of the corner.
EQ_MAX_SHELF_Q = 2.0


class CutBand(Params):
    on: bool = False
    freq_hz: float = _num(80.0, EQ_MIN_HZ, EQ_MAX_HZ, "Frequency", "Hz", "log")
    slope: Literal[12, 24, 36, 48] = Field(default=24, title="Slope (dB/oct)")


class BellBand(Params):
    on: bool = True
    freq_hz: float = _num(1200.0, EQ_MIN_HZ, EQ_MAX_HZ, "Frequency", "Hz", "log")
    gain_db: float = _num(0.0, -EQ_MAX_GAIN_DB, EQ_MAX_GAIN_DB, "Gain", "dB", step=0.5)
    q: float = _num(1.0, EQ_MIN_Q, EQ_MAX_BELL_Q, "Q", scale="log")


class ToneBand(BellBand):
    """Low or high band: a shelf or a bell. Off by default: only the Mid band starts on."""

    on: bool = False
    type: Literal["shelf", "bell"] = "shelf"

    @model_validator(mode="after")
    def _shelf_q(self) -> ToneBand:
        if self.type == "shelf" and self.q > EQ_MAX_SHELF_Q:
            raise ValueError(f"shelf Q must be at most {EQ_MAX_SHELF_Q}")
        return self


_SQRT_HALF = 0.5**0.5


class EqParams(MixParams):
    """Five bands in series: HP, low, mid, high, LP."""

    hp: CutBand = CutBand(freq_hz=80.0)
    low: ToneBand = ToneBand(freq_hz=120.0, q=_SQRT_HALF)
    mid: BellBand = BellBand(freq_hz=1200.0, q=1.0)
    high: ToneBand = ToneBand(freq_hz=4500.0, q=_SQRT_HALF)
    lp: CutBand = CutBand(freq_hz=16000.0)


def eq_stages(p: EqParams, sr: int) -> list[dsp.Biquad]:
    """Switched-off bands and tone bands within 0.05 dB of flat add no stage."""
    stages: list[dsp.Biquad] = []
    if p.hp.on:
        stages += [dsp.highpass(p.hp.freq_hz, sr, q) for q in dsp.butterworth_qs(p.hp.slope)]
    if p.low.on and abs(p.low.gain_db) > 0.05:
        make = dsp.low_shelf if p.low.type == "shelf" else dsp.peaking
        stages.append(make(p.low.freq_hz, p.low.gain_db, p.low.q, sr))
    if p.mid.on and abs(p.mid.gain_db) > 0.05:
        stages.append(dsp.peaking(p.mid.freq_hz, p.mid.gain_db, p.mid.q, sr))
    if p.high.on and abs(p.high.gain_db) > 0.05:
        make = dsp.high_shelf if p.high.type == "shelf" else dsp.peaking
        stages.append(make(p.high.freq_hz, p.high.gain_db, p.high.q, sr))
    if p.lp.on:
        stages += [dsp.lowpass(p.lp.freq_hz, sr, q) for q in dsp.butterworth_qs(p.lp.slope)]
    return stages


def _eq(x: dsp.Audio, sr: int, p: EqParams) -> Processed:
    return Processed(dsp.apply_biquads(x, eq_stages(p, sr)))


_EQ = EqParams()


def _band(band: Params, **changes: Any) -> dict[str, Any]:
    """A whole band: the EQ's own default for it with `changes`. Bands are always sent whole,
    as a band model's class defaults differ from the EQ's defaults for that band."""
    return band.model_copy(update=changes).model_dump()


EQ_PRESETS = (
    Preset(
        "De-Rumble",
        {
            "hp": _band(_EQ.hp, on=True, freq_hz=110.0, slope=24),
            "low": _band(_EQ.low, on=True, gain_db=-3.0),
        },
    ),
    Preset(
        "Warm Ambience",
        {
            "hp": _band(_EQ.hp, on=True, freq_hz=60.0, slope=12),
            "high": _band(_EQ.high, on=True, gain_db=-6.0),
            "lp": _band(_EQ.lp, on=True, freq_hz=2400.0, slope=12),
        },
    ),
    Preset(
        "Radio Comms",
        {
            "hp": _band(_EQ.hp, on=True, freq_hz=420.0, slope=24),
            "mid": _band(_EQ.mid, freq_hz=1400.0, gain_db=6.0, q=1.8),
            "lp": _band(_EQ.lp, on=True, freq_hz=3400.0, slope=24),
        },
    ),
)


MODULES: dict[str, ModuleDef] = {
    m.kind: m
    for m in [
        ModuleDef(
            "gain", 1, "Gain", "Raise or lower the level.", GainParams, _gain, category="Level"
        ),
        ModuleDef(
            "normalize",
            2,
            "Normalize",
            "Scale so the highest peak, or the loudness, lands on a target level.",
            NormalizeParams,
            _normalize,
            category="Level",
            # 2: a loudness mode; version-1 chains are peak mode, which the default fills in.
            migrations={1: dict},
        ),
        ModuleDef(
            "clipper",
            2,
            "Clipper",
            "Clip peaks relative to the sound's own peak; the knee sets how soft (0 is hard).",
            ClipperParams,
            _clipper,
            category="Dynamics",
            delta=True,
            mix=True,
            trace=clipper_trace,
            # 2: the oversampled clip leaves the samples it does not reach as they were
            # (ADR 0034); the parameters are unchanged.
            migrations={1: dict},
        ),
        ModuleDef(
            "fades",
            1,
            "Fades",
            "Fade in at the start, out at the end.",
            FadesParams,
            _fades,
            category="Shape",
        ),
        ModuleDef(
            "reverse",
            1,
            "Reverse",
            "Play the sound backwards.",
            NoParams,
            _reverse,
            category="Shape",
        ),
        ModuleDef(
            "utility",
            1,
            "Utility",
            "DC offset, polarity, channel swap and stereo width (0% is mono).",
            UtilityParams,
            _utility,
            category="Shape",
        ),
        ModuleDef(
            "eq",
            1,
            "EQ",
            "Five-band equalizer: cuts, shelves and bells.",
            EqParams,
            _eq,
            category="Tone",
            presets=EQ_PRESETS,
            delta=True,
            mix=True,
        ),
        ModuleDef(
            "transient_shaper",
            1,
            "Transient shaper",
            "Raise or lower the attack and the sustain of each hit apart, at any level.",
            TransientParams,
            _transient,
            category="Dynamics",
            presets=TRANSIENT_PRESETS,
            delta=True,
            mix=True,
        ),
        ModuleDef(
            "saturation",
            1,
            "Saturation",
            "Add harmonics and soft compression: from warm and round to crunchy and distorted.",
            SaturationParams,
            _saturation,
            category="Creative",
            presets=SATURATION_PRESETS,
            delta=True,
            mix=True,
        ),
        ModuleDef(
            "bitcrusher",
            1,
            "Bitcrusher",
            "Lower the bit depth and the sample rate for lo-fi grit.",
            BitcrusherParams,
            _bitcrusher,
            category="Creative",
            presets=BITCRUSHER_PRESETS,
            delta=True,
            mix=True,
        ),
        ModuleDef(
            "ring_modulator",
            1,
            "Ring modulator",
            "Multiply the sound by a tone for metallic, robotic or bell-like timbres.",
            RingModulatorParams,
            _ring_modulator,
            category="Creative",
            presets=RING_MODULATOR_PRESETS,
            delta=True,
            mix=True,
        ),
        ModuleDef(
            "frequency_shifter",
            1,
            "Frequency shifter",
            "Move every frequency up or down by a fixed number of Hz.",
            FrequencyShifterParams,
            _frequency_shifter,
            category="Creative",
            presets=FREQUENCY_SHIFTER_PRESETS,
            delta=True,
            mix=True,
        ),
        ModuleDef(
            "comb_resonator",
            1,
            "Comb / resonator",
            "Ring the sound at a chosen pitch with a very short feedback delay.",
            CombResonatorParams,
            _comb_resonator,
            category="Creative",
            presets=COMB_RESONATOR_PRESETS,
            delta=True,
            mix=True,
        ),
        ModuleDef(
            "multiband_compressor",
            1,
            "Multiband compressor",
            "Even out the low, mid and high bands separately, turning loud parts down and quiet parts up.",
            MultibandCompressorParams,
            _multiband_compressor,
            category="Dynamics",
            presets=MULTIBAND_COMPRESSOR_PRESETS,
            trace=_multiband_trace,
            tables={
                "max_up_db": multiband.MAX_UP_DB,
                "max_down_db": multiband.MAX_DOWN_DB,
                "min_split_ratio": multiband.MIN_SPLIT_RATIO,
            },
            delta=True,
            mix=True,
        ),
        ModuleDef(
            "pitch",
            1,
            "Pitch",
            "Shift the pitch without changing the length.",
            PitchParams,
            _pitch,
            category="Creative",
        ),
        *FILTER_MODULES,
    ]
}


def describe_registry() -> dict[str, Any]:
    """Every module's type, version and parameter schema, as GET /api/fx/modules returns it, with
    the Variations page's default settings, the Split page's settings (default and range each),
    the Loop page's default crossfade, the output fader's range and the output's channel modes
    (the Studio has no other copy of them)."""
    from .chain import MONO_MODES, OUTPUT_GAIN_MAX_DB, OUTPUT_GAIN_SILENT_DB
    from .loop_spec import describe_loop_spec
    from .split_spec import describe_split_spec
    from .variation_spec import VariationSpec

    return {
        "categories": list(CATEGORIES),
        "modules": [m.describe() for m in MODULES.values()],
        "variation_defaults": VariationSpec().model_dump(),
        "split": describe_split_spec(),
        "loop": describe_loop_spec(),
        "output_gain": {"max_db": OUTPUT_GAIN_MAX_DB, "silent_db": OUTPUT_GAIN_SILENT_DB},
        "mono_modes": [
            {"value": value, "label": label, "description": description}
            for value, (label, description) in MONO_MODES.items()
        ],
    }
