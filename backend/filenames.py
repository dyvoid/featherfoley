"""Filename stems that are safe on Windows, for names a user types (Studio save, Split pieces)."""

from __future__ import annotations

from .transcode import EXTENSIONS

_WINDOWS_RESERVED_NAMES = frozenset(
    {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
    | {f"COM{i}" for i in range(10)}
    | {f"LPT{i}" for i in range(10)}
    | {f"{p}{d}" for p in ("COM", "LPT") for d in "¹²³"}
)

#: Longest stem kept.
MAX_STEM = 120
#: Longest file name (one path component) Windows and most other file systems take.
MAX_NAME = 255


def usable_in_name(part: str) -> bool:
    """`part` (a prefix or suffix added to file names) has nothing a Windows file name refuses:
    no `<>:"/\\|?*`, no control characters, no surrounding spaces."""
    return part == part.strip() and not any(c in '<>:"/\\|?*' or ord(c) < 32 for c in part)


def is_reserved_stem(stem: str) -> bool:
    """`stem` is a device name Windows keeps for itself, with or without an extension."""
    return stem.split(".")[0].strip().upper() in _WINDOWS_RESERVED_NAMES


def strip_known_extension(name: str) -> str:
    """`name` without surrounding spaces or a known audio extension."""
    custom = name.strip()
    for known in EXTENSIONS.values():
        if custom.lower().endswith(known):
            return custom[: -len(known)]
    return custom


def safe_stem(name: str) -> str:
    """A filename stem safe on Windows: letters, digits and `. _ - space` kept, at most
    `MAX_STEM` long, no leading or trailing space or dot, a reserved device name prefixed with
    `_`. Empty when nothing usable is left."""
    kept = "".join(ch for ch in name if ch.isalnum() or ch in (".", "_", "-", " "))
    safe = kept[:MAX_STEM].strip(" .")
    if safe and is_reserved_stem(safe):
        safe = f"_{safe}"
    return safe
