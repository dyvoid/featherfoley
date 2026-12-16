"""Source metadata and loop points in exported files (ADR 0027)."""

from __future__ import annotations

import struct
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient
from featherfoley.config import Config, LibraryConfig, PathsConfig
from featherfoley.decode import probe_audio
from featherfoley.export_metadata import SourceLink
from featherfoley.metadata import extract_metadata, parse_wav_chunks
from featherfoley.riff import add_chunks, read_chunks, walk
from featherfoley.transcode import EncodeSpec, transcode_file

from tests.conftest import FakeEmbedder, set_user_data, write_sine_wav

SR = 48000
IXML = (
    "<BWFXML><PROJECT>Swamp Night</PROJECT><TAKE>3</TAKE><LIBRARY>Field Vol 2</LIBRARY>"
    "<NOTE>frogs, truck passes</NOTE><USER><DESCRIPTION>frogs and trucks</DESCRIPTION></USER>"
    "<ASWG><category>ANIMALS</category><subCategory>FROG</subCategory></ASWG>"
    "<BEXT><BWF_DESCRIPTION>frogs and trucks</BWF_DESCRIPTION>"
    "<BWF_ORIGINATOR>Field Rec Co</BWF_ORIGINATOR></BEXT></BWFXML>"
)


def _bext(description: str, originator: str, time_ref: int, version: int = 2) -> bytes:
    buf = bytearray(602)
    buf[0 : len(description)] = description.encode()
    buf[256 : 256 + len(originator)] = originator.encode()
    buf[320:330] = b"2024-05-01"
    buf[330:338] = b"21:30:00"
    struct.pack_into("<II", buf, 338, time_ref & 0xFFFFFFFF, time_ref >> 32)
    struct.pack_into("<H", buf, 346, version)
    struct.pack_into("<5h", buf, 412, -2300, -1000, 800, -100, -1500)
    return bytes(buf) + b"A=PCM,F=48000,W=24,M=mono\r\n"


def _source(path: Path, seconds: float = 2.0, time_ref: int = 1_000_000) -> Path:
    write_sine_wav(path, duration_s=seconds, sample_rate=SR)
    add_chunks(
        path,
        [
            (b"bext", _bext("frogs and trucks", "Field Rec Co", time_ref)),
            (b"iXML", IXML.encode()),
        ],
    )
    return path


def _upload(path: Path, seconds: float, rate: int = SR) -> Path:
    n = round(seconds * rate)
    sf.write(path, 0.1 * np.sin(np.arange(n) / 10), rate, subtype="PCM_24")
    return path


def _time_ref(bext: bytes) -> int:
    low, high = struct.unpack_from("<II", bext, 338)
    return high << 32 | low


# ----- the chunk walker and writer -----


def test_add_chunks_inserts_before_data_and_replaces(tmp_path: Path) -> None:
    wav = write_sine_wav(tmp_path / "a.wav", duration_s=0.5)
    before, _ = sf.read(wav)
    add_chunks(wav, [(b"bext", b"x" * 603), (b"iXML", b"<a/>")])  # odd size is padded
    add_chunks(wav, [(b"iXML", b"<b/>")])
    with wav.open("rb") as f:
        ids = [c.id for c in walk(f).chunks]
    assert ids.index(b"bext") < ids.index(b"data") and ids.count(b"iXML") == 1
    assert ids.index(b"iXML") < ids.index(b"data")
    assert read_chunks(wav, (b"iXML", b"bext")) == {b"iXML": b"<b/>", b"bext": b"x" * 603}
    raw = wav.read_bytes()
    assert struct.unpack_from("<I", raw, 4)[0] == len(raw) - 8
    after, _ = sf.read(wav)
    assert np.array_equal(before, after)


