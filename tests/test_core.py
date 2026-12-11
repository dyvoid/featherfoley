"""Unit tests for scanning, Windows paths, metadata, features, windowing, store, indexer, and search."""

from __future__ import annotations

import json
import logging
import os
import sys
import warnings
from pathlib import Path

import numpy as np
import pytest
from featherfoley.config import (
    Config,
    IndexingConfig,
    LibraryConfig,
    PathsConfig,
    SearchConfig,
)
from featherfoley.embed import slice_audio_windows
from featherfoley.eval.harness import (
    EvalQuery,
    evaluate_queries,
)
from featherfoley.features import (
    compute_loop_score,
    extract_features,
)
from featherfoley.indexer import run_indexer
from featherfoley.metadata import (
    clean_tag_text,
    extract_metadata,
    parse_wav_chunks,
    tokenize_identifier,
)
from featherfoley.scan import (
    ScannedFile,
    compute_file_id,
    normalize_path,
    to_os_path,
    walk_roots,
)
from featherfoley.search import SearchEngine
from featherfoley.store import ChunkRecord, ModelMismatchError, SearchFilters, SfxStore
from pydantic import ValidationError

from .conftest import FakeEmbedder, append_bwf_and_ixml_chunks, write_sine_wav


def test_windows_path_normalization_and_file_id() -> None:
    p1 = r"C:\Projects\SFX\Foley\Wood\Creak_01.WAV"
    p2 = "c:/projects/sfx/foley/wood/creak_01.wav"
    p3 = r"\\?\C:\Projects\SFX\Foley\Wood\Creak_01.WAV"

    assert normalize_path(p1) == "C:/Projects/SFX/Foley/Wood/Creak_01.WAV"
    assert normalize_path(p3) == "C:/Projects/SFX/Foley/Wood/Creak_01.WAV"
    assert compute_file_id(p1) == compute_file_id(p2)
    assert compute_file_id(p1) == compute_file_id(p3)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows path semantics")
def test_to_os_path_always_extended_length_prefixed() -> None:
    short = to_os_path(r"C:\SFX\hit.wav")
    assert short == "\\\\?\\C:\\SFX\\hit.wav"
    unc = to_os_path(r"\\NAS\share\sfx\hit.wav")
    assert unc == "\\\\?\\UNC\\NAS\\share\\sfx\\hit.wav"
    already = to_os_path(r"\\?\C:\SFX\hit.wav")
    assert already == r"\\?\C:\SFX\hit.wav"


def test_long_and_unicode_windows_paths(tmp_path: Path) -> None:
    deep_parts = [" Folder_Üñîçødé_" + ("A" * 35) for _ in range(7)]
    deep_dir = tmp_path
    for part in deep_parts:
        deep_dir = deep_dir / part.strip()

    os_dir = to_os_path(deep_dir)
    os.makedirs(os_dir, exist_ok=True)
    target_wav = deep_dir / "long_unicode_creak_éè_01.wav"
    os_wav = Path(to_os_path(target_wav))
    write_sine_wav(os_wav, freq_hz=330.0, duration_s=0.5)

    scanned = walk_roots([tmp_path], extensions=[".wav"])
    assert len(scanned) == 1
    assert scanned[0].path.endswith("long_unicode_creak_éè_01.wav")
    assert len(scanned[0].path) > 250


def test_slice_audio_windows_short_exact_and_cap() -> None:
    sr = 48000
    # 1) Short file (< 10s) -> single window
    short_audio = np.ones(sr * 3, dtype=np.float32)
    w_short = slice_audio_windows(
        short_audio, sample_rate=sr, window_s=10.0, hop_s=5.0, max_chunks_per_file=120
    )
    assert len(w_short) == 1
    assert w_short[0].start_s == 0.0
    assert pytest.approx(w_short[0].end_s, rel=1e-4) == 3.0

    # 2) 20s file with 10s window, 5s hop -> chunks at [0..10], [5..15], [10..20]
    med_audio = np.ones(sr * 20, dtype=np.float32)
    w_med = slice_audio_windows(
        med_audio, sample_rate=sr, window_s=10.0, hop_s=5.0, max_chunks_per_file=120
    )
    assert len(w_med) == 3
    assert [w.start_s for w in w_med] == [0.0, 5.0, 10.0]
    assert [w.end_s for w in w_med] == [10.0, 15.0, 20.0]

    # 3) Long file exceeding max_chunks_per_file -> capped at max_chunks_per_file and spans whole file
    long_audio = np.ones(sr * 100, dtype=np.float32)
    w_capped = slice_audio_windows(
        long_audio, sample_rate=sr, window_s=10.0, hop_s=5.0, max_chunks_per_file=8
    )
    assert len(w_capped) == 8
    assert w_capped[0].start_s == 0.0
    assert pytest.approx(w_capped[-1].end_s, rel=1e-3) == 100.0
    for w in w_capped:
        assert w.samples.shape[0] <= sr * 10


