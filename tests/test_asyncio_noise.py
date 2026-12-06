"""The Windows connection-reset filter drops only that one error."""

from __future__ import annotations

import asyncio
from typing import Any

from featherfoley.asyncio_noise import install_connection_lost_filter, is_connection_lost_noise

HANDLE = "<Handle _ProactorBasePipeTransport._call_connection_lost(None)>"


def _ctx(exc: BaseException, handle: str = HANDLE) -> dict[str, Any]:
    return {
        "message": "Exception in callback " + handle.strip("<>").removeprefix("Handle "),
        "exception": exc,
        "handle": handle,
    }


def test_matches_only_the_reset_in_connection_lost_on_windows() -> None:
    reset = _ctx(ConnectionResetError(10054, "forcibly closed"))
    assert is_connection_lost_noise(reset, platform="win32")
    assert not is_connection_lost_noise(reset, platform="linux")
    assert not is_connection_lost_noise(_ctx(ValueError("x")), platform="win32")
    other_cb = _ctx(ConnectionResetError(), handle="<Handle something_else()>")
    assert not is_connection_lost_noise(other_cb, platform="win32")
    assert not is_connection_lost_noise({"message": "no exception"}, platform="win32")


def test_installed_handler_forwards_everything_else(monkeypatch: Any) -> None:
    monkeypatch.setattr("featherfoley.asyncio_noise.sys.platform", "win32")
    seen: list[dict[str, Any]] = []

    async def run() -> None:
        loop = asyncio.get_running_loop()
        loop.set_exception_handler(lambda _lp, ctx: seen.append(ctx))
        install_connection_lost_filter()
        handler = loop.get_exception_handler()
        assert handler is not None
        handler(loop, _ctx(ConnectionResetError(10054, "x")))
        assert seen == []
        other = _ctx(RuntimeError("boom"))
        handler(loop, other)
        assert seen == [other]

    asyncio.run(run())
