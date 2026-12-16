"""The web build's fallback route serves only the build's own files and never turns the URL into
a filesystem path (a `///host/share` URL would otherwise reach Windows as a UNC path)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from featherfoley.api import create_app
from featherfoley.config import Config, LibraryConfig, PathsConfig

from .conftest import FakeEmbedder


def _get(app: Any, raw_path: str) -> tuple[int, bytes]:
    """One GET with the path exactly as a server hands it over (test clients collapse `//`)."""
    sent: list[dict[str, Any]] = []
    requested = False

    async def receive() -> dict[str, Any]:
        nonlocal requested
        if requested:  # the client stays connected until the response is done
            await asyncio.Event().wait()
        requested = True
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": raw_path,
        "raw_path": raw_path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [(b"host", b"127.0.0.1:8765")],
        "client": ("127.0.0.1", 50000),
        "server": ("127.0.0.1", 8765),
    }
    asyncio.run(app(scope, receive, send))
    status = next(m["status"] for m in sent if m["type"] == "http.response.start")
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return status, body


@pytest.fixture
def app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    dist = tmp_path / "dist"
    (dist / "fonts").mkdir(parents=True)
    (dist / "index.html").write_text("<html>app</html>", encoding="utf-8")
    (dist / "fonts" / "a.woff2").write_bytes(b"font")
    (tmp_path / "secret.txt").write_text("secret", encoding="utf-8")
    monkeypatch.setenv("FEATHERFOLEY_WEB_DIST", str(dist))
    cfg = Config(library=LibraryConfig(roots=[]), paths=PathsConfig(data_dir=str(tmp_path / "d")))
    return create_app(config=cfg, embedder=FakeEmbedder())


def test_build_files_are_served_and_anything_else_gets_the_app(app: Any, tmp_path: Path) -> None:
    assert _get(app, "/fonts/a.woff2") == (200, b"font")
    assert _get(app, "/studio") == (200, b"<html>app</html>")
    for path in ("/../secret.txt", f"/{tmp_path}/secret.txt", f"//{tmp_path}/secret.txt"):
        assert _get(app, path) == (200, b"<html>app</html>"), path


def test_a_url_never_becomes_a_filesystem_path(app: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    touched: list[str] = []
    for name in ("resolve", "is_file", "exists", "stat"):
        original = getattr(Path, name)

        def spy(self: Path, *a: Any, _o: Any = original, **k: Any) -> Any:
            touched.append(str(self))
            return _o(self, *a, **k)

        monkeypatch.setattr(Path, name, spy)
    for raw in ("///evil/share/x", "/%5C%5Cevil%5Cshare%5Cx", "/C:/evil", "//./pipe/evil"):
        _get(app, raw)
    assert not [p for p in touched if "evil" in p]
