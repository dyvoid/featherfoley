"""Routes that read an indexed sound read only the file that was indexed: a link swapped into a
library folder after the scan, pointing at some other file, is never served (LAN clients included).
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from featherfoley.api import create_app
from featherfoley.config import Config, LibraryConfig, PathsConfig
from featherfoley.indexer import run_indexer
from featherfoley.scan import compute_file_id
from featherfoley.store import SfxStore

from .conftest import FakeEmbedder, write_sine_wav

#: File symlinks need a privilege on Windows; junctions and hard links do not.
needs_file_symlinks = pytest.mark.skipif(
    os.name == "nt", reason="file symlinks need a privilege on Windows"
)


def _link_folder(link: Path, target: Path) -> None:
    """A folder link as an unprivileged user makes one: a junction on Windows."""
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        os.symlink(target, link, target_is_directory=True)


def _library(tmp_path: Path, file_link: bool = True) -> tuple[TestClient, Path, Path]:
    root = tmp_path / "sfx"
    write_sine_wav(root / "a.wav", duration_s=0.5)
    elsewhere = write_sine_wav(tmp_path / "outside" / "linked.wav", freq_hz=880, duration_s=0.5)
    if file_link:
        os.symlink(elsewhere, root / "linked.wav")
    cfg = Config(
        library=LibraryConfig(roots=[str(root)]), paths=PathsConfig(data_dir=str(tmp_path / "d"))
    )
    store = SfxStore(cfg.db_dir)
    run_indexer(config=cfg, store=store, embedder=FakeEmbedder(embedding_dim=16))
    app = create_app(config=cfg, store=store, embedder=FakeEmbedder(embedding_dim=16))
    return TestClient(app, client=("192.168.1.50", 5000)), root, elsewhere


def _reads(client: TestClient, fid: str) -> list[int]:
    return [
        client.get(f"/api/audio/{fid}").status_code,
        client.get(f"/api/peaks/{fid}").status_code,
        client.get(f"/api/files/{fid}/stored-as").status_code,
        client.post(f"/api/transcode?format=wav&source_file_id={fid}").status_code,
        client.post("/api/fx/sources/library", json={"file_id": fid}).status_code,
    ]


@needs_file_symlinks
def test_a_link_swapped_in_after_the_scan_is_never_served(tmp_path: Path) -> None:
    client, root, _ = _library(tmp_path)
    fid = compute_file_id(root / "a.wav")
    assert _reads(client, fid) == [200] * 5
    secret = tmp_path / "secret.txt"
    secret.write_text("not audio, outside the library", encoding="utf-8")
    shutil.copy(root / "a.wav", tmp_path / "a.bak")
    (root / "a.wav").unlink()
    os.symlink(secret, root / "a.wav")
    assert _reads(client, fid) == [404] * 5
    assert b"outside the library" not in client.get(f"/api/audio/{fid}").content


@needs_file_symlinks
def test_indexed_links_and_edited_files_are_still_served(tmp_path: Path) -> None:
    client, root, elsewhere = _library(tmp_path)
    linked = compute_file_id(root / "linked.wav")
    assert _reads(client, linked) == [200] * 5
    # A plain file edited since the scan lives where it was indexed: still served.
    write_sine_wav(root / "a.wav", freq_hz=220, duration_s=0.7)
    assert client.get(f"/api/audio/{compute_file_id(root / 'a.wav')}").status_code == 200
    # A link whose target changed since the scan is not: rescan to serve it again.
    write_sine_wav(elsewhere, freq_hz=330, duration_s=0.9)
    assert client.get(f"/api/audio/{linked}").status_code == 404


def test_a_folder_link_or_hard_link_swapped_in_is_never_served(tmp_path: Path) -> None:
    """A junction (Windows, no privilege needed) or a hard link swaps the file without the file
    itself being a link."""
    client, root, _ = _library(tmp_path, file_link=False)
    write_sine_wav(root / "sub" / "b.wav", duration_s=0.5)
    write_sine_wav(root / "c.wav", duration_s=0.5)
    cfg = client.app.state.config  # type: ignore[attr-defined]
    run_indexer(config=cfg, store=client.app.state.store, embedder=FakeEmbedder(embedding_dim=16))  # type: ignore[attr-defined]
    in_sub, plain = compute_file_id(root / "sub" / "b.wav"), compute_file_id(root / "c.wav")
    assert _reads(client, in_sub) == [200] * 5 and _reads(client, plain) == [200] * 5
    # The folder becomes a link to another folder holding a file of the same name.
    outside = tmp_path / "elsewhere"
    write_sine_wav(outside / "b.wav", freq_hz=990, duration_s=0.8)
    shutil.rmtree(root / "sub")
    _link_folder(root / "sub", outside)
    assert _reads(client, in_sub) == [404] * 5
    # The file becomes a hard link to another file.
    other = write_sine_wav(tmp_path / "other.wav", freq_hz=770, duration_s=0.9)
    (root / "c.wav").unlink()
    os.link(other, root / "c.wav")
    assert _reads(client, plain) == [404] * 5
