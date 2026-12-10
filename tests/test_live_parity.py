"""The live indicators' formulas the browser keeps (ADR 0029 decision 2) against the backend.

`tests/fixtures/live_parity.json` holds parameter cases and what the backend function gives for
each. This test checks the file against the backend; `web/e2e/live-parity.spec.ts` checks the
browser's copies against the same file. A backend change that moves a value fails here first:
regenerate the file, and the browser test then shows whether its copy still agrees.

    uv run python -m tests.test_live_parity
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np
from featherfoley.fx import dsp
from featherfoley.fx.ffmpeg_modules import (
    CompressorParams,
    auto_makeup_db,
    deess_frequency_option,
    gate_static_gain_db,
    limiter_static_gain_db,
    static_gain_db,
)
from featherfoley.fx.modules import MODULES, EqParams, eq_stages

FIXTURE = Path(__file__).parent / "fixtures" / "live_parity.json"

_LEVELS = [-90.0, -60.0, -40.5, -24.0, -21.0, -18.0, -15.0, -12.0, -6.0, -1.0, 0.0]
_RATES = [22050, 44100, 48000, 96000]
#: Input levels relative to the peak reaching the Clipper, where its curve is drawn.
_CLIP_XS = np.array([0.0, 0.1, 0.25, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 0.95, 1.0])


def _cut(on: bool, hz: float, slope: int) -> dict[str, Any]:
    return {"on": on, "freq_hz": hz, "slope": slope}


def _tone(on: bool, hz: float, db: float, q: float, kind: str | None = None) -> dict[str, Any]:
    band: dict[str, Any] = {"on": on, "freq_hz": hz, "gain_db": db, "q": q}
    if kind is not None:
        band["type"] = kind
    return band


_EQ_CASES: list[dict[str, Any]] = [
    {
        "hp": _cut(True, 80.0, 24),
        "low": _tone(True, 120.0, 4.0, 0.707, "shelf"),
        "mid": _tone(True, 1200.0, -6.0, 2.0),
        "high": _tone(True, 6000.0, 3.0, 1.0, "shelf"),
        "lp": _cut(True, 16000.0, 12),
    },
    {
        "hp": _cut(False, 80.0, 24),
        "low": _tone(True, 250.0, -9.0, 3.0, "bell"),
        "mid": _tone(True, 3000.0, 12.0, 10.0),
        "high": _tone(True, 9000.0, -18.0, 0.5, "bell"),
        "lp": _cut(False, 16000.0, 24),
    },
    {
        "hp": _cut(True, 400.0, 48),
        "low": _tone(False, 120.0, 0.0, 0.707, "shelf"),
        "mid": _tone(True, 1000.0, 0.0, 1.0),
        "high": _tone(True, 2000.0, 18.0, 2.0, "shelf"),
        "lp": _cut(True, 5000.0, 36),
    },
]
_EQ_FREQS = [20.0, 50.0, 100.0, 250.0, 1000.0, 2500.0, 6000.0, 10000.0, 15000.0, 20000.0]


def build() -> dict[str, Any]:
    """Every case and the backend's answer."""
    comp_cases = [(-18.0, 4.0, 6.0), (-30.0, 10.0, 0.0), (-6.0, 1.5, 18.0), (-60.0, 20.0, 12.0)]
    gate_cases = [(-40.0, 10.0, 6.0, 40.0), (-20.0, 2.0, 0.0, 80.0), (-60.0, 1.0, 18.0, 20.0)]
    limiter_cases = [(0.0, -1.0), (12.0, -1.0), (24.0, 0.0), (6.0, -24.0)]
    eq = []
    for params in _EQ_CASES:
        for sr in (44100, 48000):
            stages = eq_stages(EqParams.model_validate(params), sr)
            freqs = [f for f in _EQ_FREQS if f < sr / 2]
            eq.append(
                {
                    "params": params,
                    "sample_rate": sr,
                    "freqs_hz": freqs,
                    "response_db": [dsp.response_db(stages, f, sr) for f in freqs],
                }
            )
    t = [0.0, 0.1, 0.25, 0.5, 0.75, 0.9, 1.0]
    fades = []
    for curve in ("linear", "equal-power", "cosine"):
        arr = np.asarray(t, dtype=np.float64)
        fades.append(
            {
                "curve": curve,
                "t": t,
                "fade_in": dsp.fade_in_gain(curve, arr).tolist(),  # type: ignore[arg-type]
                "fade_out": dsp.fade_out_gain(curve, arr).tolist(),  # type: ignore[arg-type]
            }
        )
    deesser = MODULES["de_esser"]
    return {
        "compressor_static_gain": [
            {
                "level_db": lv,
                "threshold_db": th,
                "ratio": r,
                "knee_db": k,
                "gain_db": static_gain_db(lv, th, r, k),
            }
            for th, r, k in comp_cases
            for lv in _LEVELS
        ],
        "compressor_auto_makeup": [
            {
                "threshold_db": th,
                "ratio": r,
                "knee_db": k,
                "makeup_db": auto_makeup_db(CompressorParams(threshold_db=th, ratio=r, knee_db=k)),
            }
            for th, r, k in comp_cases
        ],
        "gate_static_gain": [
            {
                "level_db": lv,
                "threshold_db": th,
                "ratio": r,
                "knee_db": k,
                "range_db": rg,
                "gain_db": gate_static_gain_db(lv, th, r, k, rg),
            }
            for th, r, k, rg in gate_cases
            for lv in _LEVELS
        ],
        "limiter_static_gain": [
            {
                "level_db": lv,
                "drive_db": d,
                "ceiling_db": c,
                "gain_db": limiter_static_gain_db(lv, d, c),
            }
            for d, c in limiter_cases
            for lv in _LEVELS
        ],
        "deesser_tables": deesser.tables,
        "deesser_frequency": [
            {
                "frequency_hz": hz,
                "sample_rate": sr,
                "option": deess_frequency_option(hz, sr)[0],
                "hz": deess_frequency_option(hz, sr)[1],
            }
            for sr in _RATES
            for hz in (500.0, 1000.0, 3000.0, 4321.0, 8000.0)
        ],
        "clip_threshold": [
            {
                "peak": peak,
                "reduction_db": red,
                "max_reduction_db": dsp.CLIP_MAX_REDUCTION_DB,
                "threshold": dsp.clip_threshold(peak, red),
            }
            for peak in (0.0, 1e-7, 0.25, 1.0, 1.7)
            for red in (0.0, 0.005, 3.0, 12.0, 20.0)
        ],
        "clip_curve": [
            {
                "reduction_db": red,
                "knee": knee,
                "x": [float(x) for x in _CLIP_XS],
                "y": [float(y) for y in dsp.clip_curve(_CLIP_XS, t, dsp.knee_start(t, knee))],
            }
            for red in (0.5, 3.0, 12.0)
            for knee in (0.0, 0.5, 1.0)
            for t in [10 ** (-red / 20)]
        ],
        "eq_response": eq,
        "fades": fades,
    }


