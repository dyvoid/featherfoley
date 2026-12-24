"""CLI6: the MCP adapter, generated from the command layer, through a real MCP client."""

# ruff: noqa: F811  (test arguments named after the imported fixtures)

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from featherfoley import mcp_server
from featherfoley.commands import COMMANDS
from featherfoley.mcp_server import create_mcp_server, tool_names
from featherfoley.scan import compute_file_id
from featherfoley.search_types import MAX_K
from mcp import Client
from mcp.types import TextContent, TextResourceContents

from .conftest import FakeEmbedder, write_sine_wav

# The server tests' library and server fixtures, shared: pytest finds them by name here.
from .test_cli_server import library, server  # noqa: F401

pytestmark = pytest.mark.asyncio

NORMALIZE = {
    "version": 1,
    "modules": [{"id": "n", "type": "normalize", "version": 1, "params": {"peak_dbfs": -3}}],
}


def _mcp(library: dict[str, Any], **kw: Any) -> Any:
    return create_mcp_server(config=library["cfg"], embedder=FakeEmbedder(), **kw)


def _text(block: Any) -> str:
    """The text of a tool, resource or prompt content block (narrows the SDK's unions)."""
    assert isinstance(block, (TextContent, TextResourceContents)), block
    return block.text


async def _call(client: Any, name: str, args: dict[str, Any]) -> Any:
    res = await client.call_tool(name, args)
    assert not res.is_error, res.content
    return res.structured_content


async def test_tools_are_the_commands(library: dict[str, Any]) -> None:
    async with Client(_mcp(library)) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
    assert set(tools) == set(COMMANDS) - mcp_server.NOT_TOOLS
    search = tools["search"]
    assert search.output_schema is not None
    props = search.input_schema["properties"]
    assert props["queries"]["description"].startswith("One or more queries")
    assert f'"maximum": {MAX_K}' in json.dumps(props["k"])  # constraints come through
    assert search.input_schema["required"] == ["queries"]
    assert search.output_schema is not None
    assert "searches" in search.output_schema["properties"]
    search_hints, favorite_hints = tools["search"].annotations, tools["favorite"].annotations
    assert search_hints is not None and favorite_hints is not None
    assert search_hints.read_only_hint is True
    assert favorite_hints.read_only_hint is False
    assert "Changes the user's library" in (tools["tag"].description or "")


async def test_read_only_serves_only_tools_that_change_nothing() -> None:
    names = set(tool_names(read_only=True))
    assert {
        "search",
        "similar",
        "detail",
        "browse",
        "status",
        "fx_modules",
        "analyze",
        "hits",
        "chains",
    } <= names
    assert {"picture", "text_match", "duplicates", "problems"} <= names
    assert not names & {"favorite", "tag", "note", "roots_add", "rescan", "fx_apply", "export"}
    assert "chain_save" not in names


async def test_search_detail_and_user_data(library: dict[str, Any]) -> None:
    wind = compute_file_id(library["wind"])
    async with Client(_mcp(library)) as client:
        found = await _call(client, "search", {"queries": ["forest wind"], "k": 5})
        assert found["searches"][0]["results"][0]["file_id"] == wind
        assert found["searches"][0]["results"][0]["filename"] == "forest_wind.wav"

        await _call(client, "tag", {"sounds": [wind], "add": ["mcp"]})
        await _call(client, "favorite", {"sounds": [wind]})
        detail = await _call(client, "detail", {"sound": wind})
        assert detail["favorite"] is True and detail["user_tags"] == ["mcp"]
        browsed = await _call(client, "browse", {"user_tag": "mcp"})
        assert [s["file_id"] for s in browsed["sounds"]] == [wind]


@pytest.mark.parametrize(
    ("name", "args", "code"),
    [
        ("detail", {"sound": "0" * 24}, "not_found"),
        ("similar", {"reference": "nope.wav"}, "not_found"),
        ("search", {"queries": [f"q{i}" for i in range(21)]}, None),  # schema: max 20
        ("browse", {"min_duration": 5, "max_duration": 1}, "invalid_argument"),
    ],
)
async def test_errors_carry_the_real_message(
    library: dict[str, Any], name: str, args: dict[str, Any], code: str | None
) -> None:
    async with Client(_mcp(library)) as client:
        res = await client.call_tool(name, args)
    assert res.is_error
    text = _text(res.content[0])
    if code is None:  # the SDK checks the input schema first, with its own wording
        assert "at most 20 items" in text
    else:
        assert json.loads(text)["error"]["code"] == code


