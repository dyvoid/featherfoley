"""Tag, BWF bext, iXML, filename, and folder metadata extraction."""

from __future__ import annotations

import json
import re
import unicodedata
import xml.etree.ElementTree as ET
from collections.abc import Iterable
from pathlib import Path

from .riff import read_chunks
from .scan import normalize_path

NOISE_TOKENS: set[str] = {
    "final",
    "v1",
    "v2",
    "v3",
    "v4",
    "copy",
    "wav",
    "flac",
    "mp3",
    "aif",
    "aiff",
    "ogg",
    "opus",
    "m4a",
    "wma",
    "aac",
    "stereo",
    "mono",
    "master",
    "render",
    "export",
    "new",
    "old",
    "edit",
    "edited",
    "mix",
    "sfx",
}

_CAMEL_RE = re.compile(
    r"(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])|(?<=[a-zA-Z])(?=[0-9])|(?<=[0-9])(?=[a-zA-Z])"
)
_SPLIT_RE = re.compile(r"[\W_]+")
_VERSION_RE = re.compile(r"v[0-9]+")
# A word of digits and letters, such as "9mm" or "ak47", kept whole next to its parts.
_NUMBER_WORD_RE = re.compile(r"[0-9]+[^\W\d_]+|[^\W\d_]+[0-9]+")


def _split_words(text: str) -> list[str]:
    """Split on non-word chars, but keep combining marks (Mn/Mc) inside words."""
    parts: list[str] = []
    cur: list[str] = []
    for ch in text:
        if ch != "_" and (
            _SPLIT_RE.fullmatch(ch) is None or unicodedata.category(ch) in ("Mn", "Mc")
        ):
            cur.append(ch)
        elif cur:
            parts.append("".join(cur))
            cur = []
    if cur:
        parts.append("".join(cur))
    return parts


def _fold_accents(token: str) -> str:
    decomposed = unicodedata.normalize("NFKD", token)
    return unicodedata.normalize(
        "NFC", "".join(c for c in decomposed if not "\u0300" <= c <= "\u036f")
    )


_IXML_INTEREST_TAGS: set[str] = {
    "category",
    "subcategory",
    "catid",
    "fxname",
    "description",
    "keywords",
    "notes",
    "note",
    "project",
    "scene",
    "take",
    "tape",
    "designer",
    "library",
    "manufacturer",
    "show",
    "tracktitle",
    "wildtrack",
    "circletake",
}


def tokenize_identifier(text: str) -> list[str]:
    """Search words from a file or folder name.

    Numbers are kept, as they name things ("808", "9mm", "take 2"): a number on its own ("02")
    also gives its value ("2"), and a word mixing letters and digits ("9mm") stays whole next to
    its parts, so the full-text search matches the query as typed. Version marks ("v2") are noise.
    """
    if not text:
        return []
    raw_parts = _split_words(unicodedata.normalize("NFC", text))
    tokens: list[str] = []
    for part in raw_parts:
        if not part:
            continue
        whole = part.lower()
        version = _VERSION_RE.fullmatch(whole) is not None
        if not version and _NUMBER_WORD_RE.fullmatch(whole):
            tokens.append(whole)
        subparts = _CAMEL_RE.split(part)
        for sub in subparts:
            low = sub.lower().strip()
            if not low:
                continue
            if low.isdecimal():
                if version:
                    continue
                tokens.append(low)
                value = low.lstrip("0") or "0"
                if value != low:
                    tokens.append(value)
                continue
            if len(low) < 2 or low in NOISE_TOKENS:
                continue
            tokens.append(low)
            folded = _fold_accents(low)
            if (
                folded != low
                and len(folded) >= 2
                and not folded.isdigit()
                and folded not in NOISE_TOKENS
            ):
                tokens.append(folded)
    return tokens


def parse_wav_chunks(path: str | Path) -> dict[str, str]:
    """Search fields from a WAV's bext and iXML chunks."""
    extracted: dict[str, str] = {}
    chunks = read_chunks(path, (b"bext", b"iXML"))
    if b"bext" in chunks:
        _parse_bext_bytes(chunks[b"bext"], extracted)
    if b"iXML" in chunks:
        _parse_ixml_bytes(chunks[b"iXML"], extracted)
    return extracted


def _clean_c_str(raw: bytes) -> str:
    idx = raw.find(b"\x00")
    if idx != -1:
        raw = raw[:idx]
    for enc in ("utf-8", "cp1252", "latin-1"):
        try:
            return raw.decode(enc).strip()
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="ignore").strip()


