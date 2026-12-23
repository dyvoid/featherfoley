"""Split at pauses (backend/fx/split.py): the plan, the route and the commands."""

# ruff: noqa: F811  (test arguments named after the imported fixtures)

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt
import pytest
import soundfile as sf
from featherfoley.fx.dsp import snap_to_zero_crossing
from featherfoley.fx.split import (
    LevelEnvelope,
    ManualCut,
    PieceName,
    Segment,
    SplitPlan,
    find_pauses,
    included,
    join_layout,
    join_manual_cuts,
    join_pieces,
    level_envelope,
    outputs_audio,
    piece_names,
    segment_stems,
    snap_manual_cuts,
    split_plan,
)
from featherfoley.fx.split_spec import SplitSpec, describe_split_spec

from .test_cli_server import library, run, server  # noqa: F401
from .test_export_metadata import _cues
from .test_fx import _client

F32 = npt.NDArray[np.float32]
SR = 22050
#: Tones (start s, end s) in a 10 s sound; silence elsewhere.
TONES = [(0.5, 2.0), (3.0, 4.5), (5.3, 6.0), (7.5, 9.0)]


def _sound(tones: list[tuple[float, float]] = TONES, seconds: float = 10.0) -> F32:
    t = np.arange(int(seconds * SR)) / SR
    x = np.zeros_like(t)
    for a, b in tones:
        on = (t >= a) & (t < b)
        x[on] = 0.4 * np.sin(2 * np.pi * 330 * t[on])
    return np.stack([x, 0.5 * x]).astype(np.float32)


def _secs(segs: tuple[Segment, ...]) -> list[tuple[float, float]]:
    return [(round(s.start / SR, 2), round(s.end / SR, 2)) for s in segs]


def _near(got: list[tuple[float, float]], want: list[tuple[float, float]]) -> bool:
    """Equal within a hop (pause edges fall on 10 ms hops)."""
    flat = [v for pair in got for v in pair]
    return len(got) == len(want) and flat == pytest.approx([v for p in want for v in p], abs=0.015)


