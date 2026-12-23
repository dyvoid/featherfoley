"""Library directory walker, Windows path normalization, and manifest diffing."""

from __future__ import annotations

import hashlib
import logging
import ntpath
import os
import stat
import sys
import threading
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ScannedFile:
    file_id: str
    path: str
    root: str
    size_bytes: int
    mtime_ns: int
    ext: str


@dataclass(frozen=True)
class ManifestEntry:
    file_id: str
    path: str
    size_bytes: int
    mtime_ns: int
    status: str


@dataclass(frozen=True)
class ScanDiff:
    to_index: list[ScannedFile]
    unchanged_ids: list[str]
    missing_ids: list[str]


def to_os_path(path: str | Path) -> str:
    raw = str(path)
    if sys.platform == "win32":
        raw = raw.replace("/", "\\")
        if raw.startswith("\\\\?\\"):
            return raw
        abs_path = os.path.abspath(raw)
        if abs_path.startswith("\\\\"):
            return "\\\\?\\UNC\\" + abs_path[2:]
        return "\\\\?\\" + abs_path
    return os.path.abspath(raw)


def indexed_os_path(row: dict[str, object]) -> str | None:
    """The OS path of an indexed sound, or None when it may not be read: gone, not indexed as
    `ok`, not a regular file, or reached through a link that no longer leads to the file that
    was indexed.

    The scan follows links, so a sound may be reached through one: a link to the file, a linked
    folder or junction on its way, or a hard link. But someone who can write into a library folder
    can swap one in after the scan (a junction needs no privilege on Windows), pointing at files
    this process can read; served by the old file_id, such a file would reach LAN clients as
    "audio". So whenever a link is involved, the file is served only while it still matches the
    indexed size and modification time (rescan to serve an edited one). A plain file in a plain
    folder edited since the scan is still served: it is where it was indexed."""
    if str(row.get("status") or "ok") != "ok":
        return None
    os_path = to_os_path(str(row["path"]))
    try:
        target = os.stat(os_path)
        own = os.lstat(os_path)
        real = os.path.realpath(os_path)
    except (OSError, ValueError):
        return None
    if not stat.S_ISREG(target.st_mode):
        return None
    unchanged = target.st_size == int(str(row.get("size_bytes") or -1)) and (
        target.st_mtime_ns == int(str(row.get("mtime_ns") or -1))
    )
    linked = (
        stat.S_ISLNK(own.st_mode)
        or target.st_nlink > 1
        or os.path.normcase(normalize_path(real)) != os.path.normcase(normalize_path(os_path))
    )
    if linked and not unchanged:
        return None
    return os_path


def normalize_path(path: str | Path) -> str:
    # Slashes first so both `\\?\` and `//?/` spellings are recognized.
    raw = str(path).replace("/", "\\")
    if raw.startswith("\\\\?\\UNC\\"):
        raw = "\\\\" + raw[8:]
    elif raw.startswith("\\\\?\\"):
        raw = raw[4:]
    is_win_abs = raw.startswith("\\\\") or (
        len(raw) >= 3 and raw[0].isalpha() and raw[1] == ":" and raw[2] == "\\"
    )
    if sys.platform != "win32" and is_win_abs:
        resolved = ntpath.normpath(raw).replace("\\", "/")
    elif sys.platform != "win32":
        # Native POSIX path: backslashes are legal filename characters, so don't
        # use the slash-swapped `raw` here.
        resolved = os.path.abspath(str(path))
    else:
        resolved = os.path.abspath(raw).replace("\\", "/")
    while "//" in resolved[2:]:
        resolved = resolved[:2] + resolved[2:].replace("//", "/")
    if len(resolved) >= 2 and resolved[1] == ":":
        resolved = resolved[0].upper() + resolved[1:]
    return resolved.rstrip("/") if len(resolved) > 3 else resolved


def compute_file_id(path: str | Path) -> str:
    norm = normalize_path(path).lower()
    return hashlib.sha256(norm.encode("utf-8", errors="surrogatepass")).hexdigest()[:24]


def is_storable_path(path: str) -> bool:
    """False for a path the store cannot hold: one with an unpaired UTF-16 surrogate (legal on
    NTFS) does not encode as UTF-8."""
    try:
        path.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


class RootProbe:
    """Whether folders are reachable, asked without letting a slow one hold up the caller.

    Looking at a sleeping disk or an unreachable network share can block for tens of seconds.
    Each folder is looked at on a thread of its own, at most one at a time per folder, and a
    caller that stops waiting gets the last answer; a folder that has not answered yet counts as
    reachable, since nothing says it is gone."""

    def __init__(self) -> None:
        self._changed = threading.Condition()
        self._running: set[str] = set()
        self._last: dict[str, bool] = {}

    def check(self, roots: Sequence[str], timeout_s: float | None) -> dict[str, bool]:
        """Look at every root now and wait up to `timeout_s` for all of them together (None: as
        long as it takes). A look already under way is shared, not repeated."""
        with self._changed:
            for root in roots:
                if root not in self._running:
                    self._running.add(root)
                    threading.Thread(
                        target=self._look, args=(root,), name="root-probe", daemon=True
                    ).start()
            self._changed.wait_for(lambda: self._running.isdisjoint(roots), timeout_s)
            return {root: self._last.get(root, True) for root in roots}

    def _look(self, root: str) -> None:
        found = False
        try:
            found = os.path.isdir(to_os_path(root))
        finally:
            with self._changed:
                self._last[root] = found
                self._running.discard(root)
                self._changed.notify_all()


