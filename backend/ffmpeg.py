"""Which ffmpeg runs (ADR 0012).

ffmpeg comes with the Python environment (imageio-ffmpeg ships a static build per platform), so
`uv sync` is all a user installs. `[paths] ffmpeg` still overrides it: set it to an executable
path, or a name to look up on PATH. "auto" (the default) means the bundled build, so every
machine decodes and encodes with the same ffmpeg.

The working folder never decides which executable runs (ADR 0036): `load_config` turns a relative
path into one under the config file's folder, and a bare name is looked up only in the absolute
folders on PATH, never in the working folder (which Windows would otherwise search first).
"""

from __future__ import annotations

import logging
import os
import sys
from functools import lru_cache
from pathlib import Path

import imageio_ffmpeg

AUTO = "auto"

#: Demuxers an input may be opened with: the library's audio containers. ffmpeg otherwise picks a
#: demuxer by sniffing the content, so a text file named `x.mp3` that holds a concat list or a
#: playlist would make it open the files that list names. A container added to `[library]
#: extensions` needs its demuxer here too.
INPUT_FORMATS = "wav,w64,aiff,caf,flac,mp3,ogg,mov,asf,aac,matroska,wv,ape,tta,au"


def input_args(path: str) -> list[str]:
    """`-i path` for an audio file, opened only as one of `INPUT_FORMATS` and only from local
    files: no concat lists, playlists, network or other protocols, whatever the content says."""
    return ["-protocol_whitelist", "file,pipe", "-format_whitelist", INPUT_FORMATS, "-i", path]


log = logging.getLogger(__name__)


def bundled_ffmpeg() -> str:
    """The ffmpeg executable that ships with imageio-ffmpeg."""
    return imageio_ffmpeg.get_ffmpeg_exe()


def _is_absolute(path: str) -> bool:
    """Absolute on its own: on Windows with both a drive and a root. `os.path.isabs` also
    accepts `\\tools\\ffmpeg.exe`, which means that folder on the working folder's drive."""
    return Path(path).is_absolute()


def _exts(name: str) -> list[str]:
    """Suffixes to try after `name`: on Windows, PATHEXT's (`ffmpeg` means `ffmpeg.exe`)."""
    if sys.platform != "win32":
        return [""]
    pathext = [e for e in (os.environ.get("PATHEXT") or ".COM;.EXE;.BAT;.CMD").split(";") if e]
    return ([""] if Path(name).suffix.upper() in {e.upper() for e in pathext} else []) + pathext


def _on_path(name: str) -> str | None:
    """`name` in an absolute PATH folder. Unlike `shutil.which`, never the working folder, which
    Windows searches first, and never a relative PATH entry, which means the working folder too."""
    exts = _exts(name)
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        # Windows PATH entries may be quoted ("C:\dir with spaces").
        folder = entry.strip().strip('"')
        if not folder or not _is_absolute(folder):
            continue
        for ext in exts:
            candidate = os.path.join(folder, name + ext)
            if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                return candidate
    return None


def find_executable(configured: str) -> str | None:
    """`configured` as an existing file given by absolute path, or a bare name found on PATH;
    None for "auto", empty, missing, or a relative path (the working folder never counts)."""
    if not configured or configured == AUTO:
        return None
    if os.path.basename(configured) == configured:
        return _on_path(configured)
    if not _is_absolute(configured):
        return None
    for ext in _exts(configured):
        if Path(configured + ext).is_file():
            return configured + ext
    return None


@lru_cache(maxsize=8)
def resolve_ffmpeg(configured: str = AUTO) -> str:
    """The executable to run for a `[paths] ffmpeg` value (cached per value)."""
    found = find_executable(configured)
    if found:
        return found
    if configured and configured != AUTO:
        log.warning("ffmpeg %r not found; using the bundled ffmpeg", configured)
    return bundled_ffmpeg()


@lru_cache(maxsize=8)
def resolve_ffprobe(configured: str = AUTO) -> str | None:
    """The ffprobe to run for a `[paths] ffprobe` value, or None for the in-process probe
    (imageio-ffmpeg ships no ffprobe; "auto" means the in-process probe)."""
    found = find_executable(configured)
    if not found and configured and configured != AUTO:
        log.warning("ffprobe %r not found; probing in-process", configured)
    return found