def test_add_chunks_keeps_rf64_readable(tmp_path: Path) -> None:
    wav = tmp_path / "big.wav"
    data = np.linspace(-0.5, 0.5, 4801, dtype=np.float32)
    sf.write(wav, data, SR, subtype="FLOAT", format="RF64")
    add_chunks(wav, [(b"bext", b"y" * 602)])
    raw = wav.read_bytes()
    assert raw[:4] == b"RF64"
    with wav.open("rb") as f:
        chunks = walk(f).chunks
    ds64 = next(c for c in chunks if c.id == b"ds64")
    assert struct.unpack_from("<Q", raw, ds64.offset)[0] == len(raw) - 8
    assert np.array_equal(sf.read(wav, dtype="float32")[0], data)
    assert read_chunks(wav, (b"bext",))[b"bext"] == b"y" * 602


def test_metadata_reader_uses_the_walker(tmp_path: Path) -> None:
    wav = _source(tmp_path / "s.wav")
    tags = parse_wav_chunks(wav)
    assert tags["bext_description"] == "frogs and trucks"
    assert tags["bext_originator"] == "Field Rec Co"
    assert tags["ixml_project"] == "Swamp Night"
    assert not parse_wav_chunks(write_sine_wav(tmp_path / "plain.wav"))


# ----- what an export carries -----


def _export(
    tmp_path: Path, link: SourceLink, seconds: float, spec: EncodeSpec, name: str = "out.wav"
) -> Path:
    out = tmp_path / name
    transcode_file(_upload(tmp_path / "up.wav", seconds), out, spec, source=link)
    return out


def test_full_length_export_keeps_everything(tmp_path: Path) -> None:
    src = _source(tmp_path / "s.wav")
    out = _export(tmp_path, SourceLink(str(src), 0.0), 2.0, EncodeSpec(sample_rate=96000))
    chunks = read_chunks(out, (b"bext", b"iXML", b"smpl"))
    bext = chunks[b"bext"]
    assert bext[:16] == b"frogs and trucks"
    assert _time_ref(bext) == 2_000_000  # same moment at twice the rate
    # Loudness values describe the source: version 2 falls back to 1 with the fields zeroed.
    assert struct.unpack_from("<H", bext, 346)[0] == 1 and not any(bext[412:422])
    assert bext[602:].startswith(b"A=PCM")
    assert chunks[b"iXML"] == IXML.encode()
    assert b"smpl" not in chunks
    assert sf.info(out).samplerate == 96000


def test_trimmed_export_keeps_provenance_only(tmp_path: Path) -> None:
    src = _source(tmp_path / "s.wav")
    out = _export(tmp_path, SourceLink(str(src), 0.5), 1.0, EncodeSpec())
    chunks = read_chunks(out, (b"bext", b"iXML"))
    bext = chunks[b"bext"]
    assert not any(bext[0:256])
    assert bext[256:268] == b"Field Rec Co" and bext[320:330] == b"2024-05-01"
    assert _time_ref(bext) == 1_000_000 + 24000
    ixml = chunks[b"iXML"].decode()
    for kept in ("Swamp Night", "<TAKE>3</TAKE>", "Field Vol 2", "BWF_ORIGINATOR"):
        assert kept in ixml
    for dropped in ("frogs", "ANIMALS", "FROG", "<USER", "<NOTE"):
        assert dropped not in ixml
    # The re-index reads the carried fields: provenance is searchable, content is gone.
    _, search_text = extract_metadata(out)
    assert "swamp" in search_text and "frogs" not in search_text


def test_tail_trim_alone_also_drops_content(tmp_path: Path) -> None:
    src = _source(tmp_path / "s.wav")
    out = _export(tmp_path, SourceLink(str(src), 0.0), 1.9, EncodeSpec())
    assert not any(read_chunks(out, (b"bext",))[b"bext"][0:256])