def is_unreachable(path: str, root: str, seen: dict[str, bool]) -> bool:
    """True when a file the walk did not find may still exist: its root is not there (a drive that
    dropped out during the walk), or a linked folder on its way leads nowhere (a link to an
    unplugged drive). A file whose folder is there, or was deleted, is really gone. `seen` caches
    the answer per folder across calls."""
    folder = path.rpartition("/")[0]
    passed: list[str] = []
    result = True
    while len(folder) > len(root.rstrip("/")):
        if folder in seen:
            result = seen[folder]
            break
        passed.append(folder)
        os_folder = to_os_path(folder)
        if os.path.exists(os_folder):
            result = False
            break
        if os.path.lexists(os_folder):
            break
        folder = folder.rpartition("/")[0]
    else:
        result = not os.path.exists(to_os_path(root))
    for f in passed:
        seen[f] = result
    return result


def walk_roots(
    roots: Iterable[str | Path],
    extensions: Iterable[str],
    limit: int | None = None,
    errors: list[str] | None = None,
) -> list[ScannedFile]:
    """Every audio file under `roots`. `errors` collects the folders and files that are there but
    could not be read, so callers can avoid treating them as deleted."""
    allowed_exts = {ext.lower() if ext.startswith(".") else f".{ext.lower()}" for ext in extensions}
    results: list[ScannedFile] = []
    seen_ids: set[str] = set()

    for root in roots:
        norm_root = normalize_path(root)
        os_root = to_os_path(norm_root)
        if not os.path.exists(os_root):
            continue

        # Junctions/symlinked dirs are followed (common for SFX libraries split
        # across drives); realpath dedup prevents ancestor-cycle loops.
        seen_dirs: set[str] = set()

        def _on_error(exc: OSError, root_path: str = os_root) -> None:
            # os.walk silently skips unreadable directories; report them so
            # callers can avoid treating the unseen files as deleted.
            if errors is not None:
                errors.append(normalize_path(exc.filename or root_path))

        for dirpath, dirnames, filenames in os.walk(os_root, followlinks=True, onerror=_on_error):
            dirnames.sort()
            filenames.sort()
            real_dir = os.path.normcase(os.path.realpath(dirpath))
            if real_dir in seen_dirs:
                dirnames[:] = []
                continue
            seen_dirs.add(real_dir)
            for fname in filenames:
                ext = os.path.splitext(fname)[1].lower()
                if ext not in allowed_exts:
                    continue
                full_os_path = os.path.join(dirpath, fname)
                try:
                    st = os.stat(full_os_path)
                except OSError:
                    # Listed but unreadable: a drive dropping out, or a link to one that is
                    # offline. Not proof that the file is gone.
                    if errors is not None:
                        errors.append(normalize_path(full_os_path))
                    continue

                norm_file = normalize_path(full_os_path)
                if not is_storable_path(norm_file):
                    # Logged only, not added to `errors`: that would protect the whole
                    # directory from being marked missing.
                    logger.warning("Skipping file whose name is not valid Unicode: %r", norm_file)
                    continue
                fid = compute_file_id(norm_file)
                if fid in seen_ids:
                    continue
                seen_ids.add(fid)

                results.append(
                    ScannedFile(
                        file_id=fid,
                        path=norm_file,
                        root=norm_root,
                        size_bytes=int(st.st_size),
                        mtime_ns=int(st.st_mtime_ns),
                        ext=ext.lstrip("."),
                    )
                )
                if limit is not None and len(results) >= limit:
                    return results

    return results


def diff_manifest(
    scanned: Iterable[ScannedFile],
    existing: dict[str, ManifestEntry],
    reindex: bool = False,
    mark_missing: bool = True,
    retry_errors: bool = True,
) -> ScanDiff:
    """What changed since `existing`. Without `retry_errors`, a file that failed to index and has
    not changed since counts as unchanged."""
    settled = {"ok"} if retry_errors else {"ok", "error"}
    to_index: list[ScannedFile] = []
    unchanged_ids: list[str] = []
    seen_ids: set[str] = set()

    for item in scanned:
        seen_ids.add(item.file_id)
        prev = existing.get(item.file_id)
        if (
            not reindex
            and prev is not None
            and prev.status in settled
            and prev.size_bytes == item.size_bytes
            and prev.mtime_ns == item.mtime_ns
            and prev.path.lower() == item.path.lower()
        ):
            unchanged_ids.append(item.file_id)
        else:
            to_index.append(item)

    missing_ids: list[str] = []
    if mark_missing:
        for fid, prev in existing.items():
            if fid not in seen_ids and prev.status != "missing":
                missing_ids.append(fid)

    return ScanDiff(
        to_index=to_index,
        unchanged_ids=unchanged_ids,
        missing_ids=missing_ids,
    )
