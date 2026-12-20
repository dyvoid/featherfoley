"""The hit finder (`backend/hits.py`, ADR 0038) and the `hits` command around it."""

# ruff: noqa: F811  (test arguments named after the imported fixtures)

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt
import pytest
import soundfile as sf
from featherfoley.hits import find_hits
from featherfoley.scan import compute_file_id

from .test_cli_server import library, run  # noqa: F401

SR = 48000
TAU = 0.04  # a decay of e every 40 ms: 30 dB down after TAU * ln(10 ** 1.5) = 0.138 s
TAIL_30DB_S = TAU * np.log(10**1.5)


def _take(times: list[float], amps: list[float], seconds: float = 3.0) -> npt.NDArray[np.float32]:
    """Noise bursts starting at `times`, each decaying by TAU, over a -80 dBFS noise floor."""
    rng = np.random.default_rng(1)
    x = (rng.uniform(-1, 1, round(seconds * SR)) * 1e-4).astype(np.float32)
    n = round(0.3 * SR)
    decay = np.exp(-np.arange(n) / SR / TAU)
    for t, a in zip(times, amps, strict=True):
        at = round(t * SR)
        burst = (rng.uniform(-1, 1, n) * a * decay).astype(np.float32)
        x[at : at + n] += burst[: x.size - at]
    return x[None]


def test_each_hit_is_found_with_its_cut_points_and_tail() -> None:
    times = [0.3, 0.8, 1.25, 1.9, 2.5]
    amps = [0.6, 0.6, 0.2, 0.6, 0.6]
    x = _take(times, amps)
    found = find_hits(x, SR, 0.05, 500)
    assert found.count == 5
    for hit, t, a in zip(found.hits, times, amps, strict=True):
        assert hit.start_s == pytest.approx(t, abs=0.0021)  # back to a zero crossing, <= 2 ms
        assert hit.start_s <= t + 1 / SR  # never into the attack
        assert hit.peak_dbfs == pytest.approx(20 * np.log10(a), abs=1.0)
        assert hit.tail_s == pytest.approx(TAIL_30DB_S, abs=0.01)  # its own peak, not the take's
        assert hit.tail_cut is False and hit.end_s < t + 0.2
        assert hit.attack_s <= 0.006
    # Cut points sit on zero crossings: the sample before the cut has the other sign.
    mono = x[0]
    for hit in found.hits:
        i = round(hit.start_s * SR)
        assert (mono[i - 1] <= 0) != (mono[i] <= 0)


def test_max_hits_keeps_the_loudest_in_time_order_and_places_them_as_before() -> None:
    x = _take([0.3, 0.8, 1.25, 1.9, 2.5], [0.3, 0.6, 0.2, 0.9, 0.5])
    every = find_hits(x, SR, 0.05, 500).hits
    two = find_hits(x, SR, 0.05, 2)
    assert two.count == 5
    assert two.hits == [every[1], every[3]]


def test_a_hit_before_the_last_has_died_away_is_its_own() -> None:
    t = np.arange(SR) / SR
    x = 0.5 * np.sin(2 * np.pi * 200 * t) * np.exp(-t / 0.3)
    later = round(0.4 * SR)
    x[later:] += 0.8 * np.sin(2 * np.pi * 300 * t[: SR - later]) * np.exp(-t[: SR - later] / 0.3)
    first, second = find_hits(x.astype(np.float32)[None], SR, 0.05, 500).hits
    assert first.start_s < 0.001
    assert first.tail_cut is True and first.end_s == second.start_s  # cut where the next starts
    assert 0.397 <= second.start_s <= 0.4 + 1 / SR
    assert second.tail_cut is True  # still ringing at the end of the sound