def test_loop_export_gets_loop_points_over_the_whole_file(tmp_path: Path) -> None:
    src = _source(tmp_path / "s.wav")
    out = _export(
        tmp_path, SourceLink(str(src), 0.25, loop=True), 1.0, EncodeSpec(sample_rate=44100)
    )
    chunks = read_chunks(out, (b"bext", b"smpl"))
    assert not any(chunks[b"bext"][0:256])
    smpl = chunks[b"smpl"]
    period, note = struct.unpack_from("<II", smpl, 8)
    assert (period, note) == (round(1e9 / 44100), 60)
    assert struct.unpack_from("<I", smpl, 28)[0] == 1
    _cue, kind, start, end, _frac, plays = struct.unpack_from("<6I", smpl, 36)
    assert (kind, start, end, plays) == (0, 0, sf.info(out).frames - 1, 0)


def test_loop_without_a_source_still_gets_loop_points(tmp_path: Path) -> None:
    plain = write_sine_wav(tmp_path / "plain.wav")
    out = _export(tmp_path, SourceLink(str(plain), None, loop=True), 1.0, EncodeSpec())
    assert b"smpl" in read_chunks(out, (b"smpl",))


def test_unplaced_output_has_no_time_reference(tmp_path: Path) -> None:
    src = _source(tmp_path / "s.wav")
    out = _export(tmp_path, SourceLink(str(src), None), 2.0, EncodeSpec())
    bext = read_chunks(out, (b"bext",))[b"bext"]
    assert _time_ref(bext) == 0 and not any(bext[0:256])


def test_text_tags_in_other_formats(tmp_path: Path) -> None:
    src = _source(tmp_path / "s.wav")
    for fmt in ("flac", "mp3", "ogg", "opus"):
        full = _export(tmp_path, SourceLink(str(src), 0.0), 2.0, EncodeSpec(format=fmt), f"f.{fmt}")  # type: ignore[arg-type]
        # Read back as the re-index sees them (the probe may file the description as comment).
        values = set(probe_audio(full).tags.values())
        assert {"frogs and trucks", "Field Rec Co"} <= values, (fmt, values)
        cut = _export(tmp_path, SourceLink(str(src), 0.5), 1.0, EncodeSpec(format=fmt), f"c.{fmt}")  # type: ignore[arg-type]
        values = set(probe_audio(cut).tags.values())
        assert "frogs and trucks" not in values and "Field Rec Co" in values, (fmt, values)


def test_no_source_writes_no_metadata(tmp_path: Path) -> None:
    out = tmp_path / "o.wav"
    transcode_file(_upload(tmp_path / "up.wav", 1.0), out, EncodeSpec())
    assert read_chunks(out, (b"bext", b"iXML", b"smpl")) == {}


# ----- through the HTTP endpoints -----


def _client(tmp_path: Path) -> tuple[TestClient, str]:
    from featherfoley.api import create_app
    from featherfoley.indexer import run_indexer
    from featherfoley.scan import compute_file_id
    from featherfoley.store import SfxStore

    lib = tmp_path / "sfx"
    src = _source(lib / "Swamp" / "night.wav")
    cfg = Config(
        library=LibraryConfig(roots=[str(lib)]),
        paths=PathsConfig(data_dir=str(tmp_path / "data")),
    )
    store = SfxStore(cfg.db_dir)
    embedder = FakeEmbedder(embedding_dim=16)
    run_indexer(config=cfg, store=store, embedder=embedder)
    app = create_app(config=cfg, store=store, embedder=embedder)
    return TestClient(app, client=("127.0.0.1", 50000)), compute_file_id(src)


def test_download_carries_metadata_with_a_source(tmp_path: Path) -> None:
    client, fid = _client(tmp_path)
    up = _upload(tmp_path / "up.wav", 1.0)
    with up.open("rb") as f:
        r = client.post(
            "/api/transcode",
            params={"format": "wav", "source_file_id": fid, "source_start_s": "0.5"},
            files={"file": ("x.wav", f, "audio/wav")},
        )
    assert r.status_code == 200
    out = tmp_path / "dl.wav"
    out.write_bytes(r.content)
    bext = read_chunks(out, (b"bext",))[b"bext"]
    assert _time_ref(bext) == 1_000_000 + 24000 and not any(bext[0:256])