def test_metadata_tokenizer_and_bwf_ixml_extraction(tmp_path: Path) -> None:
    tokens = tokenize_identifier("AmbienceForest_WindThroughTrees_v2_final_01")
    assert "ambience" in tokens
    assert "forest" in tokens
    assert "wind" in tokens
    assert "trees" in tokens
    assert "final" not in tokens
    assert "v2" not in tokens
    assert "2" not in tokens
    assert "01" in tokens and "1" in tokens

    wav_file = tmp_path / "Foley" / "Wood" / "FloorBoardCreak_Slow_03.wav"
    write_sine_wav(wav_file, freq_hz=220.0, duration_s=1.0)
    append_bwf_and_ixml_chunks(
        wav_file,
        bext_description="Creaking oak plank under heavy boot",
        bext_originator="BoomLibrary",
        ixml_category="WOOD",
        ixml_subcategory="MOVEMENT",
        ixml_keywords="plank oak creak",
    )

    parsed_chunks = parse_wav_chunks(wav_file)
    assert "oak plank" in parsed_chunks.get("bext_description", "")
    assert parsed_chunks.get("ixml_category") == "WOOD"

    tags_json, search_text = extract_metadata(
        wav_file, root=tmp_path, probe_tags={"artist": "FoleyArtist"}
    )
    tags = json.loads(tags_json)
    assert tags["bext_originator"] == "BoomLibrary"
    assert "floor" in search_text
    assert "creak" in search_text
    assert "oak" in search_text
    assert "movement" in search_text
    assert "foley" in search_text


def test_acoustic_features_and_loop_score() -> None:
    sr = 48000
    # Continuous phase-locked sine wave over 2.0 seconds -> high loop score
    t = np.arange(sr * 2, dtype=np.float32) / float(sr)
    seamless_loop = (0.5 * np.sin(2.0 * np.pi * 200.0 * t)).astype(np.float32)
    feats_loop = extract_features(seamless_loop, sample_rate=sr)
    assert feats_loop.duration_s == pytest.approx(2.0, rel=1e-4)
    assert feats_loop.peak_dbfs == pytest.approx(-6.02, abs=0.2)
    assert feats_loop.lufs_integrated is not None
    assert feats_loop.loop_score is not None and feats_loop.loop_score > 0.85

    # One-shot impact (loud burst in first 200ms, silence at tail) -> very low loop score
    one_shot = np.zeros(sr * 2, dtype=np.float32)
    one_shot[: int(0.2 * sr)] = 0.8 * np.sin(2.0 * np.pi * 120.0 * t[: int(0.2 * sr)])
    loop_oneshot = compute_loop_score(one_shot, sample_rate=sr)
    assert loop_oneshot is not None and loop_oneshot < 0.15


def test_indexer_manifest_resumability_and_error_handling(tmp_path: Path) -> None:
    lib_root = tmp_path / "library"
    data_dir = tmp_path / "data"

    f1 = write_sine_wav(lib_root / "Wood" / "creak_floor_01.wav", freq_hz=200.0, duration_s=1.2)
    f2 = write_sine_wav(lib_root / "Metal" / "clang_door_01.wav", freq_hz=880.0, duration_s=2.0)
    corrupt = lib_root / "Broken" / "corrupt_audio.wav"
    corrupt.parent.mkdir(parents=True, exist_ok=True)
    corrupt.write_bytes(b"NOT_A_VALID_RIFF_WAV_FILE_AT_ALL")

    cfg = Config(
        library=LibraryConfig(roots=[str(lib_root)]),
        paths=PathsConfig(data_dir=str(data_dir)),
        indexing=IndexingConfig(decode_workers=2, commit_every_files=2),
    )
    store = SfxStore(cfg.db_dir)
    embedder = FakeEmbedder(embedding_dim=16)

    # First run indexes 2 ok files and records 1 error file
    stats1 = run_indexer(config=cfg, store=store, embedder=embedder)
    assert stats1.scanned_count == 3
    assert stats1.indexed_ok == 2
    assert stats1.indexed_errors == 1

    # Add user data (favorite + tag) to f1
    f1_id = compute_file_id(f1)
    store.set_user_data(f1_id, favorite=True, user_tags=["hero", "wood"], note="Great creak")

    # Second run skips unchanged ok files
    stats2 = run_indexer(config=cfg, store=store, embedder=embedder)
    assert stats2.skipped_unchanged == 2
    assert stats2.indexed_ok == 0

    # Delete f2 from disk; third run marks f2 as missing and excludes it from search
    compute_file_id(f2)
    f2.unlink()
    stats3 = run_indexer(config=cfg, store=store, embedder=embedder)
    assert stats3.marked_missing == 1

    lib_stats = store.get_library_stats()
    assert lib_stats["ok_files"] == 1
    assert lib_stats["error_files"] == 1
    assert lib_stats["missing_files"] == 1
    assert lib_stats["favorites_count"] == 1

    # Verify user_data survived re-indexing
    stats4 = run_indexer(config=cfg, store=store, embedder=embedder, reindex=True)
    assert stats4.indexed_ok == 1
    u_map = store.get_user_data_map([f1_id])
    assert u_map[f1_id].favorite is True
    assert u_map[f1_id].user_tags == ["hero", "wood"]


def test_model_mismatch_protection(tmp_path: Path) -> None:
    store = SfxStore(tmp_path / "lancedb")
    store.verify_or_init_tables(embedding_model="model-a", embedding_dim=16)

    with pytest.raises(ModelMismatchError):
        store.verify_or_init_tables(embedding_model="model-b", embedding_dim=16)

    with pytest.raises(ModelMismatchError):
        store.verify_or_init_tables(embedding_model="model-a", embedding_dim=32)


