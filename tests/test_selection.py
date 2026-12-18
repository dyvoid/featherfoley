"""A search or filters in place of a list of sounds: `select` and the commands that take one."""

# ruff: noqa: F811  (test arguments named after the imported fixtures)

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from featherfoley.mcp_server import create_mcp_server
from featherfoley.scan import compute_file_id
from mcp import Client
from typer.testing import CliRunner

from .conftest import FakeEmbedder
from .test_cli_server import library, run  # noqa: F401


def _ok(res: Any) -> Any:
    assert res.exit_code == 0, res.output
    return json.loads(res.stdout)


def test_select_by_filters_and_by_search(run: Any, library: dict[str, Any]) -> None:
    out = _ok(run("select", "--format", "wav"))
    assert (out["total"], out["count"]) == (2, 2)
    assert {s["filename"] for s in out["sounds"]} == {"forest_wind.wav", "rain_roof.wav"}
    top = _ok(run("select", "-q", "wind", "-n", "1"))
    assert top["count"] == 1 and top["total"] >= 1
    too_many = run("select", "--format", "wav", "-n", "1")
    assert too_many.exit_code == 2 and "match 2 sounds" in too_many.output
    assert run("select").exit_code == 2  # neither query nor filter
    assert run("select", "--format", "ogg").exit_code != 0  # picks nothing


def test_select_pipes_into_tag(run: Any, library: dict[str, Any]) -> None:
    picked = run("select", "--min-dur", "1.5", "--no-json")
    assert picked.exit_code == 0, picked.output
    ids = picked.stdout.split()
    assert ids == [compute_file_id(library["wind"])]
    cfg = str(library["cfg_path"])
    from featherfoley import cli

    tagged = CliRunner().invoke(
        cli.app, ["tag", "-", "--add", "long", "-c", cfg], input="\n".join(ids)
    )
    assert tagged.exit_code == 0, tagged.output
    assert [s["user_tags"] for s in json.loads(tagged.stdout)["sounds"]] == [["long"]]


@pytest.mark.asyncio
async def test_tag_export_and_fx_apply_take_a_selection(
    library: dict[str, Any], tmp_path: Path
) -> None:
    server = create_mcp_server(config=library["cfg"], embedder=FakeEmbedder())
    async with Client(server) as client:
        tools = {t.name for t in (await client.list_tools()).tools}
        assert "select" in tools
        res = await client.call_tool("tag", {"select": {"format": "wav"}, "add": ["batch"]})
        assert not res.is_error, res.content
        assert res.structured_content is not None and res.structured_content["count"] == 2
        res = await client.call_tool(
            "export",
            {"select": {"query": "rain", "limit": 1}, "destination": str(tmp_path / "out")},
        )
        assert not res.is_error, res.content
        assert len(list((tmp_path / "out").iterdir())) == 1
        res = await client.call_tool(
            "fx_apply",
            {
                "select": {"user_tag": "batch"},
                "chain": {
                    "version": 1,
                    "modules": [
                        {"id": "g", "type": "gain", "version": 1, "params": {"gain_db": -6}}
                    ],
                },
                "destination": str(tmp_path / "fx"),
            },
        )
        assert not res.is_error, res.content
        assert len(list((tmp_path / "fx").glob("*.wav"))) == 2
        both = await client.call_tool(
            "tag", {"sounds": ["x"], "select": {"format": "wav"}, "add": ["y"]}
        )
        assert both.is_error
        many = await client.call_tool(
            "tag", {"select": {"format": "wav", "limit": 1}, "add": ["y"]}
        )
        assert many.is_error


@pytest.mark.asyncio
async def test_read_only_serves_select_but_not_the_writers(library: dict[str, Any]) -> None:
    server = create_mcp_server(config=library["cfg"], embedder=FakeEmbedder(), read_only=True)
    async with Client(server) as client:
        tools = {t.name for t in (await client.list_tools()).tools}
    assert "select" in tools and not tools & {"tag", "export", "fx_apply"}


def test_a_search_selection_is_capped_at_the_search_limit(run: Any) -> None:
    res = run("select", "-q", "rain", "-n", "800")
    assert res.exit_code == 2 and "at most" in res.output