def test_download_of_a_library_sound_needs_no_upload(tmp_path: Path) -> None:
    client, fid = _client(tmp_path)
    r = client.post(
        "/api/transcode",
        params={"format": "wav", "source_file_id": fid, "source_start_s": "0"},
    )
    assert r.status_code == 200
    out = tmp_path / "dl.wav"
    out.write_bytes(r.content)
    bext = read_chunks(out, (b"bext",))[b"bext"]
    assert bext[0:256].rstrip(b"\x00") == b"frogs and trucks"
    flac = client.post("/api/transcode", params={"format": "flac", "source_file_id": fid})
    assert flac.status_code == 200 and flac.content[:4] == b"fLaC"


def test_stored_as_of_a_library_sound(tmp_path: Path) -> None:
    client, fid = _client(tmp_path)
    r = client.get(f"/api/files/{fid}/stored-as")
    assert r.status_code == 200
    body = r.json()
    assert body["kind"] == "WAV" and body["sample_rate"] > 0
    assert set(body["outputs"]) >= {"wav", "flac", "mp3"}
    assert client.get("/api/files/nope/stored-as").status_code == 404


def test_download_without_audio_or_known_sound_is_refused(tmp_path: Path) -> None:
    client, fid = _client(tmp_path)
    assert client.post("/api/transcode", params={"format": "wav"}).status_code == 400
    unknown = client.post("/api/transcode", params={"format": "wav", "source_file_id": "nope"})
    assert unknown.status_code == 400


def test_full_length_save_keeps_the_description_searchable(tmp_path: Path) -> None:
    client, fid = _client(tmp_path)
    up = _upload(tmp_path / "up.wav", 2.0)
    with up.open("rb") as f:
        r = client.post(
            "/api/library/save",
            params={
                "folder": str(tmp_path / "sfx" / "Swamp"),
                "name": "night fx",
                "source_file_id": fid,
                "source_start_s": "0",
            },
            files={"file": ("x.wav", f, "audio/wav")},
        )
    assert r.status_code == 200, r.text
    hit = r.json()["hit"]
    assert hit["tags"]["bext_description"] == "frogs and trucks"
    assert "frogs" in hit["search_text"]


def _save_with_user_data(tmp_path: Path, seconds: float, start: str | None) -> dict:
    client, fid = _client(tmp_path)
    set_user_data(client, fid, True, ["frogs"], "keeper")
    up = _upload(tmp_path / "up.wav", seconds)
    params = {"folder": str(tmp_path / "sfx" / "Swamp"), "name": "out", "source_file_id": fid}
    if start is not None:
        params["source_start_s"] = start
    with up.open("rb") as f:
        r = client.post(
            "/api/library/save", params=params, files={"file": ("x.wav", f, "audio/wav")}
        )
    assert r.status_code == 200, r.text
    return r.json()["hit"]


def test_full_length_save_keeps_user_data(tmp_path: Path) -> None:
    hit = _save_with_user_data(tmp_path, 2.0, "0")
    assert (hit["favorite"], hit["user_tags"], hit["note"]) == (True, ["frogs"], "keeper")


def test_trimmed_save_drops_user_data(tmp_path: Path) -> None:
    hit = _save_with_user_data(tmp_path, 1.0, "0")
    assert (hit["favorite"], hit["user_tags"], hit["note"]) == (False, [], "")
    hit = _save_with_user_data(tmp_path / "b", 2.0, "0.5")
    assert (hit["favorite"], hit["user_tags"], hit["note"]) == (False, [], "")


def test_loop_from_outside_the_library_gets_loop_points(tmp_path: Path) -> None:
    client, _ = _client(tmp_path)
    up = _upload(tmp_path / "up.wav", 1.0)
    with up.open("rb") as f:
        r = client.post(
            "/api/transcode",
            params={"format": "wav", "loop": "true"},
            files={"file": ("x.wav", f, "audio/wav")},
        )
    out = tmp_path / "loop.wav"
    out.write_bytes(r.content)
    assert set(read_chunks(out, (b"bext", b"smpl"))) == {b"smpl"}