def test_hybrid_search_filters_and_similarity(tmp_path: Path) -> None:
    lib_root = tmp_path / "sfx"
    data_dir = tmp_path / "data"

    w1 = write_sine_wav(
        lib_root / "Foley" / "Wood" / "wooden_floor_creak_slow.wav", freq_hz=180.0, duration_s=4.5
    )
    w2 = write_sine_wav(
        lib_root / "Foley" / "Wood" / "wooden_chair_squeak_short.wav", freq_hz=210.0, duration_s=1.0
    )
    write_sine_wav(
        lib_root / "Impacts" / "Metal" / "heavy_metal_anvil_clang.wav",
        freq_hz=1200.0,
        duration_s=2.5,
    )

    cfg = Config(
        library=LibraryConfig(roots=[str(lib_root)]),
        paths=PathsConfig(data_dir=str(data_dir)),
    )
    store = SfxStore(cfg.db_dir)
    embedder = FakeEmbedder(embedding_dim=16)
    run_indexer(config=cfg, store=store, embedder=embedder)

    engine = SearchEngine(config=cfg, store=store, embedder=embedder)

    # Keyword + Hybrid search
    hits_kw = engine.search("wooden floor creak", k=10, mode="keyword_only")
    assert len(hits_kw) >= 1
    assert hits_kw[0].file_id == compute_file_id(w1)
    # A keyword-only hit has no matched audio window, only the default first one.
    assert not any(h.has_match for h in hits_kw)
    assert all(h.to_dict()["has_match"] is False for h in hits_kw)
    # Browsing (no query) has none either; a hybrid query matches audio chunks.
    assert not any(h.has_match for h in engine.search("", k=10))
    assert any(h.has_match for h in engine.search("wooden floor creak", k=10, mode="hybrid"))

    # Inline duration filter & negative exclusion
    hits_filtered = engine.search("wooden -chair dur:3-6", k=10, mode="hybrid")
    returned_ids = {h.file_id for h in hits_filtered}
    assert compute_file_id(w1) in returned_ids
    assert compute_file_id(w2) not in returned_ids

    # Find similar by file_id
    sim_hits = engine.find_similar(compute_file_id(w1), k=5)
    assert len(sim_hits) == 2
    assert not any(h.has_match for h in sim_hits)  # whole files, no segment
    # Strength comes from each kind of search's own cutoffs; keyword and browse hits have none.
    assert all(h.match_level is None and h.close_match is None for h in hits_kw)
    assert all(h.match_level is not None for h in sim_hits)
    cfg.search.similar_match_steps = [-2.0, -1.5, -1.0, -0.5]
    assert {h.match_level for h in engine.find_similar(compute_file_id(w1), k=5)} == {4}
    assert all(h.close_match for h in engine.find_similar(compute_file_id(w1), k=5))
    cfg.search.text_match_steps = [5.0, 6.0, 7.0, 8.0]
    hybrid = engine.search("wooden floor creak", k=10, mode="hybrid")
    assert {h.match_level for h in hybrid if h.clap_score is not None} == {0}
    assert not any(h.close_match for h in hybrid if h.clap_score is not None)
    assert all(h.file_id != compute_file_id(w1) for h in sim_hits)

    # Eval harness check
    eq = [
        EvalQuery(
            id="q-wood",
            query="wooden floor creak",
            relevant=["**/Wood/wooden_floor_*.wav"],
        )
    ]
    eval_summary = evaluate_queries(cfg, store, eq, embedder=embedder, variant_name="hybrid")
    assert eval_summary.mean_recall_at_10 == 1.0
    assert eval_summary.mean_mrr > 0.0


def test_folder_filter_and_folder_index(tmp_path: Path) -> None:
    lib_root = tmp_path / "sfx"
    data_dir = tmp_path / "data"

    w1 = write_sine_wav(
        lib_root / "Foley" / "Wood" / "creak_floor.wav", freq_hz=200.0, duration_s=1.0
    )
    w2 = write_sine_wav(
        lib_root / "Foley" / "Wood" / "Deep" / "creak_deep.wav",
        freq_hz=210.0,
        duration_s=1.0,
    )
    w3 = write_sine_wav(lib_root / "Impacts" / "clang_hit.wav", freq_hz=800.0, duration_s=1.0)

    cfg = Config(
        library=LibraryConfig(roots=[str(lib_root)]),
        paths=PathsConfig(data_dir=str(data_dir)),
    )
    store = SfxStore(cfg.db_dir)
    run_indexer(config=cfg, store=store, embedder=FakeEmbedder(embedding_dim=16))
    engine = SearchEngine(config=cfg, store=store, embedder=FakeEmbedder(embedding_dim=16))

    foley_wood = normalize_path(str(lib_root / "Foley" / "Wood"))
    impacts = normalize_path(str(lib_root / "Impacts"))

    folder_paths = {e["path"] for e in store.get_folder_index()}
    assert foley_wood in folder_paths
    assert f"{foley_wood}/Deep" in folder_paths
    assert impacts in folder_paths

    # A selected folder matches itself and all descendant folders
    hits = engine.search("", k=10, mode="keyword_only", filters=SearchFilters(folders=[foley_wood]))
    ids = {h.file_id for h in hits}
    assert compute_file_id(w1) in ids
    assert compute_file_id(w2) in ids
    assert compute_file_id(w3) not in ids

    # Multi-select unions folders; matching is case-insensitive
    hits_multi = engine.search(
        "",
        k=10,
        mode="keyword_only",
        filters=SearchFilters(folders=[foley_wood.lower(), impacts]),
    )
    ids_multi = {h.file_id for h in hits_multi}
    assert ids_multi == {
        compute_file_id(w1),
        compute_file_id(w2),
        compute_file_id(w3),
    }