def _text() -> str:
    return json.dumps(build(), indent=1, sort_keys=True) + "\n"


def test_the_parity_fixture_matches_the_backend() -> None:
    stored = json.loads(FIXTURE.read_text(encoding="utf-8"))
    current = json.loads(_text())
    assert stored.keys() == current.keys()
    for key in current:
        assert _close(stored[key], current[key]), (
            f"{FIXTURE.name}: {key} no longer matches the backend. Regenerate it "
            "(uv run python -m tests.test_live_parity) and run web/e2e/live-parity.spec.ts."
        )


def _close(a: Any, b: Any) -> bool:
    if isinstance(a, float) or isinstance(b, float):
        return (
            isinstance(a, int | float)
            and isinstance(b, int | float)
            and math.isclose(a, b, rel_tol=1e-12, abs_tol=1e-12)
        )
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_close(x, y) for x, y in zip(a, b, strict=True))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_close(a[k], b[k]) for k in a)
    return bool(a == b)


def test_the_fixture_covers_each_side_of_every_branch() -> None:
    data = build()
    gains = [c["gain_db"] for c in data["compressor_static_gain"]]
    assert 0.0 in gains and min(gains) < -10
    assert any(c["threshold"] is None for c in data["clip_threshold"])
    assert any(c["threshold"] is not None for c in data["clip_threshold"])
    bent = [
        c for c in data["clip_curve"] if any(y < x for x, y in zip(c["x"], c["y"], strict=True))
    ]
    assert bent and any(c["knee"] == 0.0 for c in bent)
    gate = [c["gain_db"] for c in data["gate_static_gain"]]
    assert 0.0 in gate and -40.0 in gate and any(-40.0 < g < 0.0 for g in gate)
    limiter = [c["gain_db"] for c in data["limiter_static_gain"]]
    assert 0.0 in limiter and min(limiter) < -10
    capped = [c for c in data["deesser_frequency"] if c["hz"] < c["frequency_hz"] - 1]
    assert capped, "a rate that cannot reach the frequency asked for"


if __name__ == "__main__":
    FIXTURE.write_text(_text(), encoding="utf-8")
    print(f"wrote {FIXTURE}")
