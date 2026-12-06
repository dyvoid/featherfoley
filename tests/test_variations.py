"""Variations (ADR 0029): the generator, its Studio route and its command."""

# ruff: noqa: F811  (test arguments named after the imported fixtures)

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt
import pytest
from featherfoley.fx.variation_spec import VariationSpec
from featherfoley.fx.variations import (
    CEILING_DBFS,
    CURVE_BINS,
    MELODIC_STEPS,
    PEAK_BINS,
    generate,
    plan_batch,
)

from .test_cli_server import library, run, server  # noqa: F401
from .test_fx import _client

SR = 48000
F32 = npt.NDArray[np.float32]


def _hit() -> F32:
    """One second of two decaying tones, a different one per channel."""
    t = np.arange(SR) / SR
    env = np.exp(-t * 3)
    return np.stack(
        [0.5 * np.sin(2 * np.pi * 440 * t) * env, 0.3 * np.sin(2 * np.pi * 660 * t) * env]
    ).astype(np.float32)


def _rms(x: F32) -> float:
    return float(np.sqrt((x.astype(np.float64) ** 2).mean()))


def _pitch_st(y: F32, ref_hz: float) -> float:
    """The strongest frequency of `y`, in semitones from `ref_hz`."""
    n = len(y)
    mag = np.abs(np.fft.rfft(y.astype(np.float64) * np.hanning(n), 8 * n))
    return 12 * math.log2(int(np.argmax(mag)) * SR / (8 * n) / ref_hz)


# Recorded from this generator (not the former browser one, which used another random source).
GOLDEN = [
    # index, seed, semitones, frames, rms
    (0, 2267083713, 0.5258, 50400, 0.11118),
    (1, 218938924, -0.9036, 51396, 0.11744),
    (2, 2465761431, 1.1062, 48828, 0.12292),
    (3, 417616642, -0.3617, 48553, 0.11878),
]


def test_a_fixed_seed_gives_the_recorded_takes() -> None:
    takes = generate(_hit(), SR, VariationSpec(count=4), 20261206)
    got = [(t.index, t.seed, t.semitones, t.audio.shape[1], _rms(t.audio)) for t in takes]
    for (i, seed, st, frames, rms), g in zip(GOLDEN, got, strict=True):
        assert g[:2] == (i, seed)
        assert g[2] == pytest.approx(st, abs=1e-4)
        assert g[3] == frames
        assert g[4] == pytest.approx(rms, rel=1e-3)


def test_a_take_is_its_seed_and_index() -> None:
    spec = VariationSpec(count=5)
    batch = generate(_hit(), SR, spec, 99)
    again = generate(_hit(), SR, spec, 99, indices=[3])
    assert len(again) == 1 and again[0].index == 3
    assert np.array_equal(again[0].audio, batch[3].audio)
    other = generate(_hit(), SR, spec, 100, indices=[3])[0]
    assert not np.array_equal(other.audio, batch[3].audio)


def test_a_batch_spreads_its_takes_over_the_pitch_range() -> None:
    plans = plan_batch(6, 1)
    assert sorted(p.slot for p in plans) == pytest.approx([-5 / 6, -0.5, -1 / 6, 1 / 6, 0.5, 5 / 6])
    assert len({p.seed for p in plans}) == 6
    takes = generate(_hit(), SR, VariationSpec(count=6, pitch_shift=100), 1)
    semis = sorted(t.semitones for t in takes)
    # Evenly spaced slots with a little jitter: no two takes share a pitch.
    assert min(np.diff(semis)) > 0.2


@pytest.mark.parametrize("seed", range(4))
def test_the_pitch_moves_by_the_reported_semitones_and_the_length_stays(seed: int) -> None:
    spec = VariationSpec(
        count=1,
        pitch_shift=100,
        drift_amount=0,
        volume_amount=0,
        tone_spread=0,
        attack_snap=0,
        length_spread_pct=0,
        preserve_formants=False,
    )
    take = generate(_hit()[:1], SR, spec, seed)[0]
    assert take.audio.shape == (1, SR)
    assert _pitch_st(take.audio[0], 440) == pytest.approx(take.semitones, abs=0.02)


def test_length_spread_changes_the_length_but_not_the_pitch() -> None:
    spec = VariationSpec(
        count=8,
        pitch_shift=0,
        drift_amount=0,
        tone_spread=0,
        length_spread_pct=25,
        preserve_formants=False,
    )
    takes = generate(_hit()[:1], SR, spec, 5)
    ratios = [t.length_ratio for t in takes]
    assert all(0.75 <= r <= 1.25 for r in ratios)
    assert max(ratios) - min(ratios) > 0.05
    for t in takes:
        assert _pitch_st(t.audio[0], 440) == pytest.approx(0, abs=0.05)


def test_takes_never_pass_the_ceiling_and_keep_their_channels() -> None:
    loud = _hit() * 1.9
    for t in generate(loud, SR, VariationSpec(count=6, volume_amount=100, tone_spread=100), 2):
        assert t.audio.shape[0] == 2
        assert float(np.max(np.abs(t.audio))) <= 10 ** (CEILING_DBFS / 20) + 1e-6
        assert len(t.pitch_curve) == len(t.volume_curve) == CURVE_BINS
        assert len(t.peaks) == PEAK_BINS and max(t.peaks) == pytest.approx(1.0)


