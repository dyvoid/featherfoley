"""The loop bake, seam view and metrics (backend/fx/loop.py): the bake, the route and the
commands. A ramp source (src[i] = i) shows where every output sample comes from, so a seamless
loop is one whose wrap continues the source and that plays each source sample once per cycle."""

# ruff: noqa: F811  (test arguments named after the imported fixtures)

from __future__ import annotations

import json
import struct
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt
import pytest
import soundfile as sf
from featherfoley.fx.loop import (
    BakedEdges,
    bake,
    bake_edges,
    bake_range,
    clamp_region,
    crossfade_part,
    layout_for,
    loop_layout,
    overview,
    room,
    seam_metrics,
    seam_view,
    snap_region,
)
from featherfoley.fx.loop_spec import LoopSpec, Placement
from featherfoley.riff import read_chunks

from .test_cli_server import library, run, server  # noqa: F401
from .test_fx import _client

F32 = npt.NDArray[np.float32]
N, S, E, F = 2000, 600, 1400, 100
RAMP = np.arange(N, dtype=np.float32)[None, :]
SR = 22050


def _bake(mode: Placement, fade: int = F, start: int = S, end: int = E) -> tuple[Any, F32]:
    layout = loop_layout(start, end, fade, mode, N)
    return layout, bake(RAMP, layout, "linear")[0]


def test_pre_roll_fades_the_end_into_the_audio_before_s() -> None:
    lay, o = _bake("pre")
    assert lay.mode == "pre" and len(o) == E - S
    assert o[0] == S
    assert o[len(o) - F - 1] == E - F - 1  # untouched up to the fade
    # The last sample is (almost) the one before S: the wrap into S is continuous.
    assert abs(o[-1] - (S - 1)) < 5


def test_post_roll_fades_the_start_in_from_the_audio_after_e() -> None:
    lay, o = _bake("post")
    assert lay.mode == "post" and lay.fade_at_head and len(o) == E - S
    assert o[-1] == E - 1
    assert abs(o[0] - E) < 5
    assert o[F] == S + F  # untouched after the fade


def test_internal_uses_no_outside_audio_and_is_one_fade_shorter() -> None:
    lay, o = _bake("head")
    assert lay.mode == "head" and lay.head_skip == F and len(o) == E - S - F
    assert o[0] == S + F  # starts after the head, the tail's fade-in material
    assert o[len(o) - F - 1] == E - F - 1
    assert abs(o[-1] - (S + F - 1)) < 5


def test_internal_crossfades_are_at_most_half_the_region() -> None:
    lay, o = _bake("head", 600)
    assert lay.head_skip == (E - S) // 2 and len(o) == (E - S) // 2


def test_auto_takes_pre_then_post_then_internal_by_room() -> None:
    assert _bake("auto")[0].mode == "pre"
    assert _bake("auto", F, 50, 1400)[0].mode == "post"  # no room before S
    assert _bake("auto", F, 50, 1950)[0].mode == "head"  # no room on either side
    # A placement asked for without room falls back the same way.
    assert _bake("pre", F, 50, 1400)[0].mode == "post"


def test_the_crossfade_part_is_where_the_studio_draws_it() -> None:
    for mode in ("pre", "post", "head"):
        lay, o = _bake(mode)  # type: ignore[arg-type]
        part = crossfade_part(BakedEdges.of(o[None, :]), lay)[0]
        at = lay.crossfade_at
        assert len(part) == F
        # Outside the blend the baked frames are the source's own at those positions.
        if mode == "post":
            assert at == S and o[F] == at + F
        else:
            assert at == E - F and o[len(o) - F - 1] == at - 1


def test_no_fade_is_the_region_itself() -> None:
    lay, o = _bake("auto", 0)
    assert np.array_equal(o, RAMP[0, S:E])
    assert crossfade_part(BakedEdges.of(o[None, :]), lay).shape[1] == 0


def test_room_says_which_placements_fit_the_fade_asked_for() -> None:
    spec = LoopSpec(fade_ms=1000 * F / SR)
    lay = layout_for(np.zeros((1, N), np.float32), SR, 50, 1400, spec, False)
    assert room(lay, spec, SR, N) == {"pre": False, "post": True}


def test_points_clamp_into_the_sound_with_two_frames_of_loop() -> None:
    assert clamp_region(-5, 10, 100) == (0, 10)
    assert clamp_region(99, 99, 100) == (98, 100)
    assert clamp_region(40, 20, 100) == (40, 42)


def test_snapping_moves_both_points_onto_rising_zero_crossings() -> None:
    t = np.arange(4000)
    x = np.sin(2 * np.pi * t / 100).astype(np.float32)  # rising crossings at multiples of 100
    assert snap_region(x, 1230, 3170) == (1201, 3201)
    lay = layout_for(x[None, :], SR, 1230, 3170, LoopSpec(fade_ms=0), True)
    assert (lay.start, lay.end) == (1201, 3201)
    assert (layout_for(x[None, :], SR, 1230, 3170, LoopSpec(), False).start) == 1230