def test_parse_query_phrases_exclusions_and_filters() -> None:
    from featherfoley.search import parse_query

    # Quoted phrases are masked before operator extraction: "-" and "dur:"
    # inside quotes must not become exclusion terms or filters.
    p = parse_query('"big - whoosh" dog dur:3-6 -cat')
    assert p.filters.required_phrases == ["big - whoosh"]
    assert p.filters.excluded_terms == ["cat"]
    assert p.filters.min_duration == 3.0
    assert p.filters.max_duration == 6.0
    assert "big - whoosh" in p.semantic_query
    assert "dog" in p.semantic_query
    assert "-cat" not in p.semantic_query

    # Hyphenated words outside quotes are not exclusions either.
    p2 = parse_query("kick-drum")
    assert p2.filters.excluded_terms == []
    assert p2.semantic_query == "kick-drum"

    # Filter-only queries must not feed filter tokens into the CLAP embedder.
    p3 = parse_query("fmt:wav -dog")
    assert p3.semantic_query == ""
    assert p3.filters.excluded_terms == ["dog"]
    assert p3.filters.formats == ["wav"]


def test_reciprocal_rank_fusion_ordering_and_weights() -> None:
    from featherfoley.search import reciprocal_rank_fusion

    # Doc "b" ranks #1 in both lists and must win outright.
    fused = reciprocal_rank_fusion(["a", "b", "c"], ["b", "d", "a"], rrf_k=60)
    assert fused[0][0] == "b"
    assert fused[-1][0] == "c"

    # A higher keyword weight must be able to reorder the result.
    fused_kw = reciprocal_rank_fusion(
        ["a", "b"], ["b", "a"], rrf_k=1, vector_weight=1.0, keyword_weight=5.0
    )
    assert fused_kw[0][0] == "b"


def test_slice_audio_windows_deterministic_and_last_window_aligned() -> None:
    sr = 48000
    rng = np.random.default_rng(0)
    audio = rng.standard_normal(sr * 23 + 17).astype(np.float32)
    kwargs = {"sample_rate": sr, "window_s": 10.0, "hop_s": 5.0, "max_chunks_per_file": 120}
    first = slice_audio_windows(audio, **kwargs)  # type: ignore[arg-type]
    second = slice_audio_windows(audio, **kwargs)  # type: ignore[arg-type]
    assert [(w.chunk_idx, w.start_s, w.end_s) for w in first] == [
        (w.chunk_idx, w.start_s, w.end_s) for w in second
    ]
    assert all(np.array_equal(a.samples, b.samples) for a, b in zip(first, second, strict=True))
    # The final window is aligned to the end of the file and is full length.
    assert first[-1].end_s == pytest.approx(audio.shape[0] / sr)
    assert first[-1].samples.shape[0] == sr * 10
    assert [w.chunk_idx for w in first] == list(range(len(first)))

    # One sample over the window length still yields a trailing aligned window.
    over = slice_audio_windows(
        audio[: sr * 10 + 1], sample_rate=sr, window_s=10.0, hop_s=5.0, max_chunks_per_file=120
    )
    assert len(over) == 2
    assert over[-1].end_s == pytest.approx((sr * 10 + 1) / sr)

    single = slice_audio_windows(
        audio, sample_rate=sr, window_s=10.0, hop_s=5.0, max_chunks_per_file=1
    )
    assert [w.start_s for w in single] == [0.0]


def test_tokenize_identifier_keeps_non_ascii_letters() -> None:
    assert tokenize_identifier("Türknall_01") == ["türknall", "turknall", "01", "1"]
    assert tokenize_identifier("café_door") == ["café", "cafe", "door"]
    assert tokenize_identifier("雨音_heavy") == ["雨音", "heavy"]


def test_parse_query_open_ended_duration() -> None:
    from featherfoley.search import parse_query

    p = parse_query("rain dur:5-")
    assert p.filters.min_duration == 5.0
    assert p.filters.max_duration is None
    assert p.semantic_query == "rain"

    p2 = parse_query("rain dur:2.5- thunder")
    assert p2.filters.min_duration == 2.5
    assert p2.semantic_query == "rain thunder"

    p3 = parse_query("dur:5-10 -3")
    assert (p3.filters.min_duration, p3.filters.max_duration) == (5.0, 10.0)


def test_config_rejects_invalid_search_and_embedding_values() -> None:
    with pytest.raises(ValidationError):
        SearchConfig(rrf_k=0)
    with pytest.raises(ValidationError):
        Config.model_validate({"embedding": {"hop_s": 0}})
    with pytest.raises(ValidationError):
        Config.model_validate({"server": {"port": 70000}})
    from featherfoley.config import load_config

    assert load_config("config.example.toml").search.rrf_k == 60
    for bad in ([0.1, 0.2, 0.3], [0.1, 0.3, 0.2, 0.4], [0.1, 0.1, 0.2, 0.3]):
        with pytest.raises(ValidationError):
            SearchConfig(text_match_steps=bad)
        with pytest.raises(ValidationError):
            SearchConfig(similar_match_steps=bad)


def test_match_level_counts_cutoffs_reached() -> None:
    from featherfoley.search import CLOSE_MATCH_LEVEL, match_level

    steps = [0.10, 0.20, 0.30, 0.40]
    assert [match_level(s, steps) for s in (-0.2, 0.0, 0.10, 0.19, 0.20, 0.35, 0.40, 0.9)] == [
        0,
        0,
        1,
        1,
        2,
        3,
        4,
        4,
    ]
    assert CLOSE_MATCH_LEVEL == 2


