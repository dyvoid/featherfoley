"""A background index failure always reports something readable."""

from __future__ import annotations

import logging
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from featherfoley.api import BackgroundIndexManager
from featherfoley.config import Config, LibraryConfig, PathsConfig


class _Boom:
    def __init__(self, exc: Exception) -> None:
        self.exc = exc

    def lazy(self, store: Any) -> Any:
        raise self.exc


@pytest.mark.parametrize(
    ("exc", "expected"),
    [(KeyError(), "KeyError: "), (RuntimeError("disk full"), "disk full")],
)
def test_error_message_never_empty(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, exc: Exception, expected: str
) -> None:
    cfg = Config(
        library=LibraryConfig(roots=[str(tmp_path)]),
        paths=PathsConfig(data_dir=str(tmp_path / "data")),
    )
    mgr = BackgroundIndexManager(cfg, None, SimpleNamespace(model=_Boom(exc)))  # type: ignore[arg-type]
    with caplog.at_level(logging.ERROR):
        mgr._worker_loop(False)
    status = mgr.get_status()
    assert status["state"] == "error"
    assert status["error"] == expected
    assert any(r.exc_info for r in caplog.records)