def test_snapping_keeps_the_sounds_own_ends_and_never_collapses_the_loop() -> None:
    t = np.arange(4000)
    x = np.sin(2 * np.pi * t / 100).astype(np.float32)
    assert snap_region(x, 0, 4000) == (0, 4000)
    # Both points nearest the same crossing: snapping would leave no loop, so it is skipped.
    assert snap_region(x, 1195, 1205) == (1195, 1205)


def test_a_crossfade_longer_than_the_loop_is_the_whole_loop() -> None:
    x = np.zeros((1, 44100), np.float32)
    lay = layout_for(x, 44100, 1000, 2000, LoopSpec(fade_ms=60000), False)
    assert lay.fade <= 1000


def test_a_continuous_wrap_scores_full_and_a_jump_scores_low() -> None:
    t = np.arange(4410)
    sine = np.sin(2 * np.pi * t / 441).astype(np.float32)[None, :]  # ten whole periods
    clean = seam_metrics(BakedEdges.of(sine), 44100)
    assert clean.step_delta < 0.02 and clean.seam_score > 0.95
    cut = seam_metrics(BakedEdges.of(sine[:, : 4410 - 110]), 44100)  # ends a quarter period early
    assert cut.step_delta > 0.9 and cut.seam_score < clean.seam_score - 0.3
    assert seam_metrics(BakedEdges.of(np.zeros((1, 4), np.float32)), 44100).seam_score == 1


def test_the_seam_view_shows_25ms_of_each_side_of_the_wrap() -> None:
    o = np.arange(44100, dtype=np.float32)[None, :]
    tail, head = seam_view(BakedEdges.of(o), 44100)
    assert len(tail) == len(head) == 1103  # 25 ms, rounded half up
    assert tail[-1] == 44099 and head[0] == 0
    short_tail, short_head = seam_view(BakedEdges.of(o[:, :100]), 44100)
    assert len(short_tail) == len(short_head) == 50


def test_any_range_of_the_bake_equals_that_part_of_the_whole() -> None:
    rng = np.random.default_rng(3)
    x = rng.standard_normal((2, N)).astype(np.float32)
    for mode in ("pre", "post", "head"):
        lay = loop_layout(S, E, F, mode, N)  # type: ignore[arg-type]
        whole = bake(x, lay, "cosine")
        for lo, hi in [(0, 10), (lay.length - F - 5, lay.length), (F - 3, F + 3), (50, 60)]:
            assert np.array_equal(bake_range(x, lay, "cosine", lo, hi), whole[:, lo:hi])