def test_min_gap_merges_close_hits_and_ripple_is_not_a_hit() -> None:
    # Two knocks 150 ms apart: two hits, unless the gap asked for is longer.
    x = _take([0.3, 0.45], [0.4, 0.6], seconds=1.0)
    assert find_hits(x, SR, 0.05, 500).count == 2
    merged = find_hits(x, SR, 0.2, 500)
    assert merged.count == 1 and merged.hits[0].peak_dbfs == pytest.approx(-4.4, abs=1.0)
    # A flam (the second 20 ms after, inside the shortest gap asked for) is one hit.
    assert find_hits(_take([0.3, 0.32], [0.4, 0.6], seconds=1.0), SR, 0.01, 500).count == 1
    # A swell then a held tone: one hit, however the 5 ms level ripples on it.
    t = np.arange(SR * 2) / SR
    swell = (0.5 * np.sin(2 * np.pi * 110 * t) * np.minimum(1, t / 0.5)).astype(np.float32)
    held = find_hits(swell[None], SR, 0.05, 500)
    assert held.count == 1 and held.hits[0].attack_s > 0.3


def test_noise_floor_held_tones_and_a_hit_at_the_first_sample() -> None:
    rng = np.random.default_rng(2)
    t = np.arange(2 * SR) / SR
    # Knocks over a loud noise floor: no hit for the floor, starts not pulled into it.
    for floor in (1e-3, 1e-2, 3e-2):
        x = _take([0.5, 1.2], [0.6, 0.6], seconds=2.0)
        x[0] += (rng.standard_normal((x.shape[1],)) * floor).astype(np.float32)
        found = find_hits(x, SR, 0.05, 500)
        assert [round(h.start_s, 2) for h in found.hits] == [0.5, 1.2], floor
    assert (
        find_hits((rng.standard_normal((1, SR)) * 0.03).astype(np.float32), SR, 0.05, 500).count
        == 0
    )
    # A held tone, however low, is no hit; one that decays is one.
    for f in (50.0, 110.0, 440.0):
        tone = (0.5 * np.sin(2 * np.pi * f * t)).astype(np.float32)[None]
        assert find_hits(tone, SR, 0.05, 500).count == 0, f
        assert find_hits(tone * np.exp(-t / 0.6).astype(np.float32), SR, 0.05, 500).count == 1, f
    # A burst at the very first sample keeps its start there.
    z = np.zeros((1, SR), dtype=np.float32)
    n = round(0.3 * SR)
    z[0, :n] = rng.uniform(-1, 1, n) * 0.5 * np.exp(-np.arange(n) / SR / 0.05)
    assert find_hits(z, SR, 0.05, 500).hits[0].start_s == 0.0


def test_a_bed_under_the_hits_moves_neither_start_nor_end() -> None:
    # Hum, a DC offset or noise 25-40 dB under the hits: starts on the onset, tails end in the bed.
    rng = np.random.default_rng(4)
    t = np.arange(2 * SR) / SR
    beds = {
        "hum": 0.03 * np.sin(2 * np.pi * 50 * t),
        "dc": np.full(t.size, 0.1),
        "noise": rng.standard_normal(t.size) * 10 ** (-30 / 20),
    }
    for name, bed in beds.items():
        x = _take([0.5, 1.2], [0.6, 0.6], seconds=2.0) + bed.astype(np.float32)
        found = find_hits(x, SR, 0.05, 500).hits
        assert [h.start_s for h in found] == pytest.approx([0.5, 1.2], abs=0.0021), name
        assert found[0].end_s < 0.8 and found[0].tail_cut is False, name


def test_hits_closer_than_the_bed_span_start_on_their_own_onset() -> None:
    # A dense take (a breaking fence): the hit before is within 100 ms, so its peak must not
    # count as the bed, or the start falls back to the valley in its ring.
    found = find_hits(_take([0.3, 0.38, 0.45], [0.5, 0.5, 0.6], seconds=1.0), SR, 0.05, 500)
    assert [h.start_s for h in found.hits] == pytest.approx([0.3, 0.38, 0.45], abs=0.0021)
    assert all(h.start_s <= t + 1 / SR for h, t in zip(found.hits, [0.3, 0.38, 0.45], strict=True))