def test_indexer_offline_root_is_not_marked_missing(tmp_path: Path) -> None:
    lib_root = tmp_path / "library"
    write_sine_wav(lib_root / "a.wav", freq_hz=200.0, duration_s=1.0)
    write_sine_wav(lib_root / "b.wav", freq_hz=400.0, duration_s=1.0)
    cfg = Config(
        library=LibraryConfig(roots=[str(lib_root)]),
        paths=PathsConfig(data_dir=str(tmp_path / "data")),
        indexing=IndexingConfig(decode_workers=1, commit_every_files=2),
    )
    store = SfxStore(cfg.db_dir)
    embedder = FakeEmbedder(embedding_dim=16)
    run_indexer(config=cfg, store=store, embedder=embedder)
    chunks_before = store.db.open_table("chunks").count_rows()
    assert chunks_before == 2

    # Simulate an unplugged drive: configured root disappears from disk.
    offline = tmp_path / "library_offline"
    lib_root.rename(offline)
    stats = run_indexer(config=cfg, store=store, embedder=embedder)
    assert stats.marked_missing == 0
    assert store.get_library_stats()["ok_files"] == 2
    assert store.db.open_table("chunks").count_rows() == chunks_before

    # Root returns: nothing needs re-indexing.
    offline.rename(lib_root)
    stats2 = run_indexer(config=cfg, store=store, embedder=embedder)
    assert stats2.to_index_count == 0
    assert stats2.skipped_unchanged == 2

    # A root removed from config still gets its files marked missing as before.
    other = tmp_path / "other"
    write_sine_wav(other / "c.wav", freq_hz=300.0, duration_s=1.0)
    write_sine_wav(other / "d.wav", freq_hz=350.0, duration_s=1.0)
    cfg2 = cfg.model_copy(update={"library": LibraryConfig(roots=[str(lib_root), str(other)])})
    run_indexer(config=cfg2, store=store, embedder=embedder)
    (other / "c.wav").unlink()
    stats3 = run_indexer(config=cfg2, store=store, embedder=embedder)
    assert stats3.marked_missing == 1


def test_search_clamps_k(tmp_path: Path) -> None:
    lib_root = tmp_path / "sfx"
    for i in range(4):
        write_sine_wav(lib_root / f"rain_{i}.wav", freq_hz=200.0 + 50 * i, duration_s=1.0)
    cfg = Config(
        library=LibraryConfig(roots=[str(lib_root)]),
        paths=PathsConfig(data_dir=str(tmp_path / "data")),
    )
    store = SfxStore(cfg.db_dir)
    embedder = FakeEmbedder(embedding_dim=16)
    run_indexer(config=cfg, store=store, embedder=embedder)
    engine = SearchEngine(config=cfg, store=store, embedder=embedder)

    assert len(engine.search("rain", k=-2)) == 1
    assert len(engine.search("rain", k=0)) == 1
    assert len(engine.search("", k=0)) == 1
    assert len(engine.search("rain", k=10_000)) == 4


def test_tokenize_identifier_normalizes_and_folds_accents() -> None:
    import unicodedata

    nfc = tokenize_identifier("café_door")
    nfd = tokenize_identifier(unicodedata.normalize("NFD", "café_door"))
    assert nfc == nfd
    assert "café" in nfc and "cafe" in nfc and "door" in nfc
    assert tokenize_identifier("ครัว")[0] == "ครัว"
    toks = tokenize_identifier("Türknall_01")
    assert "türknall" in toks and "turknall" in toks


def test_parse_query_open_ended_duration_with_punctuation() -> None:
    from featherfoley.search import parse_query

    p = parse_query("rain (dur:5-10)")
    assert (p.filters.min_duration, p.filters.max_duration) == (5.0, 10.0)
    assert p.semantic_query.startswith("rain") and "dur" not in p.semantic_query
    p2 = parse_query("rain dur:5-10, thunder")
    assert (p2.filters.min_duration, p2.filters.max_duration) == (5.0, 10.0)
    assert "dur" not in p2.semantic_query and "thunder" in p2.semantic_query


def test_config_rejects_hop_larger_than_window() -> None:
    with pytest.raises(ValidationError):
        Config.model_validate({"embedding": {"window_s": 5.0, "hop_s": 10.0}})


def test_indexer_empty_existing_root_keeps_files(tmp_path: Path) -> None:
    lib_root = tmp_path / "library"
    write_sine_wav(lib_root / "a.wav", freq_hz=200.0, duration_s=1.0)
    cfg = Config(
        library=LibraryConfig(roots=[str(lib_root)]),
        paths=PathsConfig(data_dir=str(tmp_path / "data")),
        indexing=IndexingConfig(decode_workers=1),
    )
    store = SfxStore(cfg.db_dir)
    embedder = FakeEmbedder(embedding_dim=16)
    run_indexer(config=cfg, store=store, embedder=embedder)
    chunks_before = store.db.open_table("chunks").count_rows()

    (lib_root / "a.wav").unlink()  # root still exists but is empty (e.g. unmounted)
    stats = run_indexer(config=cfg, store=store, embedder=embedder)
    assert stats.marked_missing == 0
    assert stats.offline_roots == [normalize_path(lib_root)]
    assert store.get_library_stats()["ok_files"] == 1
    assert store.db.open_table("chunks").count_rows() == chunks_before


