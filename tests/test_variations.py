"""Variations (ADR 0035): the generator, its Studio route and its command."""

# ruff: noqa: F811  (test arguments named after the imported fixtures)

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt
import pytest
import typer
from featherfoley.cli import app
from featherfoley.fx.variation_spec import VariationSpec
from featherfoley.fx.variations import (
    CEILING_DBFS,
    CURVE_BINS,
    DIMS,
    HIT_MS,
    find_hit,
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


def _all_off(**kw: Any) -> VariationSpec:
    """A spec that varies only what `kw` turns on."""
    base: dict[str, Any] = {
        "pitch_cents": 0,
        "movement_cents": 0,
        "level_db": 0,
        "tone_db": 0,
        "attack_db": 0,
        "timing_ms": 0,
        "tail_pct": 0,
    }
    return VariationSpec(**{**base, **kw})


def test_a_take_is_its_seed_and_index() -> None:
    spec = VariationSpec(count=5)
    batch = generate(_hit(), SR, spec, 99)
    again = generate(_hit(), SR, spec, 99, indices=[3])
    assert len(again) == 1 and again[0].index == 3
    assert np.array_equal(again[0].audio, batch[3].audio)
    other = generate(_hit(), SR, spec, 100, indices=[3])[0]
    assert not np.array_equal(other.audio, batch[3].audio)


@pytest.mark.parametrize("count", [2, 6, 12])
def test_a_batch_fills_every_setting_evenly_and_stays_in_range(count: int) -> None:
    plans = plan_batch(count, 1)
    assert len({p.seed for p in plans}) == count
    for d in range(len(DIMS)):
        values = sorted(p.slots[d] for p in plans)
        assert all(-1 <= v <= 1 for v in values)
        # One take per stratum: each setting is spread over its whole range, none clumps.
        strata = [int((v + 1) / 2 * count - 1e-9) for v in values]
        assert strata == list(range(count))


def test_the_batch_design_keeps_takes_apart() -> None:
    plans = plan_batch(6, 3)
    pts = np.array([p.slots for p in plans])
    gaps = [np.linalg.norm(a - b) for i, a in enumerate(pts) for b in pts[i + 1 :]]
    assert min(gaps) > 0.5


def test_settings_stay_inside_their_ranges() -> None:
    spec = VariationSpec(count=12, pitch_cents=300, level_db=3, tone_db=4, attack_db=5, timing_ms=6)
    for t in generate(_hit(), SR, spec, 4):
        assert abs(t.semitones) <= 3 + 1e-9
        assert abs(t.level_db) <= 3 and abs(t.tilt_db) <= 4
        assert abs(t.attack_db) <= 5 and abs(t.timing_ms) <= 6


@pytest.mark.parametrize("seed", range(3))
def test_natural_pitch_moves_pitch_and_length_together(seed: int) -> None:
    take = generate(_hit()[:1], SR, _all_off(count=1, pitch_cents=600), seed)[0]
    assert _pitch_st(take.audio[0], 440) == pytest.approx(take.semitones, abs=0.03)
    assert take.length_ratio == pytest.approx(2 ** (-take.semitones / 12), abs=0.002)


@pytest.mark.parametrize("seed", range(3))
def test_fixed_length_moves_the_pitch_and_keeps_the_length(seed: int) -> None:
    spec = _all_off(count=1, pitch_cents=600, pitch_style="fixed_length")
    take = generate(_hit()[:1], SR, spec, seed)[0]
    assert take.audio.shape == (1, SR)
    assert _pitch_st(take.audio[0], 440) == pytest.approx(take.semitones, abs=0.03)


def test_fixed_length_leaves_the_hit_unstretched() -> None:
    """The hit is resampled only: its first cycles match a plain resample of the source."""
    spec = _all_off(count=1, pitch_cents=600, pitch_style="fixed_length")
    natural = generate(_hit()[:1], SR, _all_off(count=1, pitch_cents=600), 5)[0]
    fixed = generate(_hit()[:1], SR, spec, 5)[0]
    # The join to the stretched body starts 5 ms before the hit's end (30 ms, shorter when
    # pitched up).
    head = round(0.015 * SR)
    assert np.allclose(fixed.audio[0, :head], natural.audio[0, :head], atol=1e-5)


@pytest.mark.parametrize("seed", range(3))
def test_snapped_takes_land_on_distinct_notes(seed: int) -> None:
    spec = _all_off(count=5, pitch_cents=250, snap_to_notes=True)
    takes = generate(_hit()[:1], SR, spec, seed)
    assert sorted(t.semitones for t in takes) == [-2, -1, 0, 1, 2]
    for t in takes:
        assert _pitch_st(t.audio[0], 440) == pytest.approx(t.semitones, abs=0.03)


def test_snapped_takes_share_notes_when_there_are_too_few() -> None:
    spec = _all_off(count=6, pitch_cents=100, snap_to_notes=True)
    takes = generate(_hit(), SR, spec, 1)
    assert {t.semitones for t in takes} <= {-1.0, 0.0, 1.0}


def test_with_everything_off_a_take_is_the_source() -> None:
    x = _hit()
    take = generate(x, SR, _all_off(count=1), 8)[0]
    assert np.allclose(take.audio, x, atol=1e-6)


def _noise_hit() -> F32:
    t = np.arange(SR) / SR
    rng = np.random.default_rng(0)
    return (rng.standard_normal((2, SR)) * 0.3 * np.exp(-t * 3)).astype(np.float32)


def test_tails_differ_and_hits_do_not() -> None:
    x = _noise_hit()
    a, b = generate(x, SR, _all_off(count=2, tail_pct=100), 9)
    head = round(0.025 * SR)
    assert np.allclose(a.audio[:, :head], b.audio[:, :head], atol=1e-6)
    late = slice(round(0.3 * SR), round(0.6 * SR))
    # Overlapping tails no longer match sample for sample...
    assert abs(np.corrcoef(a.audio[0, late], b.audio[0, late])[0, 1]) < 0.5
    # ...and keep their level.
    assert _rms(a.audio[:, late]) == pytest.approx(_rms(x[:, late]), rel=0.15)


def test_the_tail_keeps_a_ringing_tone_at_its_level() -> None:
    x = _hit()
    take = generate(x, SR, _all_off(count=1, tail_pct=100), 4)[0]
    late = slice(round(0.3 * SR), round(0.6 * SR))
    assert _rms(take.audio[:, late]) == pytest.approx(_rms(x[:, late]), rel=0.06)


def test_level_and_attack_change_the_level_they_report() -> None:
    spec = _all_off(count=4, level_db=3, attack_db=4)
    x = _hit()
    for t in generate(x, SR, spec, 6):
        late = slice(round(0.2 * SR), round(0.5 * SR))
        got = 20 * math.log10(_rms(t.audio[:, late]) / _rms(x[:, late]))
        assert got == pytest.approx(t.level_db, abs=0.05)
        hit = slice(0, round(0.01 * SR))
        got_hit = 20 * math.log10(_rms(t.audio[:, hit]) / _rms(x[:, hit]))
        assert got_hit == pytest.approx(t.level_db + t.attack_db, abs=0.1)


def test_takes_never_pass_the_ceiling_and_keep_their_channels() -> None:
    loud = _hit() * 1.9
    spec = VariationSpec(count=6, level_db=6, tone_db=9, attack_db=9, movement_cents=200)
    for t in generate(loud, SR, spec, 2):
        assert t.audio.shape[0] == 2
        assert np.isfinite(t.audio).all()
        assert float(np.max(np.abs(t.audio))) <= 10 ** (CEILING_DBFS / 20) + 1e-6
        assert len(t.pitch_curve) == len(t.volume_curve) == CURVE_BINS


def test_the_hit_is_found_after_a_silent_lead_in() -> None:
    x = np.concatenate([np.zeros((2, SR // 10), dtype=np.float32), _hit()], axis=1)
    onset, end = find_hit(x, SR)
    assert SR // 10 <= onset < SR // 10 + SR // 1000
    assert end == onset + round(HIT_MS * SR / 1000)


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
        "variations", "generate", str(library["wind"]), "--to", str(tmp_path), "--pitch", "1500"
    )
    assert res.exit_code == 2


def test_the_command_help_gives_each_limit() -> None:
    group: Any = typer.main.get_command(app)
    ctx = group.make_context("featherfoley", ["variations"], resilient_parsing=True)
    command = group.get_command(ctx, "variations").get_command(ctx, "generate")
    options = {p.name: p.help for p in command.params if hasattr(p, "help")}
    assert "Allowed: 1 to 12." in options["count"]
    assert "Allowed: 0 to 1200." in options["pitch"]
    assert "Allowed: 0 to 4294967295." in options["seed"]
    assert "Allowed" not in options["style"]