def test_a_view_from_the_edges_equals_one_from_the_whole_loop() -> None:
    rng = np.random.default_rng(4)
    x = rng.standard_normal((2, 5 * SR)).astype(np.float32)
    spec = LoopSpec(fade_ms=200)
    lay = layout_for(x, SR, SR // 2, 4 * SR, spec, False)
    edges = bake_edges(x, lay, spec.curve, SR)
    assert edges.head.shape[1] < lay.length // 2  # only the edges were baked
    whole = BakedEdges.of(bake(x, lay, spec.curve))
    assert seam_metrics(edges, SR) == seam_metrics(whole, SR)
    for a, b in zip(seam_view(edges, SR), seam_view(whole, SR), strict=True):
        assert np.array_equal(a, b)
    assert np.array_equal(crossfade_part(edges, lay), crossfade_part(whole, lay))


def test_the_overview_keeps_each_blocks_extremes() -> None:
    x = np.sin(np.arange(10000) / 7).astype(np.float32)[None, :]
    block, mins, maxs = overview(x, 100)
    assert block == 100 and mins.shape == (1, 100)
    assert mins[0, 3] == np.min(x[0, 300:400]) and maxs[0, 3] == np.max(x[0, 300:400])
    assert overview(x[:, :50], 100)[0] == 1


# ----- Route -----


def _upload(client: Any, x: F32) -> str:
    r = client.post(
        f"/api/fx/sources/upload?channels={x.shape[0]}&sample_rate={SR}",
        content=x.astype("<f4").tobytes(),
    )
    assert r.status_code == 200, r.text
    return str(r.json()["source_id"])


def _loop_body(raw: bytes) -> tuple[dict[str, Any], npt.NDArray[np.float32]]:
    n = int.from_bytes(raw[:4], "little")
    return json.loads(raw[4 : 4 + n]), np.frombuffer(raw[4 + n :], dtype="<f4")


def _tone() -> F32:
    t = np.arange(2 * SR) / SR
    x = 0.5 * np.sin(2 * np.pi * 220 * t)
    return np.stack([x, 0.5 * x]).astype(np.float32)


def test_the_route_bakes_the_chain_output(tmp_path: Path) -> None:
    client, _ = _client(tmp_path)
    x = _tone()
    sid = _upload(client, x)
    chain: dict[str, Any] = {"version": 1, "region": None, "modules": []}
    body: dict[str, Any] = {
        "source_id": sid,
        "chain": chain,
        "start": 5000,
        "end": 30000,
        "spec": {"fade_ms": 10, "placement": "auto"},
    }
    r = client.post("/api/fx/loop", json=body)
    assert r.status_code == 200, r.text
    head, rest = _loop_body(r.content)
    fade = 221  # 10 ms at 22050 Hz, half up
    assert head["frames"] == 2 * SR and head["mode"] == "pre" and head["fade"] == fade
    assert (head["start"], head["end"], head["length"]) == (5000, 30000, 25000)
    assert head["fits"] == {"pre": True, "post": True} and head["audio"] is None
    half = head["seam"]["frames"]
    ov = head["overview"]
    assert ov["at"] == 30000 - fade and ov["block"] == 1 and ov["channels"] == 2
    assert len(rest) == 2 * half + 2 * ov["channels"] * ov["blocks"]

    # Settled: snapped points and the baked audio, equal to the bake itself.
    r = client.post("/api/fx/loop?format=f32", json={**body, "snap": True, "audio": True})
    head, rest = _loop_body(r.content)
    lay = layout_for(x, SR, 5000, 30000, LoopSpec(fade_ms=10), True)
    assert (head["start"], head["end"]) == (lay.start, lay.end) != (5000, 30000)
    audio = rest[2 * head["seam"]["frames"] + 2 * 2 * head["overview"]["blocks"] :]
    assert np.array_equal(audio.reshape(2, -1), bake(x, lay, "equal-power"))
    assert head["metrics"]["seam_score"] == pytest.approx(
        seam_metrics(BakedEdges.of(bake(x, lay, "equal-power")), SR).seam_score
    )


def test_the_route_refuses_unknown_sources_and_bad_settings(tmp_path: Path) -> None:
    client, _ = _client(tmp_path)
    chain: dict[str, Any] = {"version": 1, "region": None, "modules": []}
    body: dict[str, Any] = {"source_id": "x", "chain": chain, "start": 0, "end": 10}
    assert client.post("/api/fx/loop", json=body).status_code == 404
    sid = _upload(client, _tone())
    bad = {**body, "source_id": sid, "spec": {"fade_ms": -1}}
    assert client.post("/api/fx/loop", json=bad).status_code == 422


# ----- Commands -----


def _wav(tmp_path: Path) -> Path:
    path = tmp_path / "hum.wav"
    sf.write(path, _tone().T, SR, subtype="PCM_24")
    return path


def test_loop_find_lists_suggestions(run: Any, tmp_path: Path) -> None:
    res = run("loop", "find", str(_wav(tmp_path)), "--min-length", "0.5")
    assert res.exit_code == 0, res.output
    out = json.loads(res.stdout)
    assert out["duration_s"] == 2.0 and out["candidates"]
    c = out["candidates"][0]
    assert c["number"] == 1 and c["end_s"] - c["start_s"] >= 0.5


def test_loop_write_writes_a_loop_with_loop_points(run: Any, tmp_path: Path) -> None:
    dest = tmp_path / "loops"
    res = run("loop", "write", str(_wav(tmp_path)), "--to", str(dest), "--start", "0.5",
              "--end", "1.5", "--fade", "20", "--placement", "head")  # fmt: skip
    assert res.exit_code == 0, res.output
    out = json.loads(res.stdout)
    target = dest / "hum.loop.wav"
    audio, rate = sf.read(target)
    assert rate == SR and audio.shape[1] == 2
    assert out["placement"] == "head" and out["fade_ms"] == pytest.approx(20, abs=0.1)
    assert len(audio) == round(SR * (out["end_s"] - out["start_s"])) - round(SR * 0.02)
    assert out["seam_score"] > 0.9
    smpl = read_chunks(target, (b"smpl",))[b"smpl"]
    _cue, _kind, start, end, _frac, _plays = struct.unpack_from("<6I", smpl, 36)
    assert (start, end) == (0, len(audio) - 1)


def test_loop_write_by_default_loops_the_whole_sound(run: Any, tmp_path: Path) -> None:
    res = run("loop", "write", str(_wav(tmp_path)), "--to", str(tmp_path / "o"), "--fade", "0")
    assert res.exit_code == 0, res.output
    out = json.loads(res.stdout)
    assert (out["start_s"], out["end_s"]) == (0.0, 2.0)
    assert len(sf.read(tmp_path / "o" / "hum.loop.wav")[0]) == 2 * SR


def test_loop_write_refuses_a_loop_outside_the_sound(run: Any, tmp_path: Path) -> None:
    res = run("loop", "write", str(_wav(tmp_path)), "--to", str(tmp_path / "o"),
              "--start", "5")  # fmt: skip
    assert res.exit_code != 0
    assert "inside the sound" in res.output