def test_indexer_walk_error_protects_only_that_subtree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import featherfoley.indexer as indexer_mod

    lib_root = tmp_path / "library"
    write_sine_wav(lib_root / "locked" / "a.wav", freq_hz=200.0, duration_s=1.0)
    write_sine_wav(lib_root / "open" / "b.wav", freq_hz=400.0, duration_s=1.0)
    write_sine_wav(lib_root / "open" / "c.wav", freq_hz=600.0, duration_s=1.0)
    cfg = Config(
        library=LibraryConfig(roots=[str(lib_root)]),
        paths=PathsConfig(data_dir=str(tmp_path / "data")),
        indexing=IndexingConfig(decode_workers=1),
    )
    store = SfxStore(cfg.db_dir)
    embedder = FakeEmbedder(embedding_dim=16)
    run_indexer(config=cfg, store=store, embedder=embedder)

    locked = normalize_path(lib_root / "locked")

    def walk_with_unreadable_dir(*args: object, **kwargs: object) -> list[ScannedFile]:
        files = walk_roots(*args, **kwargs)  # type: ignore[arg-type]
        errors = kwargs.get("errors")
        if isinstance(errors, list):
            errors.append(locked)
        return [f for f in files if not f.path.lower().startswith(locked.lower() + "/")]

    monkeypatch.setattr(indexer_mod, "walk_roots", walk_with_unreadable_dir)
    (lib_root / "open" / "c.wav").unlink()
    stats = run_indexer(config=cfg, store=store, embedder=embedder)
    # The unreadable subtree is protected, but the rest of the root is not.
    assert stats.marked_missing == 1
    assert stats.offline_roots == []
    assert store.get_library_stats()["ok_files"] == 2


def test_tokenize_fold_only_latin_diacritics() -> None:
    assert tokenize_identifier("ガラス") == ["ガラス"]
    assert tokenize_identifier("ไม้") == ["ไม้"]
    assert tokenize_identifier("Türknall_01") == ["türknall", "turknall", "01", "1"]
    assert tokenize_identifier("café") == ["café", "cafe"]
    assert "boom" in tokenize_identifier("ｂｏｏｍ")  # fullwidth folds (wav is noise)
    # folded form that is a noise token / digits is not emitted
    assert tokenize_identifier("fínal") == ["fínal"]
    assert tokenize_identifier("m²") == ["m²", "m2"]


def test_is_protected_prefix_walk() -> None:
    from featherfoley.indexer import _is_protected

    prefixes = {f"d:/lib/dir{i}" for i in range(500)} | {
        "d:",
        "//srv/share/priv",
        "/mnt/x",
    }
    assert _is_protected("d:/lib/dir42/a/b.wav", prefixes)
    assert _is_protected("d:/other/b.wav", prefixes)  # whole drive protected
    assert _is_protected("d:/lib/dir42", prefixes)
    assert not _is_protected("e:/lib/dir42/b.wav", prefixes)
    assert not _is_protected("d:/lib/dir500/b.wav", {f"d:/lib/dir{i}" for i in range(500)})
    assert _is_protected("//srv/share/priv/a.wav", prefixes)
    assert not _is_protected("//srv/share/pub/a.wav", prefixes)
    assert not _is_protected("//srv/share/a.wav", {"//srv"})  # never above the share
    assert _is_protected("/mnt/x/a/b.wav", prefixes)
    assert not _is_protected("/mnt/y/a.wav", prefixes)
    assert _is_protected("/anything/a.wav", {""})  # posix root "/"


def test_arch_supported_matches_cubin_and_ptx_rules() -> None:
    from featherfoley.embed import _arch_supported

    cu130 = ["sm_75", "sm_80", "sm_86", "sm_90", "sm_100", "sm_120"]
    assert not _arch_supported((6, 1), cu130)  # GTX 10xx (Pascal)
    assert _arch_supported((7, 5), cu130)  # RTX 20xx
    assert _arch_supported((8, 9), cu130)  # RTX 40xx runs sm_86 cubins
    assert _arch_supported((12, 0), cu130)  # RTX 50xx
    assert _arch_supported((6, 1), ["sm_75", "compute_60"])  # PTX JIT for newer GPUs
    assert not _arch_supported((6, 1), ["compute_75"])


def test_resolve_device_falls_back_to_cpu_when_cuda_cannot_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import torch
    from featherfoley import embed

    monkeypatch.setattr(torch.cuda, "is_available", lambda: True)
    monkeypatch.setattr(torch.cuda, "get_device_capability", lambda _i=0: (6, 1))
    monkeypatch.setattr(torch.cuda, "get_device_name", lambda _i=0: "GeForce GTX 1070")
    monkeypatch.setattr(torch.cuda, "get_arch_list", lambda: ["sm_75", "sm_120"])
    assert embed.resolve_device() == "cpu"
    assert embed.resolve_device("cuda") == "cuda"  # an explicit request is honored

    monkeypatch.setattr(torch.cuda, "is_available", lambda: False)
    assert embed.resolve_device() == "cpu"