async def test_fx_with_an_inline_chain_indexes_outputs_in_the_library(
    library: dict[str, Any], tmp_path: Path
) -> None:
    out = library["root"] / "Processed" / "wind_norm.flac"
    out.parent.mkdir()
    async with Client(_mcp(library)) as client:
        res = await _call(
            client,
            "fx_render",
            {"chain": NORMALIZE, "sound": compute_file_id(library["wind"]), "output": str(out)},
        )
        assert out.is_file()
        assert res["in_library"] is True and res["indexed"]["files"][0]["status"] == "ok"
        new_id = res["indexed"]["files"][0]["file_id"]
        assert (await _call(client, "detail", {"sound": new_id}))["filename"] == out.name

        outside = await _call(
            client,
            "fx_apply",
            {"chain": NORMALIZE, "sounds": [str(library["wind"])], "destination": str(tmp_path)},
        )
        assert outside["count"] == 1 and outside["indexed"] is None


async def test_reads_and_writes_go_through_the_running_server(
    library: dict[str, Any], server: FakeEmbedder
) -> None:
    wind = compute_file_id(library["wind"])
    local = FakeEmbedder()
    mcp = create_mcp_server(config=library["cfg"], embedder=local)
    async with Client(mcp) as client:
        await _call(client, "search", {"queries": ["forest"]})
        await _call(client, "note", {"sound": wind, "note": "via mcp"})
    assert server.text_calls and not local.text_calls
    # The server made the change: a fresh in-process read sees it.
    async with Client(_mcp(library)) as client:
        assert (await _call(client, "detail", {"sound": wind}))["note"] == "via mcp"


async def test_resources_and_prompts(library: dict[str, Any]) -> None:
    async with Client(_mcp(library)) as client:
        uris = {str(r.uri) for r in (await client.list_resources()).resources}
        assert uris == {"featherfoley://effects", "featherfoley://library/status"}
        effects = _text((await client.read_resource("featherfoley://effects")).contents[0])
        assert "### `normalize`" in effects and "peak_dbfs" in effects
        status = json.loads(
            _text((await client.read_resource("featherfoley://library/status")).contents[0])
        )
        assert status["files"]["ok_files"] == 2

        prompts = {p.name for p in (await client.list_prompts()).prompts}
        assert prompts == {"find_sounds", "find_loop", "process_sounds"}
        got = await client.get_prompt("find_sounds", {"description": "rain", "constraints": "1 s"})
        text = _text(got.messages[0].content)
        assert "rain" in text and "`search`" in text

    async with Client(_mcp(library, read_only=True)) as client:
        prompts = {p.name for p in (await client.list_prompts()).prompts}
        assert "process_sounds" not in prompts


async def test_rescan_can_wait_for_the_run(
    library: dict[str, Any], server: FakeEmbedder, monkeypatch: pytest.MonkeyPatch
) -> None:
    from featherfoley import dispatch

    monkeypatch.setattr(dispatch, "RESCAN_POLL_S", 0.05)
    async with Client(_mcp(library)) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
        assert "wait" in tools["rescan"].input_schema["properties"]
        done = await _call(client, "rescan", {"reindex": True, "wait": True})
    assert done["indexing"]["state"] == "idle"
    assert done["files"]["ok_files"] == 2