def _parse_bext_bytes(data: bytes, out: dict[str, str]) -> None:
    if len(data) >= 256:
        desc = _clean_c_str(data[0:256])
        if desc:
            out["bext_description"] = desc
    if len(data) >= 288:
        orig = _clean_c_str(data[256:288])
        if orig:
            out["bext_originator"] = orig
    if len(data) >= 320:
        orig_ref = _clean_c_str(data[288:320])
        if orig_ref:
            out["bext_originator_reference"] = orig_ref
    if len(data) > 602:
        coding_hist = _clean_c_str(data[602:])
        if coding_hist:
            out["bext_coding_history"] = coding_hist


def _parse_ixml_bytes(data: bytes, out: dict[str, str]) -> None:
    text = _clean_c_str(data)
    if not text:
        return
    start = text.find("<")
    if start > 0:
        text = text[start:]
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return

    for elem in root.iter():
        tag_name = elem.tag.split("}")[-1].strip().lower()
        val = (elem.text or "").strip()
        if not val:
            continue
        if tag_name in _IXML_INTEREST_TAGS or len(val) <= 256:
            key = f"ixml_{tag_name}"
            if key in out:
                if val not in out[key]:
                    out[key] = f"{out[key]} {val}"
            else:
                out[key] = val


_KEEP_CONTROL = {"\n", "\t"}


def clean_tag_text(text: str) -> str:
    """Tag text fit to store and print: drops U+FFFD (left by undecodable bytes) and control
    characters other than newline and tab, and trims whitespace."""
    return "".join(
        ch
        for ch in text
        if ch != "\ufffd" and (ch in _KEEP_CONTROL or unicodedata.category(ch) != "Cc")
    ).strip()


def extract_metadata(
    path: str | Path,
    root: str | Path | None = None,
    probe_tags: dict[str, str] | None = None,
) -> tuple[str, str]:
    norm_path = normalize_path(path)
    p = Path(norm_path)
    stem = p.stem

    merged_tags: dict[str, str] = {}
    # Probe values that lost characters in decoding; the WAV chunk parser's value wins for these.
    lossy_probe_keys: set[str] = set()
    if probe_tags:
        for k, v in probe_tags.items():
            key, val = clean_tag_text(str(k)), clean_tag_text(str(v)) if v else ""
            if key and val:
                merged_tags[key] = val
                if "\ufffd" in str(v):
                    lossy_probe_keys.add(key)

    if p.suffix.lower() in (".wav", ".bwf"):
        wav_tags = parse_wav_chunks(path)
        for k, v in wav_tags.items():
            key, val = clean_tag_text(k), clean_tag_text(v) if v else ""
            if not key or not val or (key in merged_tags and key not in lossy_probe_keys):
                continue
            merged_tags[key] = val

    filename_tokens = tokenize_identifier(stem)

    rel_parts: list[str]
    if root:
        norm_root = normalize_path(root)
        parent_str = normalize_path(p.parent)
        root_low = norm_root.lower().rstrip("/")
        parent_low = parent_str.lower()
        if parent_low == root_low or parent_low.startswith(root_low + "/"):
            rel_str = parent_str[len(norm_root) :].lstrip("/")
            rel_parts = (
                [part for part in rel_str.split("/") if part] if rel_str else [p.parent.name]
            )
        else:
            rel_parts = list(p.parent.parts[-4:])
    else:
        rel_parts = list(p.parent.parts[-4:])

    folder_components = rel_parts[-4:]
    folder_tokens: list[str] = []
    for comp in folder_components:
        if comp.endswith(":"):
            continue
        folder_tokens.extend(tokenize_identifier(comp))

    tag_tokens: list[str] = []
    for val in merged_tags.values():
        tag_tokens.extend(tokenize_identifier(val))

    search_text = _dedup_join([*filename_tokens, *folder_tokens, *tag_tokens])
    tags_json = json.dumps(merged_tags, ensure_ascii=False, sort_keys=True)
    return tags_json, search_text


def _dedup_join(tokens: Iterable[str]) -> str:
    seen: set[str] = set()
    ordered: list[str] = []
    for tok in tokens:
        low = tok.lower().strip()
        if low and low not in seen:
            seen.add(low)
            ordered.append(low)
    return " ".join(ordered)
