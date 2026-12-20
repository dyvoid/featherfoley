"""CLI3: library commands (roots, indexing, favorites, tags, notes, browse, paths, export), in
this process and through a running server, and the one-writer rule for library changes."""

# ruff: noqa: F811  (test arguments named after the imported fixtures)

from __future__ import annotations

import json
import zipfile
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from featherfoley import cli
from featherfoley.commands import (
    COMMANDS,
    CommandContext,
    CommandError,
    parse_params,
    run_command,
)
from featherfoley.config import load_config
from featherfoley.scan import compute_file_id
from featherfoley.store import SfxStore, UserDataRecord

from .conftest import FakeEmbedder, write_sine_wav

# The server tests' library, server and CLI fixtures, shared: pytest finds them by name here.
from .test_cli_server import _Server, library, run, server  # noqa: F401

# --- In this process (no server) ----------------------------------------------------------------


def _ok(res: Any) -> Any:
    assert res.exit_code == 0, res.output
    return json.loads(res.stdout)


def _fid(path: Path) -> str:
    return compute_file_id(path)


def test_favorite_tag_and_note_round_trip(run: Any, library: dict[str, Any]) -> None:
    fid = _fid(library["wind"])
    out = _ok(run("favorite", fid))
    assert out["execution"] == "in-process"
    assert out["sounds"] == [
        {
            "file_id": fid,
            "path": out["sounds"][0]["path"],
            "favorite": True,
            "user_tags": [],
            "note": "",
        }
    ]
    _ok(run("tag", fid, "--add", "Wind", "--add", "outdoor"))
    out = _ok(run("tag", fid, "--add", "wind", "--remove", "OUTDOOR"))
    assert out["sounds"][0]["user_tags"] == ["Wind"]  # no case-only duplicate; removal ignores case
    _ok(run("note", fid, "  gusty, use for the cliff scene  "))

    detail = _ok(run("detail", fid))
    assert detail["favorite"] is True
    assert detail["user_tags"] == ["Wind"]
    assert detail["note"] == "gusty, use for the cliff scene"

    out = _ok(run("favorite", fid, "--off"))
    assert out["sounds"][0]["favorite"] is False
    assert out["sounds"][0]["user_tags"] == ["Wind"]  # the other fields are kept
    _ok(run("note", fid, ""))
    assert _ok(run("detail", fid))["note"] == ""


