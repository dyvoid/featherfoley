"""Effects module registry (ADR 0011).

A module is a type, a version, a pydantic parameter model and a `process` function. The
parameter model's JSON schema (ranges, defaults, plus `unit` / `scale` extras) is what the
client builds its controls from. Bump `version` when a module's parameters or sound change,
and add a migration from the previous version.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import dsp, pitch

ModuleInfo = dict[str, float]

#: The module picker's categories, in the order it shows them. Every module names
#: one; add a category here when none fits, and the picker needs no change.
CATEGORIES: tuple[str, ...] = ("Level", "Dynamics", "Tone", "Shape", "Cleanup", "Creative")


@dataclass(frozen=True)
class Processed:
    audio: dsp.Audio
    #: Values for display, e.g. the clip threshold; JSON numbers only.
    info: ModuleInfo = field(default_factory=dict)


class Params(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


def _num(
    default: float,
    ge: float,
    le: float,
    title: str,
    unit: str = "",
    scale: Literal["linear", "log", "quad"] = "linear",
    step: float | None = None,
    presets: list[float] | None = None,
    tip: str = "",
) -> Any:
    extra: dict[str, Any] = {"unit": unit, "scale": scale}
    if step is not None:
        extra["step"] = step
    if presets:
        # Common values offered as buttons beside the control.
        extra["presets"] = presets
    return Field(
        default=default, ge=ge, le=le, title=title, description=tip or None, json_schema_extra=extra
    )


@dataclass(frozen=True)
class ModuleDef:
    kind: str
    version: int
    label: str
    description: str
    params: type[Params]
    process: Callable[[dsp.Audio, int, Any], Processed]
    #: One of CATEGORIES: where the module picker files it.
    category: str
    changes_length: bool = False
    #: migrations[v] turns version-v params into version v+1 params.
    migrations: dict[int, Callable[[dict[str, Any]], dict[str, Any]]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.category not in CATEGORIES:
            raise ValueError(f"{self.kind}: unknown category {self.category!r}")

    def parse_params(self, version: int, raw: dict[str, Any]) -> Params:
        if version > self.version or version < 1:
            raise ValueError(f"{self.kind}: unsupported version {version}")
        data = dict(raw)
        for v in range(version, self.version):
            migrate = self.migrations.get(v)
            if migrate is None:
                raise ValueError(f"{self.kind}: no migration from version {v}")
            data = migrate(data)
        return self.params.model_validate(data)

    def describe(self) -> dict[str, Any]:
        return {
            "type": self.kind,
            "version": self.version,
            "label": self.label,
            "description": self.description,
            "category": self.category,
            "changes_length": self.changes_length,
            "params": self.params.model_json_schema(),
        }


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
    peak_dbfs: float = _num(
        -1.0,
        -24.0,
        0.0,
        "Peak",
        "dBFS",
        step=0.1,
        presets=[0.0, -0.1, -0.3, -1.0, -3.0, -6.0],
        tip="Scales the sound so its loudest peak lands exactly here. Around -1 dBFS leaves room"
        " for MP3 and Ogg encoding, which can push peaks up a little.",
    )


def _normalize(x: dsp.Audio, sr: int, p: NormalizeParams) -> Processed:
    return _scaled(x, dsp.normalize_factor(x, p.peak_dbfs))


class ClipperParams(Params):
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


class EqParams(Params):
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


MODULES: dict[str, ModuleDef] = {
    m.kind: m
    for m in [
        ModuleDef(
            "gain", 1, "Gain", "Raise or lower the level.", GainParams, _gain, category="Level"
        ),
        ModuleDef(
            "normalize",
            1,
            "Normalize",
            "Scale so the highest peak lands on a target level.",
            NormalizeParams,
            _normalize,
            category="Level",
        ),
        ModuleDef(
            "clipper",
            1,
            "Clipper",
            "Clip peaks relative to the sound's own peak; the knee sets how soft (0 is hard).",
            ClipperParams,
            _clipper,
            category="Dynamics",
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
    ]
}


def describe_registry() -> dict[str, Any]:
    """Every module's type, version and parameter schema, as GET /api/fx/modules returns it."""
    return {"categories": list(CATEGORIES), "modules": [m.describe() for m in MODULES.values()]}
