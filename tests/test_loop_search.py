"""Loop candidate search (backend/loop_search.py, ADR 0030) and its route."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from featherfoley.config import StudioConfig
from featherfoley.loop_search import find_loop_candidates
from numpy.typing import NDArray

from tests.test_fx import _client

SR = 22050


def _texture(seconds: float, seed: int) -> NDArray[np.float32]:
    """Non-repeating noise with a slowly wandering level and tone."""
    rng = np.random.default_rng(seed)
    n = int(seconds * SR)
    noise = rng.standard_normal(n)
    smooth = np.convolve(noise, np.ones(8) / 8, mode="same")
    level = 0.5 + 0.3 * np.sin(np.linspace(0, 7.3, n)) * np.sin(np.linspace(0, 2.1, n))
    return (0.2 * level * (noise + 2 * smooth)).astype(np.float32)


def _tiled(period: int, copies: int, seed: int = 1) -> NDArray[np.float32]:
    """A recording repeated bit-exactly: events (decaying noise bursts) over a bed of noise."""
    rng = np.random.default_rng(seed)
    one = 0.05 * rng.standard_normal(period)
    for _ in range(6):
        at, ln = int(rng.integers(0, period - 4000)), 4000
        one[at : at + ln] += rng.standard_normal(ln) * np.exp(-np.arange(ln) / 600)
    return np.tile(one, copies).astype(np.float32)


@pytest.mark.parametrize("period", [27_219, 40_000, 51_337])
def test_repeating_source_gives_its_exact_period_first(period: int) -> None:
    audio = _tiled(period, 4)[None, :]
    found = find_loop_candidates(audio, SR, min_length=int(0.5 * SR))
    first = found.candidates[0]
    assert first.period
    assert first.end - first.start == period
    assert first.score > 0.99


def test_fixed_end_keeps_the_end_and_finds_the_period() -> None:
    period = 40_000
    audio = _tiled(period, 4)[None, :]
    end = audio.shape[1] - 12_345
    found = find_loop_candidates(
        audio, SR, mode="fixed_end", loop_end=end, min_length=int(0.5 * SR)
    )
    assert all(c.end == end for c in found.candidates)
    assert found.candidates[0].end - found.candidates[0].start == period


def test_multiples_are_not_taken_for_the_period() -> None:
    period = 30_011
    audio = _tiled(period, 6)[None, :]
    found = find_loop_candidates(audio, SR, min_length=int(0.5 * SR))
    assert found.candidates[0].end - found.candidates[0].start == period


def test_lengths_spread_over_ranges_within_the_cap() -> None:
    audio = _texture(30.0, 2)[None, :]
    found = find_loop_candidates(audio, SR, min_length=int(1.0 * SR), max_length_s=12.0)
    lengths = [(c.end - c.start) / SR for c in found.candidates]
    assert len(lengths) >= 5
    assert all(1.0 <= x <= 12.0 for x in lengths)
    assert min(lengths) < 2.5 and max(lengths) > 9.0  # short and long ranges both offered
    # No near-duplicates.
    s = sorted(lengths)
    assert all(b - a > 0.3 for a, b in zip(s, s[1:], strict=False))
    assert not any(c.period for c in found.candidates)
    assert all(0.0 <= c.score <= 1.0 for c in found.candidates)


def test_no_cap_allows_nearly_the_whole_sound() -> None:
    audio = _texture(20.0, 3)[None, :]
    capped = find_loop_candidates(audio, SR, min_length=SR, max_length_s=5.0)
    free = find_loop_candidates(audio, SR, min_length=SR, max_length_s=-1)
    assert max(c.end - c.start for c in capped.candidates) <= 5 * SR
    assert max(c.end - c.start for c in free.candidates) > 15 * SR


def test_mostly_silent_one_shot_gets_no_loop() -> None:
    audio = np.zeros(5 * SR, dtype=np.float32)
    burst = np.random.default_rng(4).standard_normal(SR // 3) * np.exp(-np.arange(SR // 3) / 2000)
    audio[SR // 10 : SR // 10 + len(burst)] = burst
    found = find_loop_candidates(audio[None, :], SR, min_length=int(1.5 * SR))
    assert found.candidates == []
    assert found.reason


def test_shorter_than_the_minimum_says_so() -> None:
    found = find_loop_candidates(_texture(2.0, 5)[None, :], SR, min_length=3 * SR)
    assert found.candidates == []
    assert found.reason and "minimum" in found.reason


def test_stereo_is_searched_as_one_sound() -> None:
    mono = _tiled(40_000, 3)
    found = find_loop_candidates(np.stack([mono, 0.5 * mono]), SR, min_length=SR // 2)
    assert found.candidates[0].end - found.candidates[0].start == 40_000


def test_config_max_length_accepts_minus_one_only_as_no_limit() -> None:
    assert StudioConfig(loop_max_length_s=-1).loop_max_length_s == -1
    assert StudioConfig().loop_max_length_s == 60
    with pytest.raises(ValueError):
        StudioConfig(loop_max_length_s=0)
    with pytest.raises(ValueError):
        StudioConfig(loop_max_length_s=-0.5)


def test_route_searches_the_chain_output(tmp_path: Path) -> None:
    client, _ = _client(tmp_path)
    audio = _tiled(20_000, 4)
    r = client.post(
        "/api/fx/sources/upload",
        params={"channels": 1, "sample_rate": SR},
        content=audio.astype("<f4").tobytes(),
    )
    sid = r.json()["source_id"]
    # Trimmed by the chain's region: positions are in the output's frames.
    region = [5_000, 5_000 + 70_000]
    r = client.post(
        "/api/fx/loop-candidates",
        json={"source_id": sid, "chain": {"region": region}, "min_length_s": 0.5},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["frames"] == 70_000 and body["sample_rate"] == SR
    first = body["candidates"][0]
    assert first["end"] - first["start"] == 20_000 and first["period"] is True
    assert 0 <= first["start"] and first["end"] <= 70_000

    r = client.post(
        "/api/fx/loop-candidates",
        json={"source_id": "nope", "chain": {}, "min_length_s": 0.5},
    )
    assert r.status_code == 404


def test_silence_and_nan_audio_return_no_loop_candidates() -> None:
    silent = np.zeros((1, SR * 4), dtype=np.float32)
    res_silent = find_loop_candidates(silent, SR, min_length=SR)
    assert res_silent.candidates == []
    assert res_silent.reason is not None

    nans = np.full((1, SR * 4), np.nan, dtype=np.float32)
    res_nan = find_loop_candidates(nans, SR, min_length=SR)
    assert res_nan.candidates == []
    assert res_nan.reason is not None


def test_a_sound_of_four_analysis_frames_is_searched_without_error() -> None:
    # 2400 samples at 48 kHz with 20 ms windows: fewer frames than the smoothing kernel.
    audio = _texture(0.05, seed=3)[None, :2400]
    result = find_loop_candidates(audio, 48_000, min_length=2, window_ms=20.0)
    assert result is not None
