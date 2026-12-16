"""The MCP HTTP transport refuses DNS-rebound hosts and browser requests on any bind (ADR 0037)."""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient
from featherfoley import mcp_server
from featherfoley.mcp_server import create_mcp_server

from .conftest import FakeEmbedder
from .test_cli_server import library  # noqa: F401


def test_mcp_over_http_refuses_rebound_hosts_and_browsers(
    library: dict[str, Any],  # noqa: F811
) -> None:
    """On a LAN bind the SDK checks no Host; the app's own guard does (ADR 0037)."""
    server = create_mcp_server(config=library["cfg"], embedder=FakeEmbedder(), read_only=True)
    init = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "t", "version": "1"},
        },
    }
    accept = {"Accept": "application/json, text/event-stream"}
    with TestClient(mcp_server.mcp_http_app(server, "0.0.0.0")) as client:
        rebound = client.post("/mcp", json=init, headers={**accept, "Host": "evil.example:8766"})
        assert rebound.status_code == 421
        browser = client.post(
            "/mcp", json=init, headers={**accept, "Origin": "http://192.168.1.10:8766"}
        )
        assert browser.status_code == 403
        lan = client.post("/mcp", json=init, headers={**accept, "Host": "192.168.1.10:8766"})
        assert lan.status_code == 200, lan.text