async def test_mcp_sees_newly_added_root_when_indexing_fx_output(
    library: dict[str, Any], tmp_path: Path
) -> None:
    extra_root = tmp_path / "extra_root"
    extra_root.mkdir()
    out = extra_root / "wind_extra.wav"
    async with Client(_mcp(library)) as client:
        # Simulate another process (Web UI / CLI) adding extra_root to settings.json
        # after the MCP server has already started.
        library["cfg"].save_library_roots([*library["cfg"].library.roots, str(extra_root)])
        # Restore the in-memory list on a fresh config copy if shared, to prove MCP reads disk.
        library["cfg"].library.roots = [
            r for r in library["cfg"].library.roots if r != str(extra_root)
        ]
        res = await _call(
            client,
            "fx_render",
            {"chain": NORMALIZE, "sound": compute_file_id(library["wind"]), "output": str(out)},
        )
        assert out.is_file()
        assert res["in_library"] is True
        assert res["indexed"] is not None
        assert res["indexed"]["files"][0]["status"] == "ok"


async def _error_code(client: Any, name: str, args: dict[str, Any]) -> str:
    res = await client.call_tool(name, args)
    assert res.is_error, res.content
    return str(json.loads(_text(res.content[0]))["error"]["code"])


async def _read_only_reads_only_the_library(library: dict[str, Any], tmp_path: Path) -> None:
    outside = write_sine_wav(tmp_path / "elsewhere" / "private.wav", freq_hz=440.0)
    chain_file = tmp_path / "chain.json"
    chain_file.write_text(json.dumps(NORMALIZE), encoding="utf-8")
    wind = str(library["wind"])
    async with Client(_mcp(library, read_only=True)) as client:
        # A file outside the library is not read, whichever tool is asked.
        assert await _error_code(client, "similar", {"reference": str(outside)}) == "not_found"
        for name in ("split_plan", "loop_find"):
            assert await _error_code(client, name, {"sound": str(outside)}) == "not_found"
        for name in ("analyze", "hits"):
            assert await _error_code(client, name, {"sounds": [str(outside)]}) == "not_found"
        found_hits = await _call(
            client, "hits", {"sounds": [wind, str(outside)], "max_hits": 3, "start": "peak"}
        )
        assert found_hits["sounds"][0]["error"] is None
        assert "Not a sound in the library" in found_hits["sounds"][1]["error"]
        # Nor is a chain file: chains come as objects.
        code = await _error_code(
            client, "fx_trace", {"sound": wind, "chain": str(chain_file), "module": "n"}
        )
        assert code == "invalid_argument"
        # The library itself is read as before.
        found = await _call(client, "similar", {"reference": wind})
        assert found["count"] >= 1
        plan = await _call(client, "split_plan", {"sound": wind})
        assert plan["pieces"]
        matched = await _call(client, "text_match", {"sounds": [wind], "descriptions": ["wind"]})
        assert matched["sounds"][0]["scores"]
        assert (
            await _error_code(
                client, "text_match", {"sounds": [str(outside)], "descriptions": ["x"]}
            )
            == "not_found"
        )
        measured = await _call(
            client, "analyze", {"sounds": [wind, str(outside)], "chain": NORMALIZE}
        )
        inside, refused = measured["sounds"]
        assert inside["chain_applied"] is True
        assert inside["levels"]["peak_dbfs"] == pytest.approx(-3.0, abs=0.05)
        assert inside["envelope"]["attack_s"] is not None
        assert "Not a sound in the library" in refused["error"] and refused["levels"] is None


async def test_read_only_reads_only_the_library_in_process(
    library: dict[str, Any], tmp_path: Path
) -> None:
    await _read_only_reads_only_the_library(library, tmp_path)


async def test_read_only_reads_only_the_library_through_the_server(
    library: dict[str, Any], server: FakeEmbedder, tmp_path: Path
) -> None:
    await _read_only_reads_only_the_library(library, tmp_path)


async def test_picture_is_image_content(library: dict[str, Any]) -> None:
    import base64

    from mcp.types import ImageContent

    async with Client(_mcp(library, read_only=True)) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
        assert "png_base64" not in (tools["picture"].output_schema or {}).get("properties", {})
        res = await client.call_tool(
            "picture", {"sound": str(library["wind"]), "width": 400, "height": 200}
        )
    assert not res.is_error, res.content
    image = res.content[0]
    assert isinstance(image, ImageContent) and image.mime_type == "image/png"
    assert base64.b64decode(image.data).startswith(b"\x89PNG")
    assert res.structured_content is not None
    assert res.structured_content["width"] == 400 and "png_base64" not in res.structured_content