def test_the_envelope_reads_level_per_10ms_hop_of_the_loudest_channel() -> None:
    x = np.zeros((2, SR), dtype=np.float32)
    x[1, : SR // 2] = 0.5  # DC at 0.5 on the second channel: -6 dBFS
    env = level_envelope(x, SR)
    assert env.hop == 221 and env.length == SR  # 220.5 rounds up, as Math.round does
    assert len(env.db) == -(-SR // env.hop)
    assert env.db[10] == pytest.approx(-6.02, abs=0.01)
    assert env.db[-10] == -120.0  # silence floors


def test_the_envelope_of_a_long_sound_matches_the_short_way() -> None:
    rng = np.random.default_rng(3)
    x = (rng.standard_normal((1, 9000 * 221)) * 0.1).astype(np.float32)
    env = level_envelope(x, SR)
    h = 8500  # a hop in the second block
    lo = h * env.hop + (env.hop - 441) // 2
    ref = 10 * np.log10(np.mean(x[0, lo : lo + 441].astype(np.float64) ** 2))
    assert env.db[h] == pytest.approx(ref, abs=1e-3)


def test_pauses_need_the_minimum_length_except_at_the_ends() -> None:
    env = LevelEnvelope(
        db=np.array([-90, -90, -10, -90, -10, -90, -90, -90, -10, -90], dtype=np.float32),
        hop=100,
        length=1000,
        sample_rate=10000,
    )
    # 30 ms minimum: the one-hop pause inside is no cut; the head and tail always are.
    pauses = find_pauses(env, -45, 30)
    assert [(p.start, p.end) for p in pauses] == [(0, 200), (500, 800), (900, 1000)]


def test_a_sound_splits_into_a_padded_piece_per_tone() -> None:
    plan = split_plan(level_envelope(_sound(), SR), SplitSpec())
    assert _near(_secs(plan.segments), [(0.35, 2.15), (2.85, 4.65), (5.15, 6.15), (7.35, 9.15)])
    assert [c.state for c in plan.cuts] == ["cut", "cut", "cut"]


def test_padding_stops_at_the_middle_of_the_pause() -> None:
    plan = split_plan(level_envelope(_sound(), SR), SplitSpec(padding_ms=1000))
    ends = [s.end for s in plan.segments[:-1]]
    starts = [s.start for s in plan.segments[1:]]
    assert all(e <= s for e, s in zip(ends, starts, strict=True))
    assert plan.segments[0].start == 0 and plan.segments[-1].end == 10 * SR


def test_a_longer_minimum_pause_keeps_lines_together() -> None:
    # The 0.8 s pause before tone 3 is no cut at 900 ms; the others are 1.0 and 1.5 s.
    plan = split_plan(level_envelope(_sound(), SR), SplitSpec(min_pause_ms=900))
    assert len(plan.segments) == 3


def test_a_short_piece_merges_across_the_shorter_pause() -> None:
    # Tone 3 (0.7 s) is shorter than 1 s: it joins tone 2, whose pause (0.8 s) is the shorter.
    plan = split_plan(level_envelope(_sound(), SR), SplitSpec(min_piece_ms=1000))
    assert len(plan.segments) == 3
    assert [c.state for c in plan.cuts] == ["cut", "merged", "cut"]
    assert _near(_secs(plan.segments)[1:2], [(2.85, 6.15)])


def test_a_cut_joined_by_hand_holds_while_its_pause_holds_the_frame() -> None:
    env = level_envelope(_sound(), SR)
    first = split_plan(env, SplitSpec()).cuts[0]
    joined = split_plan(env, SplitSpec(), [first.at])
    assert [c.state for c in joined.cuts] == ["joined", "cut", "cut"]
    # Padding moves the pieces, not the pause: the join stays.
    assert split_plan(env, SplitSpec(padding_ms=0), [first.at]).cuts[0].state == "joined"


# ----- Rows: the ranges joined into a piece -----


def _rows(plan: SplitPlan) -> list[list[tuple[float, float]]]:
    return [[(round(r.start / SR, 2), round(r.end / SR, 2)) for r in p] for p in plan.pieces]


def test_joining_keeps_every_row_and_its_range() -> None:
    env = level_envelope(_sound(), SR)
    apart = split_plan(env, SplitSpec())
    ats = [c.at for c in apart.cuts]
    spans = [(r.start, r.end) for r in apart.rows]
    assert [len(p) for p in apart.pieces] == [1, 1, 1, 1]
    for joined, want in ((ats, [4]), (ats[:1], [2, 1, 1]), ([ats[0], ats[2]], [2, 2])):
        plan = split_plan(env, SplitSpec(), joined)
        assert [(r.start, r.end) for r in plan.rows] == spans
        assert [len(p) for p in plan.pieces] == want
    # A piece runs from its first row to its last, the pause between them included.
    assert plan.segments[0] == Segment(spans[0][0], spans[1][1])
    # Each row but the last names the cut that joins it with the next.
    assert [[c.at for c in r.link] for r in plan.rows] == [[ats[0]], [ats[1]], [ats[2]], []]


def test_pieces_merged_for_their_length_stay_one_row() -> None:
    env = level_envelope(_sound(), SR)
    spec = SplitSpec(min_piece_ms=1000)  # tone 3 merges into tone 2
    first = split_plan(env, spec).cuts[0].at
    plan = split_plan(env, spec, [first])
    assert [c.state for c in plan.cuts] == ["joined", "merged", "cut"]
    assert [len(p) for p in plan.pieces] == [2, 1]
    assert _near(_rows(plan)[0], [(0.35, 2.15), (2.85, 6.15)])


#: A long sound, a short one that merges into it, and a long one: "slam", "tick", "creak".
SHORT_BETWEEN = [(0.5, 2.0), (2.8, 3.0), (4.2, 6.0)]


@pytest.mark.parametrize(
    "tones", [SHORT_BETWEEN, [(10 - b, 10 - a) for a, b in SHORT_BETWEEN[::-1]]]
)
def test_joining_next_to_a_merged_short_piece_keeps_both_pieces_whole(
    tones: list[tuple[float, float]],
) -> None:
    env = level_envelope(_sound(tones), SR)
    # Longer than the tick with its pause to the creak, so the order of merging would show.
    spec = SplitSpec(min_piece_ms=1000)
    apart = split_plan(env, spec)
    assert len(apart.segments) == 2 and sorted(c.state for c in apart.cuts) == ["cut", "merged"]
    at = next(c.at for c in apart.cuts if c.state == "cut")
    plan = split_plan(env, spec, [at])
    assert plan.segments == (Segment(apart.segments[0].start, apart.segments[1].end),)
    assert [(r.start, r.end) for r in plan.rows] == [(s.start, s.end) for s in apart.segments]
    # A cut dragged away regroups nothing either.
    assert split_plan(env, spec, [], [], [at]).segments == plan.segments


def test_a_join_never_changes_the_rows() -> None:
    rng = np.random.default_rng(8)
    for _ in range(60):
        gaps, lengths = rng.uniform(0.65, 1.2, 7), rng.uniform(0.1, 0.9, 7)
        starts = np.cumsum(gaps) + np.concatenate(([0.0], np.cumsum(lengths)[:-1]))
        tones = [(float(a), float(a + n)) for a, n in zip(starts, lengths, strict=True)]
        env = level_envelope(_sound(tones, 16.0), SR)
        spec = SplitSpec(min_piece_ms=600)
        apart = split_plan(env, spec)
        joined = [c.at for c in apart.cuts if rng.random() < 0.5]
        plan = split_plan(env, spec, joined)
        assert [(r.start, r.end) for r in plan.rows] == [(r.start, r.end) for r in apart.rows]
        joins = sum(c.state == "cut" and c.at in joined for c in apart.cuts)
        assert len(plan.segments) == len(apart.segments) - joins


def test_a_moved_cut_is_no_join_and_makes_no_row() -> None:
    env = level_envelope(_sound(), SR)
    at = split_plan(env, SplitSpec()).cuts[0].at
    plan = split_plan(env, SplitSpec(), [], [ManualCut(1, int(3.5 * SR))], [at])
    assert [c.state for c in plan.cuts] == ["moved", "manual", "cut", "cut"]
    assert [len(p) for p in plan.pieces] == [1, 1, 1, 1]
    assert _near(_secs(plan.segments)[:2], [(0.35, 3.5), (3.5, 4.65)])
    # Moved wins over an older join of the same pause.
    assert split_plan(env, SplitSpec(), [at], [], [at]).cuts[0].state == "moved"


def test_a_cut_by_hand_can_be_joined_and_keeps_its_place() -> None:
    env = level_envelope(_sound(), SR)
    apart = split_plan(env, SplitSpec(), [], [ManualCut(7, SR)])
    plan = split_plan(env, SplitSpec(), [], [ManualCut(7, SR, joined=True)])
    assert [(c.state, c.id) for c in plan.cuts][0] == ("joined", 7)
    assert [(r.start, r.end) for r in plan.rows] == [(r.start, r.end) for r in apart.rows]
    assert [len(p) for p in plan.pieces] == [2, 1, 1, 1]
    # The file is the one there would be without the cut.
    assert plan.segments == split_plan(env, SplitSpec()).segments


def test_a_cut_by_hand_in_a_joined_pause_takes_over_from_the_join() -> None:
    env = level_envelope(_sound(), SR)
    apart = split_plan(env, SplitSpec())
    at = apart.cuts[0].at
    hand = at + 50  # in the pause, outside both pieces' padding
    # Not joined: listed with the pause's cut, so joining the rows joins both.
    plan = split_plan(env, SplitSpec(), [], [ManualCut(1, hand)])
    assert plan.segments == apart.segments
    assert [c.at for c in plan.rows[0].link] == [at, hand]
    # Only the pause joined: the cut by hand splits, exactly where it is.
    plan = split_plan(env, SplitSpec(), [at], [ManualCut(1, hand)])
    assert plan.segments[0].end == hand == plan.segments[1].start
    assert [c.id for c in plan.rows[0].link] == [1]
    # Both joined: one piece, its rows as they were.
    plan = split_plan(env, SplitSpec(), [at], [ManualCut(1, hand, joined=True)])
    assert [(r.start, r.end) for r in plan.rows] == [(r.start, r.end) for r in apart.rows]
    assert [len(p) for p in plan.pieces] == [2, 1, 1]


def test_the_files_are_the_ones_a_plain_cut_of_the_joined_sound_gives() -> None:
    """Rows only describe a piece: whatever is joined, the files are the joined pieces cut at
    every unjoined cut by hand, as before there were rows."""
    env = level_envelope(_sound(), SR)
    rng = np.random.default_rng(5)
    ats = [c.at for c in split_plan(env, SplitSpec()).cuts]
    for _ in range(300):
        spec = SplitSpec(
            padding_ms=float(rng.choice([0, 150, 1000])),
            min_piece_ms=float(rng.choice([0, 400, 1000])),
        )
        joined = [a for a in ats if rng.random() < 0.5]
        moved = [a for a in ats if rng.random() < 0.2]
        hand = [
            ManualCut(i, int(at), bool(rng.random() < 0.4))
            for i, at in enumerate(rng.choice(10 * SR - 1, 6, replace=False) + 1)
        ]
        plan = split_plan(env, spec, joined, hand, moved)
        want: list[Segment] = []
        for seg in split_plan(env, spec, [*joined, *moved]).segments:
            start = seg.start
            for at in sorted(m.at for m in hand if not m.joined):
                if start < at < seg.end:
                    want.append(Segment(start, at))
                    start = at
            want.append(Segment(start, seg.end))
        assert list(plan.segments) == want
        # Rows run in order, never overlap or empty, and all but the last can be joined on.
        assert all(r.start < r.end for r in plan.rows)
        assert all(a.end <= b.start for a, b in zip(plan.rows, plan.rows[1:], strict=False))
        assert all(r.link for r in plan.rows[:-1]) and not plan.rows[-1].link
        # What a row's link holds is what joins it: all joined exactly when the piece goes on.
        for a, b in zip(plan.rows, plan.rows[1:], strict=False):
            assert (a.piece == b.piece) == all(c.state == "joined" for c in a.link)


def test_a_join_by_time_finds_the_cut_by_hand_near_it() -> None:
    cuts = [ManualCut(1, 1000), ManualCut(2, 1040), ManualCut(3, 5000)]
    got = join_manual_cuts(cuts, [1030, 5000 + round(SR * 0.005) + 1], SR)
    assert [c.joined for c in got] == [False, True, False]
    assert join_manual_cuts([], [5], SR) == []


def test_cuts_by_hand_split_exactly_and_are_listed_in_order() -> None:
    env = level_envelope(_sound(), SR)
    plan = split_plan(env, SplitSpec(), [], [ManualCut(7, SR), ManualCut(8, int(2.5 * SR))])
    assert plan.segments[0].end == SR
    assert plan.segments[1].start == SR
    # The one in a pause splits nothing but is listed, to be moved or removed.
    assert len(plan.segments) == 5
    assert [(c.state, c.id) for c in plan.cuts][:3] == [("manual", 7), ("manual", 8), ("cut", None)]


def test_cuts_by_hand_land_on_a_zero_crossing_and_never_twice_on_one() -> None:
    x = _sound()
    near = int(1.0 * SR) + 7
    snapped = snap_manual_cuts(x, SR, [ManualCut(1, near), ManualCut(2, near + 1), ManualCut(3, 0)])
    assert [c.id for c in snapped] == [1]  # the second lands on the same frame; 0 is outside
    at = snapped[0].at
    assert abs(at - near) <= round(SR * 0.005)
    assert (x[0, at - 1] <= 0 < x[0, at]) or (x[0, at - 1] >= 0 > x[0, at])


def test_a_zero_crossing_snap_takes_the_nearest_and_the_earlier_on_a_tie() -> None:
    ch = np.array([1, 1, -1, -1, -1, -1, 1, 1], dtype=np.float32)
    assert snap_to_zero_crossing(ch, 3.6, 3, "any") == 2  # 2 and 6 are both 2 away
    assert snap_to_zero_crossing(ch, 4.6, 3, "any") == 6
    assert snap_to_zero_crossing(ch, 3, 3, "rising") == 6
    assert snap_to_zero_crossing(ch, 4, 3, "falling") == 2
    assert snap_to_zero_crossing(np.ones(8, dtype=np.float32), 4, 3, "any") == 4


def test_a_left_out_piece_is_cut_out_of_the_one_file_with_its_pause() -> None:
    x = _sound()
    plan = split_plan(level_envelope(x, SR), SplitSpec())
    segs = plan.segments
    keep = included(segs, [(segs[1].start + segs[1].end) // 2])
    assert keep == [True, False, True, True]
    layout = join_layout(segs, keep, x.shape[1])
    removed = segs[2].start - segs[1].start
    assert layout.cut and layout.length == x.shape[1] - removed
    assert layout.starts == (segs[0].start, segs[2].start - removed, segs[3].start - removed)
    joined = join_pieces(x, layout)
    assert joined.shape == (2, layout.length)
    assert np.array_equal(joined[:, layout.starts[1] :], x[:, segs[2].start :])
    # Nothing left out: the sound as it is.
    whole = join_layout(segs, [True] * 4, x.shape[1])
    assert not whole.cut and join_pieces(x, whole) is x


def test_piece_names_get_a_third_digit_past_99() -> None:
    assert segment_stems("take", 2) == ["take_01", "take_02"]
    assert segment_stems("take", 120)[-1] == "take_120"
    assert segment_stems("take", 120)[0] == "take_001"


def test_the_registry_serves_each_setting_with_its_range() -> None:
    d = describe_split_spec()
    assert d["min_pause_ms"] == {"default": 600, "min": 100, "max": 3000}
    assert set(d) == set(SplitSpec.model_fields)


# ----- Route -----


def _upload(client: Any, x: F32) -> str:
    r = client.post(
        f"/api/fx/sources/upload?channels={x.shape[0]}&sample_rate={SR}",
        content=x.astype("<f4").tobytes(),
    )
    assert r.status_code == 200, r.text
    return str(r.json()["source_id"])


def test_the_route_plans_the_chain_output(tmp_path: Path) -> None:
    client, _ = _client(tmp_path)
    sid = _upload(client, _sound())
    chain: dict[str, Any] = {"version": 1, "region": None, "modules": []}
    body: dict[str, Any] = {"source_id": sid, "chain": chain, "base_name": "line"}
    r = client.post("/api/fx/split", json=body)
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["frames"] == 10 * SR and j["sample_rate"] == SR
    assert [p["name"] for p in j["pieces"]] == ["line_01", "line_02", "line_03", "line_04"]
    assert all(p["included"] for p in j["pieces"]) and not j["joined"]["cut"]

    # A join, a cut by hand (snapped) and a left-out piece, all in one request.
    first = j["cuts"][0]["at"]
    second = j["pieces"][1]
    r = client.post(
        "/api/fx/split",
        json={
            **body,
            "joined_at": [first],
            "manual_cuts": [{"id": 4, "at": SR + 3}],
            "left_out_at": [(second["start"] + second["end"]) // 2],
        },
    )
    j2 = r.json()
    states = [(c["state"], c["id"]) for c in j2["cuts"]]
    assert states[:2] == [("manual", 4), ("joined", None)]
    assert abs(j2["cuts"][0]["at"] - (SR + 3)) <= round(SR * 0.005)
    assert [p["included"] for p in j2["pieces"]] == [True, False, True, True]
    assert j2["joined"]["cut"] and len(j2["joined"]["starts"]) == 3
    # Every row: its piece, and the cuts between it and the next one.
    assert [r["piece"] for r in j2["rows"]] == [0, 1, 1, 2, 3]
    assert [r["link"] for r in j2["rows"]] == [[0], [1], [2], [3], []]

    # The cut by hand joined, the first pause's cut moved away.
    r = client.post(
        "/api/fx/split",
        json={
            **body,
            "moved_at": [first],
            "manual_cuts": [{"id": 4, "at": SR + 3, "joined": True}],
        },
    )
    j3 = r.json()
    assert [c["state"] for c in j3["cuts"]] == ["joined", "moved", "cut", "cut"]
    assert [r["piece"] for r in j3["rows"]] == [0, 0, 1, 2]


def test_the_route_refuses_unknown_sources_and_bad_settings(tmp_path: Path) -> None:
    client, _ = _client(tmp_path)
    chain: dict[str, Any] = {"version": 1, "region": None, "modules": []}
    assert client.post("/api/fx/split", json={"source_id": "x", "chain": chain}).status_code == 404
    sid = _upload(client, _sound())
    bad = client.post(
        "/api/fx/split", json={"source_id": sid, "chain": chain, "spec": {"threshold_db": 0}}
    )
    assert bad.status_code == 422


# ----- Commands -----


def _wav(tmp_path: Path) -> Path:
    path = tmp_path / "session.wav"
    sf.write(path, _sound().T, SR, subtype="PCM_24")
    return path


def test_split_plan_lists_pieces_and_cuts(run: Any, tmp_path: Path) -> None:
    res = run("split", "plan", str(_wav(tmp_path)), "--min-pause", "900")
    assert res.exit_code == 0, res.output
    out = json.loads(res.stdout)
    assert out["count"] == 3
    assert [p["name"] for p in out["pieces"]] == ["session_01", "session_02", "session_03"]
    assert out["pieces"][0]["start_s"] == pytest.approx(0.35, abs=0.01)
    # Joining the first cut by its time leaves two.
    at = out["cuts"][0]["at_s"]
    joined = json.loads(run("split", "plan", str(_wav(tmp_path)), "--min-pause", "900",
                            "--join", str(at)).stdout)  # fmt: skip
    assert joined["count"] == 2 and joined["cuts"][0]["state"] == "joined"
    # One file, numbered and named as before, listing what was joined into it.
    whole, last = joined["pieces"]
    assert (whole["name"], last["name"]) == ("session_01", "session_02")
    assert [r["start_s"] for r in whole["ranges"]] == [p["start_s"] for p in out["pieces"][:2]]
    assert whole["end_s"] == whole["ranges"][-1]["end_s"] == out["pieces"][1]["end_s"]
    assert len(last["ranges"]) == 1


def test_split_joins_a_cut_placed_by_time(run: Any, tmp_path: Path) -> None:
    wav = str(_wav(tmp_path))
    out = json.loads(run("split", "plan", wav, "--cut", "1.0003", "--join", "1.0003").stdout)
    assert out["count"] == 4 and out["cuts"][0]["state"] == "joined"
    assert len(out["pieces"][0]["ranges"]) == 2
    # The rounded time the plan lists works as well.
    again = run("split", "plan", wav, "--cut", "1.0003", "--join", str(out["cuts"][0]["at_s"]))
    assert json.loads(again.stdout) == out


def test_split_join_and_cut_in_one_pause_puts_the_cut_there(run: Any, tmp_path: Path) -> None:
    wav = str(_wav(tmp_path))
    plain = json.loads(run("split", "plan", wav).stdout)
    at = str(plain["cuts"][0]["at_s"])
    out = json.loads(run("split", "plan", wav, "--join", at, "--cut", at).stdout)
    assert out["count"] == plain["count"]
    assert out["pieces"][0]["end_s"] == out["pieces"][1]["start_s"]


def test_split_write_writes_a_file_per_piece_and_leaves_out_what_it_is_told(
    run: Any, tmp_path: Path
) -> None:
    dest = tmp_path / "pieces"
    res = run(
        "split", "write", str(_wav(tmp_path)), "--to", str(dest), "--leave-out", "2", "--cut", "1.0"
    )
    assert res.exit_code == 0, res.output
    out = json.loads(res.stdout)
    names = sorted(p.name for p in dest.iterdir())
    # The cut at 1 s makes five pieces; the names keep their numbers with piece 2 left out.
    assert names == ["session_01.wav", "session_03.wav", "session_04.wav", "session_05.wav"]
    assert out["count"] == 4 and [p["number"] for p in out["pieces"]] == [1, 3, 4, 5]
    first, rate = sf.read(dest / "session_01.wav")
    assert rate == SR and first.shape[1] == 2
    assert len(first) / SR == pytest.approx(1.0 - 0.35, abs=0.01)
    assert sf.info(dest / "session_01.wav").subtype == "PCM_24"


def test_split_write_one_file_has_a_marker_per_piece(run: Any, tmp_path: Path) -> None:
    dest = tmp_path / "out"
    res = run("split", "write", str(_wav(tmp_path)), "--to", str(dest), "--one-file",
              "--leave-out", "3")  # fmt: skip
    assert res.exit_code == 0, res.output
    target = dest / "session.split.wav"
    audio, _ = sf.read(target)
    assert len(audio) < 10 * SR  # piece 3 and its pause are cut out
    cues = _cues(target)
    assert [label for _, label in cues] == ["session_01", "session_02", "session_04"]
    assert cues[0][0] == pytest.approx(0.35 * SR, abs=0.015 * SR)


def test_split_write_refuses_a_piece_that_is_not_there(run: Any, tmp_path: Path) -> None:
    res = run("split", "write", str(_wav(tmp_path)), "--to", str(tmp_path / "o"),
              "--leave-out", "9")  # fmt: skip
    assert res.exit_code != 0
    assert "No piece 9" in res.output


# ----- Fades -----


def test_no_fade_leaves_pieces_as_cut(run: Any, tmp_path: Path) -> None:
    dest = tmp_path / "plain"
    assert run("split", "write", str(_wav(tmp_path)), "--to", str(dest), "--no-fade").exit_code == 0
    audio, _ = sf.read(dest / "session_01.wav")
    src, _ = sf.read(_wav(tmp_path))
    start = round(0.35 * SR)
    assert np.allclose(audio[:200], src[start : start + 200], atol=1e-5)


def test_split_write_fades_each_piece_edge(run: Any, tmp_path: Path) -> None:
    plain = tmp_path / "plain"
    faded = tmp_path / "faded"
    wav = str(_wav(tmp_path))
    assert (
        run("split", "write", wav, "--to", str(plain), "--padding", "0", "--no-fade").exit_code == 0
    )
    res = run("split", "write", wav, "--to", str(faded), "--padding", "0", "--fade-ms", "20")
    assert res.exit_code == 0, res.output
    a, _ = sf.read(plain / "session_01.wav")
    b, _ = sf.read(faded / "session_01.wav")
    n = round(0.020 * SR)
    # Silent at both ends, the middle untouched, the same length.
    assert len(a) == len(b)
    assert abs(b[0]).max() < 0.02 * max(abs(a[:n]).max(), 1e-9) + 1e-3
    assert abs(b[-1]).max() < 1e-3
    assert np.allclose(a[n:-n], b[n:-n], atol=1e-5)


def test_one_file_fades_only_where_a_piece_was_cut_out(tmp_path: Path) -> None:
    from featherfoley.fx.split import JoinLayout, join_pieces

    audio = np.ones((1, 1000), dtype=np.float32)
    # Span 2 runs on from span 1 (no cut); span 3 starts after a gap.
    layout = JoinLayout(((0, 300), (300, 600), (800, 1000)), (0, 300, 600), True, 800)
    spec = SplitSpec(fade=True, fade_ms=10)
    out = join_pieces(audio, layout, spec, 10_000)  # 10 ms = 100 samples
    assert out[0, 0] == 1 and out[0, 299] == 1 and out[0, 300] == 1  # file start, joins run on
    assert out[0, 599] < 0.1 and out[0, 600] < 0.1  # the cut out of the middle fades both sides
    assert out[0, 799] == 1  # the end of the file stays


def test_fade_never_exceeds_half_a_short_piece() -> None:
    from featherfoley.fx.split import fade_edges

    out = fade_edges(np.ones((1, 100), dtype=np.float32), 10_000, SplitSpec(fade=True, fade_ms=500))
    assert out[0, 0] < 0.05 and out[0, -1] < 0.05 and out[0, 50] > 0.9


# ----- Piece names -----

SEGS = (Segment(0, 100), Segment(100, 200), Segment(200, 300))


def test_a_piece_without_a_name_keeps_its_numbered_default() -> None:
    assert piece_names(SEGS, "talk") == ["talk_01", "talk_02", "talk_03"]
    assert piece_names(SEGS, "talk", [PieceName(150, "Hello")]) == ["talk_01", "Hello", "talk_03"]


def test_a_name_stays_with_the_piece_holding_its_frame_when_pieces_move() -> None:
    named = [PieceName(150, "Hello")]
    moved = (Segment(0, 120), Segment(120, 260), Segment(260, 300))
    assert piece_names(moved, "talk", named) == ["talk_01", "Hello", "talk_03"]
    # The piece it was on is gone: the name goes with the one that now holds the frame.
    fewer = (Segment(0, 180), Segment(180, 300))
    assert piece_names(fewer, "talk", named) == ["Hello", "talk_02"]
    # A frame outside every piece names nothing.
    assert piece_names(SEGS, "talk", [PieceName(300, "x"), PieceName(-1, "y")]) == [
        "talk_01",
        "talk_02",
        "talk_03",
    ]


def test_names_are_made_safe_as_filenames() -> None:
    got = piece_names(
        SEGS,
        "talk",
        [PieceName(10, 'a/b:c*"d?.WAV'), PieceName(110, "CON"), PieceName(210, " ?? ")],
    )
    assert got == ["abcd", "_CON", "talk_03"]
    assert len(piece_names(SEGS, "talk", [PieceName(10, "x" * 300)])[0]) == 120


def test_repeated_names_are_numbered_and_never_hide_another_piece() -> None:
    got = piece_names(
        SEGS, "talk", [PieceName(10, "hi"), PieceName(110, "HI"), PieceName(210, "hi")]
    )
    assert got == ["hi", "HI_2", "hi_3"]
    # A name by hand wins over a default of the same name.
    assert piece_names(SEGS, "talk", [PieceName(210, "talk_01")]) == [
        "talk_01_2",
        "talk_02",
        "talk_01",
    ]
    # Two names in one piece: the earlier one.
    assert piece_names(SEGS, "talk", [PieceName(50, "b"), PieceName(20, "a")])[0] == "a"


def test_the_route_names_pieces_and_the_output_carries_the_names(tmp_path: Path) -> None:
    client, _ = _client(tmp_path)
    sid = _upload(client, _sound())
    chain: dict[str, Any] = {"version": 1, "region": None, "modules": []}
    body: dict[str, Any] = {"source_id": sid, "chain": chain, "base_name": "line"}
    pieces = client.post("/api/fx/split", json=body).json()["pieces"]
    mid = (pieces[1]["start"] + pieces[1]["end"]) // 2
    body["names"] = [{"at": mid, "name": "door/slam"}]
    j = client.post("/api/fx/split", json=body).json()
    assert [p["name"] for p in j["pieces"]] == ["line_01", "doorslam", "line_03", "line_04"]
    out = client.post("/api/fx/split/output", json={**body, "one_file": False})
    head_len = int.from_bytes(out.content[:4], "little")
    described = json.loads(out.content[4 : 4 + head_len])["outputs"]
    assert [o["name"] for o in described] == ["line_01", "doorslam", "line_03", "line_04"]


def test_split_plan_and_write_take_names_by_piece_number(run: Any, tmp_path: Path) -> None:
    wav = str(_wav(tmp_path))
    out = json.loads(run("split", "plan", wav, "--name", "2=Door slam").stdout)
    assert [p["name"] for p in out["pieces"]] == [
        "session_01",
        "Door slam",
        "session_03",
        "session_04",
    ]
    dest = tmp_path / "named"
    res = run(
        "split", "write", wav, "--to", str(dest), "--name", "2=Door slam", "--name", "4=Door slam"
    )
    assert res.exit_code == 0, res.output
    assert sorted(p.name for p in dest.iterdir()) == [
        "Door slam.wav",
        "Door slam_2.wav",
        "session_01.wav",
        "session_03.wav",
    ]


def test_one_file_marker_labels_are_the_names(run: Any, tmp_path: Path) -> None:
    dest = tmp_path / "out"
    res = run("split", "write", wav := str(_wav(tmp_path)), "--to", str(dest), "--one-file",
              "--name", "1=intro", "--leave-out", "3")  # fmt: skip
    assert res.exit_code == 0, res.output
    assert [label for _, label in _cues(dest / "session.split.wav")] == [
        "intro",
        "session_02",
        "session_04",
    ]
    assert wav


def test_a_name_for_a_piece_that_is_not_there_is_refused(run: Any, tmp_path: Path) -> None:
    res = run("split", "plan", str(_wav(tmp_path)), "--name", "9=x")
    assert res.exit_code != 0 and "No piece 9" in res.output
    res = run("split", "plan", str(_wav(tmp_path)), "--name", "nonsense")
    assert res.exit_code != 0


# ----- Nothing to write -----


def test_writing_with_every_piece_left_out_is_a_clear_error(tmp_path: Path) -> None:
    x = _sound()
    env = level_envelope(x, SR)
    plan = split_plan(env, SplitSpec(), [], [])
    middles = [(s.start + s.end) // 2 for s in plan.segments]
    for one_file in (True, False):
        with pytest.raises(ValueError, match="No pieces to write"):
            outputs_audio(env, x, SplitSpec(), [], [], middles, "a", one_file)

    client, _ = _client(tmp_path)
    sid = _upload(client, x)
    chain: dict[str, Any] = {"version": 1, "region": None, "modules": []}
    r = client.post(
        "/api/fx/split/output",
        json={
            "source_id": sid,
            "chain": chain,
            "base_name": "a",
            "one_file": True,
            "left_out_at": middles,
        },
    )
    assert r.status_code == 422 and "No pieces to write" in r.text


def test_one_file_fades_a_cut_at_either_end_of_the_file() -> None:
    from featherfoley.fx.split import JoinLayout

    audio = np.ones((1, 1000), dtype=np.float32)
    spec = SplitSpec(fade=True, fade_ms=10)  # 100 samples at 10 kHz
    # The first piece left out: the output starts at a cut, 300 frames in.
    first_out = JoinLayout(((300, 1000),), (0,), True, 700)
    assert join_pieces(audio, first_out, spec, 10_000)[0, 0] < 0.1
    # The last piece left out: the output ends at a cut, 600 frames in.
    last_out = JoinLayout(((0, 600),), (0,), True, 600)
    assert join_pieces(audio, last_out, spec, 10_000)[0, -1] < 0.1