def test_trimmed_ixml_keeps_its_encoding_and_namespace(tmp_path: Path) -> None:
    src = write_sine_wav(tmp_path / "s.wav", duration_s=2.0)
    ixml = (
        '<?xml version="1.0" encoding="windows-1252"?>'
        '<BWFXML xmlns="urn:x"><PROJECT>Caf\xe9</PROJECT><NOTE>frogs</NOTE></BWFXML>'
    ).encode("cp1252")
    add_chunks(src, [(b"iXML", ixml)])
    out = _export(tmp_path, SourceLink(str(src), 0.5), 1.0, EncodeSpec())
    text = read_chunks(out, (b"iXML",))[b"iXML"].rstrip(b"\x00").decode("utf-8")
    assert "Café" in text and "frogs" not in text and "ns0:" not in text


def test_cli_render_of_a_reversed_chain_is_unplaced(tmp_path: Path) -> None:
    from featherfoley.commands import CommandContext
    from featherfoley.commands_fx import RegionParams, _render_to
    from featherfoley.fx.chain import ChainSpec

    src = _source(tmp_path / "s.wav")
    cfg = Config(paths=PathsConfig(data_dir=str(tmp_path / "data")))
    chain = ChainSpec.model_validate(
        {"region": [24000, 96000], "modules": [{"id": "r", "type": "reverse", "version": 1}]}
    )
    out = tmp_path / "rev.wav"
    _render_to(CommandContext(config=cfg), chain, str(src), str(out), EncodeSpec(), RegionParams())
    bext = read_chunks(out, (b"bext",))[b"bext"]
    assert _time_ref(bext) == 0 and bext[256:268] == b"Field Rec Co"


def test_ixml_in_a_multibyte_encoding_does_not_fail_the_export(tmp_path: Path) -> None:
    src = write_sine_wav(tmp_path / "s.wav", duration_s=2.0)
    ixml = (
        '<?xml version="1.0" encoding="Shift_JIS"?>'
        "<BWFXML><PROJECT>池</PROJECT><NOTE>蛙</NOTE></BWFXML>"
    ).encode("shift_jis")
    add_chunks(src, [(b"iXML", ixml)])
    out = _export(tmp_path, SourceLink(str(src), 0.5), 1.0, EncodeSpec())
    text = read_chunks(out, (b"iXML",))[b"iXML"].rstrip(b"\x00").decode("utf-8")
    assert "池" in text and "蛙" not in text


def _cues(path: Path) -> list[tuple[int, str]]:
    chunks = read_chunks(path, (b"cue ",))
    raw = chunks[b"cue "]
    count = struct.unpack_from("<I", raw, 0)[0]
    points = {}
    for i in range(count):
        cid, _pos, data, _cs, _bs, offset = struct.unpack_from("<II4sIII", raw, 4 + 24 * i)
        assert data == b"data"
        points[cid] = offset
    with path.open("rb") as f:
        lists = [c for c in walk(f).chunks if c.id == b"LIST"]
        labels: dict[int, str] = {}
        for c in lists:
            f.seek(c.offset)
            body = f.read(c.size)
            if body[:4] != b"adtl":
                continue
            o = 4
            while o + 8 <= len(body):
                sub, size = struct.unpack_from("<4sI", body, o)
                if sub == b"labl":
                    cid = struct.unpack_from("<I", body, o + 8)[0]
                    labels[cid] = body[o + 12 : o + 8 + size].rstrip(b"\x00").decode()
                o += 8 + size + (size & 1)
    return [(points[k], labels[k]) for k in sorted(points)]