def test_start_peak_leaves_out_an_earlier_crack_of_the_same_hit() -> None:
    # Two cracks 40 ms apart, inside the gap asked for: one hit. `first` starts at the soft
    # crack, `peak` at the loud one; ends and peaks do not move.
    x = _take([0.3, 0.34], [0.2, 0.8], seconds=1.0)
    first = find_hits(x, SR, 0.05, 500)
    peak = find_hits(x, SR, 0.05, 500, "peak")
    assert first == find_hits(x, SR, 0.05, 500, "first")  # the default
    assert first.count == peak.count == 1
    (f,), (p,) = first.hits, peak.hits
    assert f.start_s == pytest.approx(0.3, abs=0.0021)
    assert p.start_s == pytest.approx(0.34, abs=0.0021) and p.start_s <= 0.34 + 1 / SR
    assert (p.peak_s, p.end_s, p.peak_dbfs) == (f.peak_s, f.end_s, f.peak_dbfs)
    assert p.attack_s < f.attack_s
    # A single clean knock starts in the same place either way.
    one = _take([0.5], [0.6], seconds=1.0)
    assert find_hits(one, SR, 0.05, 500, "peak") == find_hits(one, SR, 0.05, 500)
    with pytest.raises(ValueError):
        find_hits(one, SR, 0.05, 500, "late")


def test_re_hits_on_a_ring_that_has_not_died_away() -> None:
    t = np.arange(2 * SR) / SR
    x = np.zeros(2 * SR)
    for at, f in ((0.1, 220.0), (0.5, 330.0), (0.9, 150.0)):
        a = round(at * SR)
        x[a:] += 0.5 * np.sin(2 * np.pi * f * t[: x.size - a]) * np.exp(-t[: x.size - a] / 0.5)
    found = find_hits(x.astype(np.float32)[None], SR, 0.05, 500)
    assert [round(h.start_s, 2) for h in found.hits] == [0.1, 0.5, 0.9]


def test_silence_bleed_and_tiny_sounds_have_no_false_hits() -> None:
    assert find_hits(np.zeros((2, SR), dtype=np.float32), SR, 0.05, 500).count == 0
    assert find_hits(np.zeros((1, 0), dtype=np.float32), SR, 0.05, 500).count == 0
    for frames in (3, round(0.03 * SR)):  # a sound trimmed to one hit is that hit
        assert find_hits(np.full((1, frames), 0.5, dtype=np.float32), SR, 0.05, 500).count == 1
    # A hit 50 dB under the loudest is bleed, left out.
    assert find_hits(_take([0.3, 1.0], [0.6, 0.002]), SR, 0.05, 500).count == 1
    # Stereo: a hit in one channel is found where it is.
    x = np.vstack([np.zeros_like(_take([0.5], [0.6])[0]), _take([0.5], [0.6])[0]])
    assert find_hits(x, SR, 0.05, 500).hits[0].start_s == pytest.approx(0.5, abs=0.0021)


# --- The command --------------------------------------------------------------------------------


def _ok(res: Any) -> Any:
    assert res.exit_code == 0, res.output
    return json.loads(res.stdout)


def test_hits_command_on_several_sounds_and_one_that_fails(
    run: Any, library: dict[str, Any], tmp_path: Path
) -> None:
    knocks = tmp_path / "knocks.wav"
    sf.write(knocks, _take([0.3, 0.8, 1.25], [0.6, 0.5, 0.4], 2.0)[0], SR, subtype="PCM_24")
    gone = tmp_path / "nope.wav"
    fid = compute_file_id(library["wind"])
    out = _ok(run("hits", str(knocks), str(gone), fid, "-n", "2"))
    assert out["count"] == 3
    take, missing, wind = out["sounds"]
    assert take["count"] == 3 and len(take["hits"]) == 2 and take["duration_s"] == 2.0
    assert [round(h["start_s"], 2) for h in take["hits"]] == [0.3, 0.8]
    assert missing["error"] and missing["hits"] == []
    assert wind["source_file_id"] == fid and wind["error"] is None
    # Every sound failing fails the call; bad options are usage errors.
    assert run("hits", str(gone)).exit_code == 3
    assert run("hits", str(knocks), "--min-gap", "0").exit_code == 2
    assert run("hits", str(knocks), "-n", "0").exit_code == 2
    assert run("hits", str(knocks), "--start", "late").exit_code == 2
    assert _ok(run("hits", str(knocks), "--start", "peak"))["sounds"][0]["count"] == 3
    # The human-readable table.
    text = run("hits", str(knocks), "--no-json")
    assert text.exit_code == 0 and "3 hit(s)" in text.output and "Start (s)" in text.output
