"""Library hygiene commands: `duplicates` and `problems`."""

# ruff: noqa: F811  (test arguments named after the imported fixtures)

from __future__ import annotations

import json
import shutil
from typing import Any

import numpy as np
import pytest
import soundfile as sf
from featherfoley.commands_library import duplicate_groups
from featherfoley.indexer import run_indexer
from featherfoley.scan import compute_file_id
from featherfoley.store import SfxStore

from .conftest import FakeEmbedder, write_sine_wav
from .test_cli_server import library, run  # noqa: F401


def _ok(res: Any) -> Any:
    assert res.exit_code == 0, res.output
    return json.loads(res.stdout)


def test_duplicate_groups_joins_alike_sounds_of_similar_length() -> None:
    rng = np.random.default_rng(0)
    a, b = rng.standard_normal(16), rng.standard_normal(16)
    vecs = np.stack([a, a + 0.01, b, a, a + 0.01 * rng.standard_normal(16)]).astype(np.float32)
    durations = np.array([2.0, 2.1, 2.0, 9.0, 2.05])
    groups = duplicate_groups(vecs, durations, 0.97, 0.25)
    assert sorted(sorted(g) for g in groups) == [[0, 1, 4]]  # 3 is too long, 2 sounds different
    wide = duplicate_groups(vecs, durations, 0.97, 10.0)
    assert sorted(sorted(g) for g in wide) == [[0, 1, 3, 4]]
    assert duplicate_groups(vecs[:1], durations[:1], 0.9, 1.0) == []


def test_duplicate_groups_handles_blocks(monkeypatch: pytest.MonkeyPatch) -> None:
    import featherfoley.commands_library as lib

    monkeypatch.setattr(lib, "DUPLICATE_BLOCK", 2)
    rng = np.random.default_rng(1)
    base = rng.standard_normal((5, 16))
    vecs = np.repeat(base, 2, axis=0).astype(np.float32)
    durations = np.repeat(np.arange(5, dtype=np.float64), 2)
    groups = duplicate_groups(vecs, durations, 0.99, 0.1)
    assert sorted(sorted(g) for g in groups) == [[0, 1], [2, 3], [4, 5], [6, 7], [8, 9]]


def test_duplicates_finds_copies_and_conversions(
    run: Any, library: dict[str, Any], tmp_path: Any
) -> None:
    root = library["root"]
    shutil.copy(library["wind"], root / "copy_of_wind.wav")
    audio, sr = sf.read(library["wind"], dtype="float32")
    sf.write(root / "Ambience" / "forest_wind.flac", audio, sr)
    write_sine_wav(root / "other_tone.wav", freq_hz=2000.0, duration_s=2.0)
    cfg = library["cfg"]
    run_indexer(config=cfg, store=SfxStore(cfg.db_dir), embedder=FakeEmbedder())

    out = _ok(run("duplicates"))
    assert out["compared"] == 5 and out["total_groups"] == 1
    group = out["groups"][0]
    names = sorted(s["filename"] for s in group["sounds"])
    assert names == ["copy_of_wind.wav", "forest_wind.flac", "forest_wind.wav"]
    assert group["sounds"][0]["similarity"] == 1.0
    assert all(s["similarity"] >= 0.97 for s in group["sounds"])

    # Filters limit what is compared; nothing changed on disk.
    only_flac = _ok(run("duplicates", "--format", "flac"))
    assert only_flac["compared"] == 1 and only_flac["groups"] == []
    assert compute_file_id(library["wind"]) in {s["file_id"] for s in group["sounds"]}
    assert _ok(run("duplicates", "--offset", "1"))["groups"] == []
    assert run("duplicates", "--threshold", "0.2").exit_code == 2


def test_problems_lists_failed_and_missing_files(run: Any, library: dict[str, Any]) -> None:
    root = library["root"]
    clean = _ok(run("problems"))
    assert (clean["errors"], clean["missing"], clean["files"]) == (0, 0, [])
    broken = root / "broken.wav"
    broken.write_bytes(b"RIFF this is not audio" * 10)
    (root / "Ambience" / "rain_roof.wav").unlink()
    cfg = library["cfg"]
    run_indexer(config=cfg, store=SfxStore(cfg.db_dir), embedder=FakeEmbedder())

    out = _ok(run("problems"))
    assert (out["errors"], out["missing"], out["total"]) == (1, 1, 2)
    by_name = {f["path"].rsplit("/", 1)[-1]: f for f in out["files"]}
    assert by_name["broken.wav"]["status"] == "error" and by_name["broken.wav"]["error"]
    assert by_name["broken.wav"]["on_disk"] is True
    assert by_name["rain_roof.wav"]["status"] == "missing"
    assert by_name["rain_roof.wav"]["on_disk"] is False

    only_missing = _ok(run("problems", "--kind", "missing"))
    assert only_missing["total"] == 1 and only_missing["errors"] == 1
    assert [f["status"] for f in only_missing["files"]] == ["missing"]
    paged = _ok(run("problems", "--offset", "1", "--limit", "1"))
    assert paged["count"] == 1 and paged["files"][0]["path"] == out["files"][1]["path"]
    elsewhere = _ok(run("problems", "--root", str(root / "Nowhere")))
    assert elsewhere["total"] == 0
    assert run("problems", "--kind", "broken").exit_code == 2
