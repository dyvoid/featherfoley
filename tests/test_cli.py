"""The CLI output contract (ADR 0013): JSON, UTF-8 on any console code page, exit codes, JSON
errors, input validation, and the shared command layer behind it."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from featherfoley import cli, commands
from featherfoley.commands import COMMANDS, CommandContext, CommandError, summarize_tags
from featherfoley.config import load_config
from featherfoley.indexer import run_indexer
from featherfoley.scan import compute_file_id
from featherfoley.store import SfxStore
from typer.testing import CliRunner

from .conftest import FakeEmbedder, write_sine_wav

# A name cp1252 can't encode: the class of file that crashed `search --json | ...` on Windows.
UNICODE_NAME = "door_slam_☃_ドア.wav"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture()
def library(tmp_path: Path) -> dict[str, Any]:
    root = tmp_path / "sfx"
    files = {
        "door": write_sine_wav(root / "Doors" / UNICODE_NAME, freq_hz=220.0, duration_s=1.5),
        "wind": write_sine_wav(root / "Ambience" / "forest_wind.wav", freq_hz=300.0, duration_s=2),
        "rain": write_sine_wav(root / "Ambience" / "rain_roof.wav", freq_hz=500.0, duration_s=1),
    }
    cfg_path = tmp_path / "config.toml"
    cfg_path.write_text(
        "[library]\n"
        f"roots = [{json.dumps(root.as_posix())}]\n"
        "[paths]\n"
        f"data_dir = {json.dumps((tmp_path / 'data').as_posix())}\n"
        "[embedding]\n"
        'model_id = "test/fake-clap"\n'
        # A free port, so a real server on the default port is never used by these tests.
        f"[server]\nport = {_free_port()}\n",
        encoding="utf-8",
    )
    cfg = load_config(cfg_path)
    store = SfxStore(cfg.db_dir)
    run_indexer(config=cfg, store=store, embedder=FakeEmbedder())
    return {"config_path": cfg_path, "config": cfg, "root": root, "files": files}


@pytest.fixture()
def run(library: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> Any:
    """Invoke the CLI in-process with the fake embedder; stdout is a pipe, as for an agent."""
    real_context = cli._context

    def fake_context(config_file: Path | None) -> CommandContext:
        ctx = real_context(config_file)
        ctx.embedder = FakeEmbedder()
        return ctx

    monkeypatch.setattr(cli, "_context", fake_context)
    runner = CliRunner()

    def invoke(*args: str) -> Any:
        return runner.invoke(cli.app, [*args, "-c", str(library["config_path"])])

    return invoke


def _json(result: Any) -> Any:
    return json.loads(result.stdout)


# --- Real usage: a separate process with a cp1252 pipe ------------------------------------------


def _run_process(library: dict[str, Any], *args: str) -> subprocess.CompletedProcess[bytes]:
    env = {**os.environ, "PYTHONIOENCODING": "cp1252", "PYTHONUTF8": "0", "COLUMNS": "300"}
    return subprocess.run(
        [sys.executable, "-m", "featherfoley.cli", *args, "-c", str(library["config_path"])],
        capture_output=True,
        env=env,
        timeout=120,
    )


def test_piped_output_is_utf8_json_on_a_cp1252_console(library: dict[str, Any]) -> None:
    proc = _run_process(library, "search", "door slam", "--mode", "keyword_only")
    assert proc.returncode == 0, proc.stderr.decode("utf-8", "replace")
    payload = json.loads(proc.stdout.decode("utf-8"))  # JSON without --json: stdout is a pipe
    hit = payload["searches"][0]["results"][0]
    assert hit["filename"] == UNICODE_NAME


def test_piped_table_is_utf8_on_a_cp1252_console(library: dict[str, Any]) -> None:
    proc = _run_process(library, "search", "door", "--mode", "keyword_only", "--no-json")
    assert proc.returncode == 0, proc.stderr.decode("utf-8", "replace")
    assert "☃" in proc.stdout.decode("utf-8")


def test_process_errors_are_json_on_stdout_with_the_exit_code(library: dict[str, Any]) -> None:
    proc = _run_process(library, "detail", "no-such-sound")
    assert proc.returncode == 3
    assert json.loads(proc.stdout)["error"]["code"] == "not_found"
    assert b"Sound not found" in proc.stderr


def test_process_usage_errors_are_json_too(library: dict[str, Any]) -> None:
    proc = _run_process(library, "search", "x", "--no-such-option")
    assert proc.returncode == 2
    assert json.loads(proc.stdout)["error"]["code"] == "usage"


# --- Commands -----------------------------------------------------------------------------------


def test_search_hits_are_compact_by_default_and_full_with_detail(run: Any) -> None:
    compact = _json(run("search", "forest wind", "-k", "2"))
    hit = compact["searches"][0]["results"][0]
    assert hit["filename"] == "forest_wind.wav"
    assert "tags" not in hit and "search_text" not in hit
    assert set(hit["scores"]) == {
        "rrf_score",
        "clap_score",
        "bm25_score",
        "match_level",
        "close_match",
    }
    # A text search grades the hit's audio score into 0 to 4.
    assert hit["scores"]["match_level"] in range(5)
    assert hit["scores"]["close_match"] == (hit["scores"]["match_level"] >= 2)

    full = _json(run("search", "forest wind", "-k", "2", "--detail"))
    full_hit = full["searches"][0]["results"][0]
    assert {"tags", "search_text", "root", "note"} <= set(full_hit)
    assert full_hit["filename"] == "forest_wind.wav"


def test_search_runs_several_queries_with_shared_filters(run: Any) -> None:
    res = run("search", "forest", "-q", "rain", "--mode", "keyword_only", "--max-dur", "1.2")
    assert res.exit_code == 0, res.output
    searches = _json(res)["searches"]
    assert [s["query"] for s in searches] == ["forest", "rain"]
    assert searches[0]["count"] == 0  # the forest file is 2 s long
    assert searches[1]["results"][0]["filename"] == "rain_roof.wav"


def test_unquoted_words_are_one_query(run: Any) -> None:
    searches = _json(run("search", "forest", "wind", "--mode", "keyword_only"))["searches"]
    assert [s["query"] for s in searches] == ["forest wind"]
    assert searches[0]["results"][0]["filename"] == "forest_wind.wav"


@pytest.mark.parametrize(
    ("args", "needle"),
    [
        (["search", "x", "-k", "0"], "k"),
        (["search", "x", "-k", "-3"], "k"),
        (["search", "x", "-k", "100000"], "k"),
        (["search", "   "], "empty"),
        (["search", "x", "--min-loop", "2"], "min_loop_score"),
        (["search", "x", "--min-lufs", "nan"], "min_lufs"),
        (["search", "x", "--max-dur", "inf"], "max_duration"),
        (["search", "x", "--min-dur", "3", "--max-dur", "1"], "min_duration is above"),
        (["search"], "queries"),
        (["similar", "x", "-k", "0"], "k"),
        (["similar", ""], "reference"),
    ],
)
def test_bad_arguments_exit_2_with_a_json_error(run: Any, args: list[str], needle: str) -> None:
    res = run(*args)
    assert res.exit_code == 2
    err = _json(res)["error"]
    assert err["code"] == "invalid_argument"
    assert needle in err["message"]


def test_similar_by_file_id_and_unknown_reference(run: Any, library: dict[str, Any]) -> None:
    fid = compute_file_id(library["files"]["wind"])
    res = _json(run("similar", fid, "-k", "5"))
    assert res["reference"] == fid
    assert fid not in {h["file_id"] for h in res["results"]}
    assert res["count"] == 2

    missing = run("similar", "nothing/here.wav")
    assert missing.exit_code == 3
    assert _json(missing)["error"]["code"] == "not_found"

    not_audio = run("similar", str(library["config_path"]))
    assert not_audio.exit_code == 2
    assert "Not a readable audio file" in _json(not_audio)["error"]["message"]


def test_detail_by_id_and_by_path(run: Any, library: dict[str, Any]) -> None:
    door = library["files"]["door"]
    by_id = _json(run("detail", compute_file_id(door)))
    by_path = _json(run("detail", str(door)))
    assert by_id == by_path
    assert by_id["filename"] == UNICODE_NAME
    assert by_id["status"] == "ok"
    assert by_id["chunks"]

    missing = run("detail", "nope")
    assert missing.exit_code == 3


def test_stats_json(run: Any) -> None:
    res = _json(run("stats"))
    assert res["stats"]["ok_files"] == 3
    assert res["stats"]["embedding_model"] == "test/fake-clap"
    assert "wav" in res["available_filters"]["formats"]


def test_text_mode_prints_a_table(run: Any) -> None:
    res = run("stats", "--no-json")
    assert res.exit_code == 0
    assert "Library Statistics" in res.stdout
    with pytest.raises(json.JSONDecodeError):
        json.loads(res.stdout)


def test_model_mismatch_exits_4(library: dict[str, Any]) -> None:
    cfg_path: Path = library["config_path"]
    cfg_path.write_text(
        cfg_path.read_text(encoding="utf-8").replace("test/fake-clap", "other/model"),
        encoding="utf-8",
    )
    res = CliRunner().invoke(
        cli.app, ["search", "wind", "--mode", "keyword_only", "-c", str(cfg_path)]
    )
    assert res.exit_code == 4
    assert _json(res)["error"]["code"] == "model_mismatch"

    res = CliRunner().invoke(cli.app, ["index", "-c", str(cfg_path)])
    assert res.exit_code == 4


def test_index_reports_counts_and_logs_to_stderr(run: Any, library: dict[str, Any]) -> None:
    write_sine_wav(library["root"] / "Ambience" / "new_birds.wav", freq_hz=800.0, duration_s=1)
    res = run("index")
    assert res.exit_code == 0, res.output
    out = _json(res)  # stdout is exactly one JSON document
    assert out["indexed_ok"] == 1
    assert out["unchanged"] == 3
    assert "[1/1]" in res.stderr


def test_missing_config_file_exits_3(tmp_path: Path) -> None:
    res = CliRunner().invoke(cli.app, ["stats", "-c", str(tmp_path / "none.toml")])
    assert res.exit_code == 3
    assert _json(res)["error"]["code"] == "not_found"


# --- eval ---------------------------------------------------------------------------------------


def _queries_file(tmp_path: Path, relevant: str) -> Path:
    p = tmp_path / "queries.yaml"
    p.write_text(
        f"queries:\n  - id: q1\n    query: forest wind\n    relevant: ['{relevant}']\n",
        encoding="utf-8",
    )
    return p


def test_eval_warns_when_no_query_has_a_relevant_file(run: Any, tmp_path: Path) -> None:
    qf = _queries_file(tmp_path, "**/does_not_exist*.wav")
    res = run("eval", str(qf), "-v", "keyword_only", "--output-dir", str(tmp_path / "runs"))
    assert res.exit_code == 0, res.output
    out = _json(res)
    assert out["warnings"] and "None of the 1 queries" in out["warnings"][0]
    assert "Warning" in res.stderr
    assert Path(out["report_json"]).is_file()


def test_eval_without_warnings_and_unknown_variant(run: Any, tmp_path: Path) -> None:
    qf = _queries_file(tmp_path, "**/forest_wind*.wav")
    out = _json(run("eval", str(qf), "-v", "keyword_only", "--output-dir", str(tmp_path / "r")))
    assert out["warnings"] == []
    assert out["variants"][0]["mean_recall_at_10"] == 1.0

    bad = run("eval", str(qf), "-v", "nope")
    assert bad.exit_code == 2
    assert "nope" in _json(bad)["error"]["message"]

    missing = run("eval", str(tmp_path / "none.yaml"))
    assert missing.exit_code == 3


# --- Command layer ------------------------------------------------------------------------------


def test_every_command_has_json_schemas_for_params_and_result() -> None:
    assert {"search", "similar", "detail", "stats", "index", "eval"} <= set(COMMANDS)
    for cmd in COMMANDS.values():
        assert cmd.summary
        assert cmd.params.model_json_schema()["type"] == "object"
        assert cmd.result.model_json_schema()["type"] == "object"
    hit_schemas = json.dumps(COMMANDS["search"].result.model_json_schema())
    assert "FullHit" in hit_schemas and "search_text" in hit_schemas


def test_unexpected_failures_become_internal_errors(library: dict[str, Any]) -> None:
    ctx = CommandContext(config=library["config"])

    def boom(_ctx: CommandContext, _p: Any) -> Any:
        raise RuntimeError("disk on fire")

    cmd = COMMANDS["stats"]
    COMMANDS["stats"] = commands.Command("stats", cmd.summary, cmd.params, cmd.result, boom)
    try:
        with pytest.raises(CommandError) as exc_info:
            commands.run_command("stats", ctx, {})
    finally:
        COMMANDS["stats"] = cmd
    assert exc_info.value.code == "internal"
    assert exc_info.value.exit_code == 1
    assert "disk on fire" in exc_info.value.message


def test_tags_summary_prefers_descriptive_tags() -> None:
    tags = {
        "bext_coding_history": "A=PCM,F=48000",
        "encoder": "Lavf61",
        "date": "2019",
        "ixml_track_count": "2",
        "TITLE": "Heavy wooden door slam",
        "comment": "Recorded close, 2 m",
        "ixml_category": "DOORS",
    }
    summary = summarize_tags(tags, filename="door.wav")
    assert summary.startswith("title: Heavy wooden door slam")
    assert "ixml_category: DOORS" in summary
    for junk in ("Lavf", "A=PCM", "2019", "track_count"):
        assert junk not in summary
    assert summarize_tags({"title": "door"}, filename="door.wav") == ""


def test_search_pages_sorts_and_filters_by_folder(run: Any, library: dict[str, Any]) -> None:
    ambience = (library["root"] / "Ambience").as_posix()
    args = ["search", "fmt:wav", "--folder", ambience]
    first = _json(run(*args, "-k", "1", "--sort", "duration_asc"))["searches"][0]
    second = _json(run(*args, "-k", "1", "--sort", "duration_asc", "--offset", "1"))["searches"][0]
    assert (first["total"], first["count"], second["offset"]) == (2, 1, 1)
    assert [first["results"][0]["filename"], second["results"][0]["filename"]] == [
        "rain_roof.wav",
        "forest_wind.wav",
    ]


def test_folder_filter_takes_a_relative_path(
    run: Any, library: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    # Made absolute against the working folder, as sound references are.
    monkeypatch.chdir(library["root"])
    found = _json(run("search", "fmt:wav", "--folder", "Ambience"))["searches"][0]
    assert found["total"] == 2


def test_format_eta_two_largest_units() -> None:
    assert commands.format_eta(0) == "0s"
    assert commands.format_eta(45) == "45s"
    assert commands.format_eta(750) == "12m 30s"
    assert commands.format_eta(12896) == "3h 34m"
    assert commands.format_eta(2 * 86400 + 4 * 3600 + 59) == "2d 4h"