def test_full_scale_peak_is_reported_as_zero_dbfs(tmp_path: Path) -> None:
    lib_root = tmp_path / "sfx"
    wav = write_sine_wav(lib_root / "loud_full_scale_tone.wav", freq_hz=1000.0, amplitude=1.0)
    cfg = Config(
        library=LibraryConfig(roots=[str(lib_root)]),
        paths=PathsConfig(data_dir=str(tmp_path / "data")),
    )
    store = SfxStore(cfg.db_dir)
    embedder = FakeEmbedder(embedding_dim=16)
    run_indexer(config=cfg, store=store, embedder=embedder)

    engine = SearchEngine(config=cfg, store=store, embedder=embedder)
    hits = engine.search("", k=5)
    assert [h.file_id for h in hits] == [compute_file_id(wav)]
    # 0.0 dBFS is falsy; it must not fall back to the -120 dB "silent" default.
    assert hits[0].peak_dbfs > -0.5


def test_chunk_knn_with_large_filter_set_is_not_starved(tmp_path: Path) -> None:
    dim = 8
    store = SfxStore(tmp_path / "lancedb")
    store.verify_or_init_tables(embedding_model="test/fake-clap", embedding_dim=dim)

    # 2000 single-chunk files on an arc; the query sits at angle 0, so the
    # eligible files (the 450 at the far end) are the worst matches of all.
    total, n_eligible = 2000, 450
    chunks: list[ChunkRecord] = []
    for i in range(total):
        angle = (i / total) * (np.pi / 2)
        vec = np.zeros(dim, dtype=np.float32)
        vec[0], vec[1] = np.cos(angle), np.sin(angle)
        chunks.append(
            ChunkRecord(file_id=f"f{i:05d}", chunk_idx=0, start_s=0.0, end_s=1.0, vec=vec)
        )
    store.upsert_batch([], chunks, rebuild_fts=False)

    query = np.zeros(dim, dtype=np.float32)
    query[0] = 1.0
    eligible = {f"f{i:05d}" for i in range(total - n_eligible, total)}
    rows = store.search_chunks_knn(query, limit=10, eligible_file_ids=eligible)

    assert len(rows) == 10
    assert {str(r["file_id"]) for r in rows} <= eligible
    # Best eligible matches first: the ones closest to the query.
    assert str(rows[0]["file_id"]) == f"f{total - n_eligible:05d}"


def test_excluded_term_matches_word_starts_only(tmp_path: Path) -> None:
    lib_root = tmp_path / "sfx"
    train = write_sine_wav(lib_root / "Vehicles" / "train_pass_by.wav", freq_hz=300.0)
    write_sine_wav(lib_root / "Weather" / "train_station_raining.wav", freq_hz=500.0)
    cfg = Config(
        library=LibraryConfig(roots=[str(lib_root)]),
        paths=PathsConfig(data_dir=str(tmp_path / "data")),
    )
    store = SfxStore(cfg.db_dir)
    embedder = FakeEmbedder(embedding_dim=16)
    run_indexer(config=cfg, store=store, embedder=embedder)
    engine = SearchEngine(config=cfg, store=store, embedder=embedder)

    # "-rain" must not drop "train", but does drop words starting with "rain".
    for mode in ("hybrid", "keyword_only"):
        hits = engine.search("train -rain", k=10, mode=mode)  # type: ignore[arg-type]
        assert [h.file_id for h in hits] == [compute_file_id(train)], mode
    browse = engine.search("-rain", k=10)
    assert [h.file_id for h in browse] == [compute_file_id(train)]


def test_keyword_only_hits_carry_bm25_scores(tmp_path: Path) -> None:
    lib_root = tmp_path / "sfx"
    write_sine_wav(lib_root / "wooden_floor_creak.wav")
    cfg = Config(
        library=LibraryConfig(roots=[str(lib_root)]),
        paths=PathsConfig(data_dir=str(tmp_path / "data")),
    )
    store = SfxStore(cfg.db_dir)
    embedder = FakeEmbedder(embedding_dim=16)
    run_indexer(config=cfg, store=store, embedder=embedder)
    hits = SearchEngine(config=cfg, store=store, embedder=embedder).search(
        "wooden creak", mode="keyword_only"
    )
    assert len(hits) == 1
    assert hits[0].bm25_score is not None and hits[0].bm25_score > 0.0


def test_tag_text_is_cleaned_at_index_time(tmp_path: Path) -> None:
    assert clean_tag_text("  Door� slam\x00\x07 ") == "Door slam"
    assert clean_tag_text("line one\nline two\tend") == "line one\nline two\tend"

    wav = write_sine_wav(tmp_path / "x.wav", freq_hz=200.0, duration_s=0.5)
    tags_json, search_text = extract_metadata(
        wav, root=tmp_path, probe_tags={"title": "Caf� door", "�": "junk", "x": "�"}
    )
    tags = json.loads(tags_json)
    assert tags == {"title": "Caf door"}
    assert "�" not in search_text