def test_melodic_mode_detunes_at_low_settings_and_snaps_to_scale_steps_above() -> None:
    low = generate(_hit(), SR, VariationSpec(mode="melodic", count=6, pitch_shift=40), 3)
    assert all(abs(t.semitones) < 0.35 for t in low)
    high = generate(_hit(), SR, VariationSpec(mode="melodic", count=6, pitch_shift=100), 3)
    assert all(t.semitones in MELODIC_STEPS for t in high)


def test_a_sound_too_short_to_vary_comes_back_unchanged() -> None:
    x = np.full((1, 3), 0.1, dtype=np.float32)
    take = generate(x, SR, VariationSpec(count=1), 1)[0]
    assert np.array_equal(take.audio, x)


# ----- Studio route -----


def _parse(body: bytes) -> tuple[dict[str, Any], list[F32]]:
    n = int.from_bytes(body[:4], "little")
    head = json.loads(body[4 : 4 + n])
    pos = 4 + n
    takes = []
    for t in head["takes"]:
        count = t["channels"] * t["frames"]
        if head["format"] == "f32":
            a = np.frombuffer(body, "<f4", count, pos).reshape(t["channels"], -1)
            pos += count * 4
        else:
            a = np.frombuffer(body, "<i2", count, pos).reshape(t["channels"], -1)
            a = (a * (t["scale"] / 32767)).astype(np.float32)
            pos += count * 2
        takes.append(a)
    assert pos == len(body)
    return head, takes


@pytest.mark.parametrize("fmt", ["f32", "i16"])
def test_the_route_makes_takes_of_the_chain_output(tmp_path: Path, fmt: str) -> None:
    client, fid = _client(tmp_path)
    src = client.post("/api/fx/sources/library", json={"file_id": fid}).json()
    chain = {"version": 1, "region": [0, 11025], "modules": []}
    r = client.post(
        f"/api/fx/variations?format={fmt}",
        json={
            "source_id": src["source_id"],
            "chain": chain,
            "spec": {"count": 3},
            "seed": 42,
            "base_name": "stereo.edit",
        },
    )
    assert r.status_code == 200, r.text
    head, takes = _parse(r.content)
    assert head["seed"] == 42 and head["sample_rate"] == 22050
    assert [t["name"] for t in head["takes"]] == [f"stereo.edit_var_0{i}" for i in (1, 2, 3)]
    assert all(a.shape[0] == 2 for a in takes)
    # A re-roll asks for one index under another seed; the same seed gives the same take.
    again = client.post(
        "/api/fx/variations",
        json={
            "source_id": src["source_id"],
            "chain": chain,
            "spec": {"count": 3},
            "seed": 42,
            "indices": [1],
        },
    )
    h2, t2 = _parse(again.content)
    assert [t["index"] for t in h2["takes"]] == [1]
    assert np.allclose(t2[0], takes[1], atol=2e-4 if fmt == "i16" else 0)


def test_the_route_refuses_unknown_sources_and_bad_specs(tmp_path: Path) -> None:
    client, fid = _client(tmp_path)
    chain: dict[str, Any] = {"version": 1, "region": None, "modules": []}
    r = client.post("/api/fx/variations", json={"source_id": "nope", "chain": chain})
    assert r.status_code == 404
    src = client.post("/api/fx/sources/library", json={"file_id": fid}).json()
    bad = client.post(
        "/api/fx/variations",
        json={"source_id": src["source_id"], "chain": chain, "spec": {"count": 13}},
    )
    assert bad.status_code == 422
    outside = client.post(
        "/api/fx/variations",
        json={"source_id": src["source_id"], "chain": chain, "spec": {"count": 3}, "indices": [3]},
    )
    assert outside.status_code == 422


# ----- Command -----


def test_the_command_writes_one_file_per_take(
    run: Any, library: dict[str, Any], tmp_path: Path
) -> None:
    dest = tmp_path / "takes"
    res = run(
        "variations", "generate", str(library["wind"]), "--to", str(dest), "-n", "3", "--seed", "11"
    )
    assert res.exit_code == 0, res.output
    out = json.loads(res.stdout)
    assert out["seed"] == 11 and out["count"] == 3
    stem = Path(library["wind"]).stem
    assert sorted(p.name for p in dest.iterdir()) == [f"{stem}_var_0{i}.wav" for i in (1, 2, 3)]
    assert [f["take"] for f in out["files"]] == [1, 2, 3]

    # The same seed again: the same takes, written beside the first ones, never over them.
    again = json.loads(
        run(
            "variations",
            "generate",
            str(library["wind"]),
            "--to",
            str(dest),
            "-n",
            "3",
            "--seed",
            "11",
        ).stdout
    )
    assert [f["semitones"] for f in again["files"]] == [f["semitones"] for f in out["files"]]
    assert len(list(dest.iterdir())) == 6


def test_the_command_refuses_a_bad_setting(
    run: Any, library: dict[str, Any], tmp_path: Path
) -> None:
    res = run(
        "variations", "generate", str(library["wind"]), "--to", str(tmp_path), "--pitch", "150"
    )
    assert res.exit_code == 2
