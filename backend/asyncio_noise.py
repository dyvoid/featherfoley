"""Silence one harmless asyncio log on Windows.

When a client drops a connection abruptly, the default Windows event loop (Proactor) raises
``ConnectionResetError`` (WinError 10054) while shutting down the already-dead socket in
``_ProactorBasePipeTransport._call_connection_lost`` and logs a traceback. Nothing fails. Every
server that runs on an event loop installs this once from its lifespan, so the filter lives here
and nowhere else. Only that exact error is dropped; everything else reaches the loop's default
handler.
"""

from __future__ import annotations

import asyncio
import sys
from typing import Any

_CALLBACK = "_call_connection_lost"


def is_connection_lost_noise(context: dict[str, Any], *, platform: str | None = None) -> bool:
    """Whether an asyncio exception context is the harmless Windows connection-reset case."""
    if (platform or sys.platform) != "win32":
        return False
    if not isinstance(context.get("exception"), ConnectionResetError):
        return False
    return _CALLBACK in f"{context.get('handle', '')} {context.get('message', '')}"


def install_connection_lost_filter(loop: asyncio.AbstractEventLoop | None = None) -> None:
    """Install the filter on ``loop`` (default: the running loop), keeping any handler already set."""
    target = loop or asyncio.get_running_loop()
    previous = target.get_exception_handler()

    def handler(lp: asyncio.AbstractEventLoop, context: dict[str, Any]) -> None:
        if is_connection_lost_noise(context):
            return
        if previous is not None:
            previous(lp, context)
        else:
            lp.default_exception_handler(context)

    target.set_exception_handler(handler)