def test_unsupported_gpu_logs_one_line_and_no_torch_warnings(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from featherfoley import embed

    def noisy_available() -> bool:
        warnings.warn("Found GPU0 which is of cuda capability 6.1 ...", UserWarning, stacklevel=1)
        return True

    def noisy_reason() -> str:
        warnings.warn("PyTorch no longer supports this GPU ...", UserWarning, stacklevel=1)
        return "GTX (sm_61) is not supported by this PyTorch build"

    monkeypatch.setattr(embed.torch.cuda, "is_available", noisy_available)
    monkeypatch.setattr(embed, "_cuda_unusable_reason", noisy_reason)
    with warnings.catch_warnings(record=True) as caught, caplog.at_level(logging.WARNING):
        warnings.simplefilter("always")
        assert embed.resolve_device() == "cpu"
    assert caught == []
    assert len(caplog.records) == 1
    assert "Running CLAP on the CPU" in caplog.records[0].getMessage()


class _FakeLoader:
    """Stands in for a transformers class: records each from_pretrained call."""

    def __init__(self, cached: bool) -> None:
        self.cached = cached
        self.calls: list[dict[str, object]] = []

    def from_pretrained(self, model_id: str, **kwargs: object) -> str:
        self.calls.append(dict(kwargs))
        if kwargs.get("local_files_only") and not self.cached:
            raise OSError(f"{model_id} is not in the cache")
        return f"loaded {model_id}"


def test_model_loads_from_cache_without_network() -> None:
    from featherfoley.embed import _from_pretrained

    loader = _FakeLoader(cached=True)
    assert _from_pretrained(loader, "m", torch_dtype="x") == "loaded m"
    assert loader.calls == [{"local_files_only": True, "torch_dtype": "x"}]
    # Transformers' conversion bot would still ask the Hub from a background thread.
    assert os.environ.get("DISABLE_SAFETENSORS_CONVERSION") == "1"


def test_model_not_cached_is_downloaded_once(caplog: pytest.LogCaptureFixture) -> None:
    from featherfoley.embed import _HUB_HTTP_LOGGER, _from_pretrained

    loader = _FakeLoader(cached=False)
    hub_logger = logging.getLogger(_HUB_HTTP_LOGGER)
    before = hub_logger.level
    with caplog.at_level(logging.WARNING, logger="featherfoley.embed"):
        assert _from_pretrained(loader, "m") == "loaded m"
    assert loader.calls == [{"local_files_only": True}, {}]
    assert "first use" in caplog.text
    assert hub_logger.level == before


def test_features_guard_non_finite_and_invalid_sample_rate() -> None:
    import math

    from featherfoley.features import (
        compute_loop_score,
        compute_lufs_integrated,
        compute_peak_dbfs,
    )

    samples = np.ones(48000, dtype=np.float32) * 0.5
    assert compute_loop_score(samples, sample_rate=0) is None
    assert compute_loop_score(samples, sample_rate=-48000) is None

    nan_audio = np.full(48000, np.nan, dtype=np.float32)
    assert compute_loop_score(nan_audio, sample_rate=48000) is None
    assert math.isfinite(compute_peak_dbfs(nan_audio))
    assert compute_lufs_integrated(nan_audio[:4800], sample_rate=48000) is None

    inf_audio = np.full(4800, np.inf, dtype=np.float32)
    assert math.isfinite(compute_peak_dbfs(inf_audio))
    lufs = compute_lufs_integrated(inf_audio, sample_rate=48000)
    assert lufs is None or math.isfinite(lufs)


def test_sorted_pages_are_cut_from_one_candidate_pool(tmp_path: Path) -> None:
    lib_root = tmp_path / "sfx"
    for i in range(20):
        write_sine_wav(lib_root / f"rain_{i:02d}.wav", freq_hz=200.0 + 50 * i, duration_s=1.0)
    cfg = Config(
        library=LibraryConfig(roots=[str(lib_root)]),
        paths=PathsConfig(data_dir=str(tmp_path / "data")),
        search=SearchConfig(vector_candidates=1, keyword_candidates=1),
    )
    store = SfxStore(cfg.db_dir)
    embedder = FakeEmbedder(embedding_dim=16)
    run_indexer(config=cfg, store=store, embedder=embedder)
    engine = SearchEngine(config=cfg, store=store, embedder=embedder)

    # Small pages ask for small pools; a sorted page must still come from the same set.
    whole, total = engine.search_page("rain", k=20, sort="name_desc")
    pages = [engine.search_page("rain", k=2, offset=o, sort="name_desc") for o in range(0, 20, 2)]
    assert [h.file_id for p, _ in pages for h in p] == [h.file_id for h in whole]
    assert {t for _, t in pages} == {total}


def test_tokenize_identifier_keeps_numbers() -> None:
    assert tokenize_identifier("Kick_808_Hard") == ["kick", "808", "hard"]
    assert tokenize_identifier("Gunshot_9mm") == ["gunshot", "9mm", "9", "mm"]
    assert tokenize_identifier("Door Slam 3") == ["door", "slam", "3"]
    assert tokenize_identifier("Door_v12") == ["door"]


def test_keyword_search_finds_numbers_in_names(tmp_path: Path) -> None:
    lib_root = tmp_path / "sfx"
    write_sine_wav(lib_root / "Kick_808_Hard.wav", freq_hz=200.0, duration_s=1.0)
    write_sine_wav(lib_root / "Gunshot_9mm_Close.wav", freq_hz=300.0, duration_s=1.0)
    write_sine_wav(lib_root / "Door Slam 3.wav", freq_hz=400.0, duration_s=1.0)
    cfg = Config(
        library=LibraryConfig(roots=[str(lib_root)]),
        paths=PathsConfig(data_dir=str(tmp_path / "data")),
    )
    store = SfxStore(cfg.db_dir)
    embedder = FakeEmbedder(embedding_dim=16)
    run_indexer(config=cfg, store=store, embedder=embedder)
    engine = SearchEngine(config=cfg, store=store, embedder=embedder)

    def names(q: str) -> list[str]:
        return [h.filename for h in engine.search(q, k=10, mode="keyword_only")]

    assert names("808") == ["Kick_808_Hard.wav"]
    assert names("9mm") == ["Gunshot_9mm_Close.wav"]
    assert names("slam 3")[0] == "Door Slam 3.wav"
