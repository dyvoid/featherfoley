"""Scanning skips file names the store cannot hold (unpaired UTF-16 surrogates)."""

from __future__ import annotations

import logging
import os
from pathlib import Path

import pytest
from featherfoley.scan import is_storable_path, walk_roots


def test_is_storable_path_rejects_lone_surrogates() -> None:
    assert is_storable_path("C:/lib/ok \u00e9\U0001f50a.wav")
    assert not is_storable_path("C:/lib/bad\ud800.wav")
    assert not is_storable_path("/lib/bad\udcff.wav")


def test_walk_roots_skips_unencodable_names_without_protecting_the_directory(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    (tmp_path / "good.wav").write_bytes(b"x")
    bad = os.path.join(os.fsencode(tmp_path), b"bad\xff.wav")
    try:
        with open(bad, "wb") as fh:  # undecodable bytes: a lone surrogate in the str
            fh.write(b"x")
    except (OSError, UnicodeError):
        pytest.skip("this filesystem refuses undecodable file names")
    if is_storable_path(os.fsdecode(bad)):
        pytest.skip("this platform decodes the name cleanly")

    errors: list[str] = []
    with caplog.at_level(logging.WARNING, logger="featherfoley.scan"):
        found = walk_roots([tmp_path], ["wav"], errors=errors)

    assert [Path(f.path).name for f in found] == ["good.wav"]
    assert errors == []
    assert any("not valid Unicode" in r.getMessage() for r in caplog.records)
