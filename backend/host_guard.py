"""Which `Host` a request may name: the defence against DNS rebinding (ADR 0037).

A website can make the user's browser send requests to this server under the website's own domain
name, by pointing that name at 127.0.0.1 or a LAN address after the page has loaded. The browser
then treats the server's answers as the website's own and lets its script read them. What gives
such a request away is its `Host` header: the attacker's domain. Requests are answered only when
`Host` is a loopback name, an IP address (how LAN clients open the app, ADR 0008), or this
machine's own name; anything else gets 421 before any route runs.

Shared by the web API and the MCP HTTP transport. Non-browser callers that send no `Host` (none
in practice) are let through: a browser always sends one.
"""

from __future__ import annotations

import ipaddress
import socket
from functools import lru_cache
from urllib.parse import urlsplit

from starlette.datastructures import Headers
from starlette.responses import PlainTextResponse
from starlette.types import ASGIApp, Receive, Scope, Send

LOOPBACK_NAMES = frozenset({"localhost", "127.0.0.1", "::1"})


@lru_cache(maxsize=1)
def machine_names() -> frozenset[str]:
    """This machine's own names, as a LAN browser might type them (`mypc`, `mypc.local`, FQDN)."""
    names: set[str] = set()
    try:
        host = socket.gethostname().strip().lower().rstrip(".")
        if host:
            names |= {host, f"{host}.local"}
        fqdn = socket.getfqdn().strip().lower().rstrip(".")
        if fqdn and fqdn != "localhost":
            names.add(fqdn)
    except OSError:
        pass
    return frozenset(names - {""})


def host_name(host_header: str) -> str | None:
    """The name part of a `Host` header (no port, brackets or trailing dot), or None if bad."""
    try:
        name = urlsplit("//" + host_header.strip()).hostname
    except ValueError:
        return None
    return name.rstrip(".") if name else None


def is_ip_literal(name: str) -> bool:
    try:
        ipaddress.ip_address(name)
    except ValueError:
        return False
    return True


def host_allowed(host_header: str) -> bool:
    """True when `Host` names this server the way only its own clients can: a loopback name, an
    IP address, or this machine's name. A rebinding website always names its own domain."""
    name = host_name(host_header)
    if name is None:
        return False
    return name in LOOPBACK_NAMES or is_ip_literal(name) or name in machine_names()


class HostGuard:
    """ASGI middleware: 421 for a request whose `Host` is not allowed. With `refuse_origin`, a
    request that carries any `Origin` (sent only by browsers) is refused too: for endpoints no web
    page has a reason to call, such as MCP."""

    def __init__(
        self, app: ASGIApp, refuse_origin: bool = False, headers: dict[str, str] | None = None
    ) -> None:
        self.app = app
        self.refuse_origin = refuse_origin
        #: Sent with every refusal too (e.g. the app's anti-framing headers).
        self.headers = headers or {}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            headers = Headers(scope=scope)
            host = headers.get("host")
            if host is not None and not host_allowed(host):
                await PlainTextResponse(
                    "Invalid Host header", status_code=421, headers=self.headers
                )(scope, receive, send)
                return
            if self.refuse_origin and headers.get("origin"):
                await PlainTextResponse(
                    "Browser requests are not accepted", status_code=403, headers=self.headers
                )(scope, receive, send)
                return
        await self.app(scope, receive, send)