def test_markers_become_cue_points_scaled_to_the_output_rate(tmp_path: Path) -> None:
    from featherfoley.export_metadata import Marker

    up = _upload(tmp_path / "up.wav", 2.0)
    out = tmp_path / "m.wav"
    marks = [Marker(48000, "snd_02"), Marker(0, "snd_01"), Marker(90000, "snd_003")]
    transcode_file(up, out, EncodeSpec(sample_rate=96000), markers=marks)
    assert _cues(out) == [(0, "snd_01"), (96000, "snd_02"), (180000, "snd_003")]
    # The encoder's own LIST chunk stays beside the added one, and the audio still reads.
    assert sf.info(out).frames == 192000


def test_markers_through_the_endpoints(tmp_path: Path) -> None:
    import json

    client, fid = _client(tmp_path)
    up = _upload(tmp_path / "up.wav", 2.0)
    marks = json.dumps([{"at": 0, "label": "a_01"}, {"at": 24000, "label": "a_02"}])
    with up.open("rb") as f:
        r = client.post(
            "/api/transcode",
            params={"format": "wav", "source_file_id": fid, "source_start_s": "0"},
            files={"file": ("x.wav", f, "audio/wav")},
            data={"markers": marks},
        )
    assert r.status_code == 200
    out = tmp_path / "dl.wav"
    out.write_bytes(r.content)
    assert _cues(out) == [(0, "a_01"), (24000, "a_02")]
    for bad, fmt in ((marks, "flac"), ('[{"at": -1, "label": "x"}]', "wav"), ("nope", "wav")):
        with up.open("rb") as f:
            r = client.post(
                "/api/transcode",
                params={"format": fmt},
                files={"file": ("x.wav", f, "audio/wav")},
                data={"markers": bad},
            )
        assert r.status_code == 400, (bad, fmt)


def test_endpoints_take_a_sample_rate(tmp_path: Path) -> None:
    client, fid = _client(tmp_path)
    formats = client.get("/api/output-formats", headers={}).json()
    assert {f["format"] for f in formats["formats"]} == {"wav", "flac", "mp3", "ogg", "opus"}
    up = _upload(tmp_path / "up.wav", 1.0)
    with up.open("rb") as f:
        r = client.post(
            "/api/transcode",
            params={"format": "flac", "bit_depth": "16", "sample_rate": "44100"},
            files={"file": ("x.wav", f, "audio/wav")},
        )
    out = tmp_path / "r.flac"
    out.write_bytes(r.content)
    assert sf.info(out).samplerate == 44100
    with up.open("rb") as f:
        r = client.post(
            "/api/library/save",
            params={
                "folder": str(tmp_path / "sfx" / "Swamp"),
                "name": "resampled",
                "sample_rate": "96000",
                "source_file_id": fid,
            },
            files={"file": ("x.wav", f, "audio/wav")},
        )
    assert r.status_code == 200, r.text
    assert r.json()["hit"]["sample_rate"] == 96000
    with up.open("rb") as f:
        bad = client.post(
            "/api/transcode",
            params={"format": "opus", "sample_rate": "44100"},
            files={"file": ("x.wav", f, "audio/wav")},
        )
    assert bad.status_code == 400


def test_a_file_packed_with_chunks_is_refused_quickly(tmp_path: Path) -> None:
    """A crafted WAV with millions of empty chunks is not walked to the end."""
    import time

    from featherfoley.riff import MAX_CHUNKS, RiffError

    wav = tmp_path / "packed.wav"
    write_sine_wav(wav, duration_s=0.1)
    raw = bytearray(wav.read_bytes())
    junk = b"junk\x00\x00\x00\x00" * 200_000
    raw[12:12] = junk
    raw[4:8] = struct.pack("<I", len(raw) - 8)
    wav.write_bytes(bytes(raw))
    start = time.monotonic()
    assert read_chunks(wav, [b"bext"]) == {}
    assert time.monotonic() - start < 1.0
    with wav.open("rb") as f, pytest.raises(RiffError):
        walk(f)
    assert MAX_CHUNKS < 200_000
