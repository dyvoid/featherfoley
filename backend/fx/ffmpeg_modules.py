"""Effects modules built on ffmpeg's audio filters (ADR 0016).

Each module is a parameter model in audio-engineering terms (dB, ms, ratios) and a function
that turns those numbers into a filter graph for `ffmpeg_filter.run_filter`. The filters'
own option names and units stay in here: nothing the user sees (labels, units, tooltips,
descriptions, error messages) names the filter or follows its naming. None of these modules
changes the sound's length.
"""

from __future__ import annotations

from typing import Literal

from pydantic import Field

from . import dsp
from .ffmpeg_filter import run_filter
from .moduledef import ModuleDef, Params, Processed
from .moduledef import num_field as _num


def _opt(value: float, lo: float, hi: float) -> str:
    """A filter option value: clamped to the filter's own range, locale-free."""
    return f"{min(max(value, lo), hi):.9g}"


# ----- Compressor -----

COMP_MAX_MAKEUP_DB = 36.0
#: Share of the static gain reduction at 0 dBFS that Auto makeup gives back. 1.0 would bring a
#: full-scale steady sound back to full scale, which pushes transients far past it while the
#: attack is still closing; half still lets transient peaks rise a few dB (see ADR 0016).
AUTO_MAKEUP_SHARE = 0.5


class CompressorParams(Params):
    threshold_db: float = _num(
        -18.0,
        -60.0,
        0.0,
        "Threshold",
        "dB",
        step=0.5,
        tip="The level above which the sound is turned down. Lower values compress more of the"
        " sound.",
    )
    ratio: float = _num(
        4.0,
        1.0,
        20.0,
        "Ratio",
        ":1",
        "log",
        step=0.1,
        tip="How strongly levels above the threshold are reduced: at 4:1, a level 8 dB over the"
        " threshold comes out 2 dB over it. 1:1 does nothing; 20:1 is close to limiting.",
    )
    attack_ms: float = _num(
        10.0,
        0.1,
        300.0,
        "Attack",
        "ms",
        "log",
        step=0.1,
        tip="How quickly the gain comes down once the level goes over the threshold. Short"
        " attacks catch transients; longer ones let the start of each hit through.",
    )
    release_ms: float = _num(
        100.0,
        5.0,
        3000.0,
        "Release",
        "ms",
        "log",
        step=1,
        tip="How quickly the gain recovers once the level drops back under the threshold. Short"
        " releases can pump on sustained sound; long ones smooth it out.",
    )
    knee_db: float = _num(
        6.0,
        0.0,
        18.0,
        "Knee",
        "dB",
        step=0.5,
        tip="How gradually compression sets in around the threshold: 0 dB starts it abruptly at"
        " the threshold, wider knees ease into it over this many dB.",
    )
    mix_pct: float = _num(
        100.0,
        0.0,
        100.0,
        "Mix",
        "%",
        step=1,
        tip="Blend of the compressed and the original sound. 100% is fully compressed; lower"
        " values keep part of the original's dynamics (parallel compression).",
    )
    makeup_db: float = _num(
        0.0,
        0.0,
        COMP_MAX_MAKEUP_DB,
        "Makeup",
        "dB",
        step=0.5,
        tip="Raises the compressed sound by this much to win back the level the compression"
        " took away.",
        shown_when={"auto_makeup": False},
    )
    auto_makeup: bool = Field(
        default=True,
        title="Auto makeup",
        description="Raises the compressed sound by an amount worked out from the threshold,"
        " ratio and knee, so it stays about as loud as before. Turn it off to set Makeup by"
        " hand.",
    )
    detection: Literal["rms", "peak"] = Field(
        default="rms",
        title="Detection",
        description="How the level is measured. RMS follows the average loudness for smooth,"
        " even compression; Peak reacts to every peak for tighter control.",
        json_schema_extra={"labels": {"rms": "RMS", "peak": "Peak"}},
    )


def static_gain_db(level_db: float, threshold_db: float, ratio: float, knee_db: float) -> float:
    """The compressor's steady-state gain (<= 0) for a level, soft knee centred on the
    threshold (the standard quadratic knee)."""
    over = level_db - threshold_db
    slope = 1.0 / ratio - 1.0
    if knee_db > 0 and abs(over) <= knee_db / 2:
        return slope * (over + knee_db / 2) ** 2 / (2 * knee_db)
    return slope * over if over > 0 else 0.0


def auto_makeup_db(p: CompressorParams) -> float:
    """Auto makeup: a share of the gain reduction a full-scale (0 dBFS) level would get."""
    reduction = -static_gain_db(0.0, p.threshold_db, p.ratio, p.knee_db)
    return min(reduction * AUTO_MAKEUP_SHARE, COMP_MAX_MAKEUP_DB)


def compressor_graph(p: CompressorParams) -> str:
    makeup_db = auto_makeup_db(p) if p.auto_makeup else p.makeup_db
    # The filter's knee is the ratio between the knee's ends, centred on the threshold.
    opts = {
        "threshold": _opt(dsp.db_to_factor(p.threshold_db), 0.000976563, 1.0),
        "ratio": _opt(p.ratio, 1.0, 20.0),
        "attack": _opt(p.attack_ms, 0.01, 2000.0),
        "release": _opt(p.release_ms, 0.01, 9000.0),
        "makeup": _opt(dsp.db_to_factor(makeup_db), 1.0, 64.0),
        "knee": _opt(dsp.db_to_factor(p.knee_db), 1.0, 8.0),
        "detection": p.detection,
        "mix": _opt(p.mix_pct / 100.0, 0.0, 1.0),
    }
    return "acompressor=" + ":".join(f"{k}={v}" for k, v in opts.items())


def _compressor(x: dsp.Audio, sr: int, p: CompressorParams) -> Processed:
    makeup = auto_makeup_db(p) if p.auto_makeup else p.makeup_db
    return Processed(run_filter(x, sr, compressor_graph(p)), {"makeup_db": makeup})


FILTER_MODULES: list[ModuleDef] = [
    ModuleDef(
        "compressor",
        1,
        "Compressor",
        "Turn loud parts down to even out the dynamics; makeup gain brings the level back up.",
        CompressorParams,
        _compressor,
        category="Dynamics",
    ),
]