def test_user_data_takes_paths_stdin_and_reports_unknown_sounds(
    run: Any, library: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    from typer.testing import CliRunner

    rain = library["root"] / "Ambience" / "rain_roof.wav"
    monkeypatch.chdir(library["root"])
    stdin = _fid(library["wind"]) + "\n\nAmbience/rain_roof.wav\n"
    res = CliRunner().invoke(
        cli.app, ["favorite", "-", "-c", str(library["cfg_path"])], input=stdin
    )
    out = _ok(res)
    assert out["count"] == 2
    assert {s["file_id"] for s in out["sounds"]} == {_fid(library["wind"]), _fid(rain)}

    _ok(run("favorite", _fid(library["wind"]), "--off"))
    missing = run("favorite", _fid(library["wind"]), "nope-1", "nope-2")
    assert missing.exit_code == 3
    assert "nope-1, nope-2" in json.loads(missing.stdout)["error"]["message"]
    # An unknown sound fails the whole command before anything changes.
    assert _ok(run("detail", _fid(library["wind"])))["favorite"] is False


@pytest.mark.parametrize(
    "args",
    [
        ["tag", "x"],  # nothing to add or remove
        ["tag", "x", "--add", " "],
        ["tag", "x", "--add", "a", "--remove", "A"],
        ["note", "x", "n" * 10_001],
        ["browse", "--limit", "0"],
        ["browse", "--sort", "size"],
    ],
)
def test_bad_library_arguments_exit_2(run: Any, args: list[str]) -> None:
    res = run(*args)
    assert res.exit_code == 2, res.output
    assert json.loads(res.stdout)["error"]["code"] in ("invalid_argument", "usage")


def test_browse_lists_favorites_and_tags_without_a_query(run: Any, library: dict[str, Any]) -> None:
    wind = _fid(library["wind"])
    _ok(run("favorite", wind))
    _ok(run("tag", wind, "--add", "Ambience-pick"))
    favs = _ok(run("browse", "--favorites"))
    assert favs["total"] == 1 and [s["file_id"] for s in favs["sounds"]] == [wind]
    assert favs["sounds"][0]["user_tags"] == ["Ambience-pick"]
    tagged = _ok(run("browse", "--user-tag", "ambience-pick"))
    assert [s["file_id"] for s in tagged["sounds"]] == [wind]
    page = _ok(run("browse", "--limit", "1", "--offset", "1"))
    assert page["total"] == 2 and page["count"] == 1 and page["offset"] == 1


def test_paths_give_native_paths_and_whether_the_file_exists(
    run: Any, library: dict[str, Any]
) -> None:
    rain = library["root"] / "Ambience" / "rain_roof.wav"
    out = _ok(run("paths", _fid(library["wind"]), str(rain)))
    assert [Path(p["native_path"]) for p in out["paths"]] == [library["wind"], rain]
    assert all(p["exists"] for p in out["paths"])
    rain.unlink()
    out = _ok(run("paths", _fid(rain)))
    assert out["paths"][0]["exists"] is False


def test_export_copies_originals_without_overwriting(
    run: Any, library: dict[str, Any], tmp_path: Path
) -> None:
    dest = tmp_path / "picked"
    dest.mkdir()
    (dest / "forest_wind.wav").write_bytes(b"keep me")
    out = _ok(run("export", _fid(library["wind"]), "--to", str(dest)))
    assert out["count"] == 1
    assert Path(out["files"][0]["target"]).name == "forest_wind (2).wav"
    assert (dest / "forest_wind.wav").read_bytes() == b"keep me"
    assert (dest / "forest_wind (2).wav").read_bytes() == library["wind"].read_bytes()
    assert out["total_bytes"] == library["wind"].stat().st_size


def test_export_puts_a_prefix_on_each_name(
    run: Any, library: dict[str, Any], tmp_path: Path
) -> None:
    out = _ok(run("export", _fid(library["wind"]), "--to", str(tmp_path), "--prefix", "amb_"))
    assert Path(out["files"][0]["target"]).name == "amb_forest_wind.wav"
    zipped = _ok(
        run("export", _fid(library["wind"]), "--zip", str(tmp_path / "p.zip"), "--prefix", "z_")
    )
    assert zipped["files"][0]["target"] == "z_forest_wind.wav"
    for bad in ("a/b", "a\x01b", " a"):
        assert (
            run("export", _fid(library["wind"]), "--to", str(tmp_path), "--prefix", bad).exit_code
            == 2
        )


def test_export_refuses_a_prefix_that_makes_a_name_too_long(
    run: Any, library: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from featherfoley import filenames

    monkeypatch.setattr(filenames, "MAX_NAME", len("forest_wind.wav") + 3)
    ok = run("export", _fid(library["wind"]), "--to", str(tmp_path / "a"), "--prefix", "ab_")
    assert ok.exit_code == 0, ok.output
    res = run("export", _fid(library["wind"]), "--to", str(tmp_path / "b"), "--prefix", "abc_")
    assert res.exit_code == 2 and "longer than" in res.output
    assert not (tmp_path / "b").exists()


def test_export_zip_and_same_names(run: Any, library: dict[str, Any], tmp_path: Path) -> None:
    other = write_sine_wav(library["root"] / "Other" / "forest_wind.wav", 400.0, 1.0)
    _ok(run("index"))
    zip_path = tmp_path / "out" / "pick.zip"
    out = _ok(run("export", _fid(library["wind"]), _fid(other), "--zip", str(zip_path)))
    assert out["zip"] is True
    with zipfile.ZipFile(zip_path) as zf:
        assert sorted(zf.namelist()) == ["forest_wind (2).wav", "forest_wind.wav"]
    again = run("export", _fid(other), "--zip", str(zip_path))
    assert again.exit_code == 2  # an existing zip is never overwritten
    assert not zip_path.with_name("pick.zip.partial").exists()

    both = run("export", _fid(other), "--zip", str(zip_path), "--to", str(tmp_path))
    assert both.exit_code == 2


def test_export_refuses_files_gone_from_disk(
    run: Any, library: dict[str, Any], tmp_path: Path
) -> None:
    library["wind"].unlink()
    res = run("export", _fid(library["wind"]), "--to", str(tmp_path / "x"))
    assert res.exit_code == 3
    assert "Not on disk" in json.loads(res.stdout)["error"]["message"]
    assert not (tmp_path / "x").exists()


def test_roots_add_list_and_remove_in_process(
    run: Any, library: dict[str, Any], tmp_path: Path
) -> None:
    extra = tmp_path / "more"
    write_sine_wav(extra / "bell.wav", 900.0, 1.0)
    out = _ok(run("roots", "add", str(extra)))
    assert out["changed"] is True
    assert out["indexing"]["state"] == "no_server"
    assert "featherfoley index" in out["warnings"][0]
    assert len(out["roots"]) == 2
    assert _ok(run("roots", "add", str(extra)))["changed"] is False
    # Saved like the web UI saves it, so a new process sees the root.
    assert len(load_config(library["cfg_path"]).library.roots) == 2

    _ok(run("index"))
    bell = _fid(extra / "bell.wav")
    assert _ok(run("detail", bell))["file_id"] == bell
    out = _ok(run("roots", "remove", str(extra)))
    assert out["removed_files"] == 1
    assert run("detail", bell).exit_code == 3
    assert [r["path"] for r in _ok(run("roots", "list"))["roots"]] == [
        r["path"] for r in out["roots"]
    ]

    assert run("roots", "remove", str(extra)).exit_code == 3
    assert run("roots", "add", str(tmp_path / "nowhere")).exit_code == 3


def test_status_and_rescan_without_a_server(run: Any) -> None:
    out = _ok(run("status"))
    assert out["indexing"]["state"] == "no_server"
    assert out["files"]["total_files"] == 2
    assert out["roots"][0]["available"] is True
    res = run("rescan")
    assert res.exit_code == 5
    assert "featherfoley index" in json.loads(res.stdout)["error"]["message"]


def test_update_user_data_changes_many_in_one_write(library: dict[str, Any]) -> None:
    st = SfxStore(library["cfg"].db_dir)
    ids = ["a", "b", "a"]
    out = st.update_user_data(ids, lambda u: UserDataRecord(u.file_id, True, ["t"], "n"))
    assert [u.file_id for u in out] == ["a", "b"]
    assert st.get_user_data_map()["b"].favorite is True


# --- Through a running server -------------------------------------------------------------------


def test_library_writes_go_to_the_server(
    run: Any, server: FakeEmbedder, library: dict[str, Any]
) -> None:
    fid = _fid(library["wind"])
    for args in (
        ["favorite", fid],
        ["tag", fid, "--add", "gust"],
        ["note", fid, "from the server"],
    ):
        out = _ok(run(*args))
        assert out["execution"] == "server"
    detail = _ok(run("detail", fid))
    assert (detail["favorite"], detail["user_tags"], detail["note"]) == (
        True,
        ["gust"],
        "from the server",
    )
    for args in (["browse", "--favorites"], ["paths", fid], ["status"]):
        assert _ok(run(*args))["execution"] == "server"


def test_a_write_never_runs_next_to_the_server(
    run: Any, server: FakeEmbedder, library: dict[str, Any]
) -> None:
    res = run("favorite", _fid(library["wind"]), "--in-process")
    assert res.exit_code == 2
    assert "go through the server" in json.loads(res.stdout)["error"]["message"]

    index = run("index")
    assert index.exit_code == 1
    assert "rescan" in json.loads(index.stdout)["error"]["message"]


def test_a_write_goes_to_a_server_with_another_model(
    run: Any, server: FakeEmbedder, library: dict[str, Any], tmp_path: Path
) -> None:
    # Favorites don't touch the model; what matters is that the server owns the library.
    other = tmp_path / "other-model.toml"
    other.write_text(
        library["cfg_path"].read_text(encoding="utf-8").replace("test/fake-clap", "other/model"),
        encoding="utf-8",
    )
    out = _ok(run("favorite", _fid(library["wind"]), config=other))
    assert out["execution"] == "server"


def test_roots_and_rescan_on_the_server(
    run: Any, server: FakeEmbedder, library: dict[str, Any], tmp_path: Path
) -> None:
    extra = tmp_path / "more"
    write_sine_wav(extra / "bell.wav", 900.0, 1.0)
    out = _ok(run("roots", "add", str(extra)))
    assert out["execution"] == "server" and out["warnings"] == []
    assert out["indexing"]["state"] in ("running", "idle")

    waited = _ok(run("rescan", "--wait"))
    assert waited["indexing"]["state"] == "idle"
    assert _ok(run("detail", _fid(extra / "bell.wav")))["execution"] == "server"
    # The server saved the root, so a CLI process loading the config sees it too.
    assert len(load_config(library["cfg_path"]).library.roots) == 2


def test_an_older_server_without_the_command(
    run: Any, library: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A server from before CLI3 answers 404 for the new commands: reads fall back, writes stop
    (it may own this library)."""
    from featherfoley import api

    real = COMMANDS.copy()
    monkeypatch.setattr(api, "COMMANDS", {n: c for n, c in real.items() if n in ("stats",)})
    with _Server(library["cfg"], FakeEmbedder(), library["port"]):
        read = run("status")
        assert _ok(read)["execution"] == "in-process"
        assert "older version" in read.stderr
        write = run("favorite", _fid(library["wind"]))
        assert write.exit_code == 5
        assert "older version" in json.loads(write.stdout)["error"]["message"]


def test_command_endpoint_runs_writes_with_the_background_indexer(
    library: dict[str, Any],
) -> None:
    from featherfoley.api import create_app

    app = create_app(config=library["cfg"], embedder=FakeEmbedder())
    local = TestClient(app, client=("127.0.0.1", 50000))
    res = local.post("/api/commands/rescan", json={})
    assert res.status_code == 200
    assert res.json()["indexing"]["state"] in ("running", "idle")
    lan = TestClient(app, client=("192.168.1.20", 50000))
    assert lan.post("/api/commands/favorite", json={"sounds": ["x"]}).status_code == 403


def test_rescan_in_process_is_a_clear_error(library: dict[str, Any]) -> None:
    ctx = CommandContext(config=library["cfg"])
    with pytest.raises(CommandError) as exc_info:
        run_command("rescan", ctx, {})
    assert exc_info.value.code == "backend_unavailable"


def test_stdin_from_windows_powershell_has_a_bom(run: Any, library: dict[str, Any]) -> None:
    from typer.testing import CliRunner

    stdin = ("﻿" + _fid(library["wind"]) + "\r\n").encode("utf-8")
    res = CliRunner().invoke(cli.app, ["paths", "-", "-c", str(library["cfg_path"])], input=stdin)
    assert _ok(res)["paths"][0]["file_id"] == _fid(library["wind"])

    bad = CliRunner().invoke(
        cli.app, ["paths", "-", "-c", str(library["cfg_path"])], input=b"\xff\xfe\x00"
    )
    assert bad.exit_code == 2
    assert json.loads(bad.stdout)["error"]["code"] == "invalid_argument"


def test_rescan_wait_and_status_on_a_server_with_another_model(
    run: Any, server: FakeEmbedder, library: dict[str, Any], tmp_path: Path
) -> None:
    other = tmp_path / "other-model.toml"
    other.write_text(
        library["cfg_path"].read_text(encoding="utf-8").replace("test/fake-clap", "other/model"),
        encoding="utf-8",
    )
    assert _ok(run("status", config=other))["indexing"]["state"] in ("idle", "running")
    waited = _ok(run("rescan", "--wait", config=other))
    assert (waited["execution"], waited["indexing"]["state"]) == ("server", "idle")


def test_export_to_a_folder_is_all_or_nothing(
    run: Any, library: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import shutil

    real = shutil.copy2
    calls: list[str] = []

    def copy_then_fail(src: str, dst: str) -> Any:
        calls.append(dst)
        if len(calls) == 2:
            raise OSError("disk full")
        return real(src, dst)

    monkeypatch.setattr(shutil, "copy2", copy_then_fail)
    dest = tmp_path / "out"
    rain = _fid(library["root"] / "Ambience" / "rain_roof.wav")
    res = run("export", _fid(library["wind"]), rain, "--to", str(dest))
    assert res.exit_code == 1
    assert "nothing was kept" in json.loads(res.stdout)["error"]["message"]
    assert list(dest.iterdir()) == []


@pytest.mark.parametrize("name", ["roots_add", "roots_remove"])
def test_root_commands_refuse_a_blank_path(name: str) -> None:
    """A blank path would normalize to the working folder and add or match that."""
    with pytest.raises(CommandError) as exc:
        parse_params(name, {"path": "   "})
    assert exc.value.code == "invalid_argument"
