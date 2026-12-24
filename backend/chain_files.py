"""Saved effects chains: one JSON chain file each in the data folder's `chains` folder (ADR 0043).

The file name without `.json` is the chain's name, and the folder is the only record: a chain file
copied in, renamed or deleted there is imported, renamed or gone at the next read. The format is
the one of ADR 0013. This is the one place that reads, checks and writes chain files, for the
Studio (through `chain_routes`), the CLI and MCP.

The effects code is imported where it is used, so the CLI's import path stays light.
"""

from __future__ import annotations

import json
import os
import tempfile
import unicodedata
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

from .commands import CommandError, parse_model, validation_message
from .config import Config
from .filenames import MAX_STEM, is_reserved_stem, usable_in_name
from .scan import to_os_path

if TYPE_CHECKING:
    from .fx.chain import ChainSpec

EXTENSION = ".json"
#: Largest chain file read: far above any real chain, so a stray file is refused, not loaded.
MAX_FILE_BYTES = 2_000_000


def is_chain_path(ref: str) -> bool:
    """`ref` names a chain file, not a saved chain: it has a folder separator or ends in .json.
    No saved name can hold either, so the two never overlap."""
    return "/" in ref or "\\" in ref or ref.lower().endswith(EXTENSION)


def clean_name(name: str) -> str:
    """`name` as a chain can be saved under: also a file name every system here takes. Refused,
    not altered, when it is not one, so a chain is never found under a name nobody typed."""
    text = unicodedata.normalize("NFC", name).strip()
    if text.lower().endswith(EXTENSION):
        text = text[: -len(EXTENSION)].rstrip()
    if not text:
        raise CommandError("invalid_argument", "Give the chain a name.")
    if len(text) > MAX_STEM:
        raise CommandError("invalid_argument", f"The name is longer than {MAX_STEM} characters.")
    if not usable_in_name(text) or not text.isprintable():
        raise CommandError("invalid_argument", 'A name cannot contain < > : " / \\ | ? *')
    if text.startswith(".") or text.endswith(".") or text.lower().endswith(EXTENSION):
        raise CommandError("invalid_argument", "A name cannot start or end with a dot.")
    if is_reserved_stem(text):
        raise CommandError("invalid_argument", f"Windows does not allow the name {text}.")
    return text


def saved_chains(config: Config) -> dict[str, Path]:
    """Every saved chain's file by its name, in alphabetical order."""
    folder = config.chains_dir
    try:
        with os.scandir(to_os_path(folder)) as entries:
            files = [
                e.name
                for e in entries
                if e.name.lower().endswith(EXTENSION) and not e.name.startswith(".") and e.is_file()
            ]
    except FileNotFoundError:
        return {}
    except OSError as exc:
        raise CommandError("failed", f"Could not read {folder}: {exc}") from exc
    names = sorted((f[: -len(EXTENSION)], f) for f in files)
    names.sort(key=lambda n: _key(n[0]))
    return {name: folder / file for name, file in names if name}


def _key(name: str) -> str:
    """Names that differ only in case or Unicode form are one chain, as on Windows."""
    return unicodedata.normalize("NFC", name).casefold()


def find_chain(config: Config, name: str) -> Path | None:
    """The saved chain called `name`. The name is only compared with the folder's entries, never
    made into a path, so it cannot reach another folder."""
    saved = saved_chains(config)
    if name in saved:
        return saved[name]
    wanted = _key(name.strip())
    return next((path for known, path in saved.items() if _key(known) == wanted), None)


def read_chain_file(path: Path) -> dict[str, Any]:
    """The JSON object in a chain file; its content is not checked yet (`parse_chain`)."""
    os_path = to_os_path(path)
    try:
        if os.path.getsize(os_path) > MAX_FILE_BYTES:
            raise CommandError("invalid_argument", f"Not a chain file (too large): {path.name}")
        with open(os_path, encoding="utf-8-sig") as f:
            data = json.load(f)
    except OSError as exc:
        raise CommandError("failed", f"Could not read {path.name}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise CommandError(
            "invalid_argument",
            f"Not a chain file: {path.name} is not valid JSON (line {exc.lineno})",
        ) from exc
    except (ValueError, RecursionError) as exc:  # not UTF-8, or nested without end
        raise CommandError("invalid_argument", f"Not a chain file: {path.name}") from exc
    return chain_object(data)


def chain_object(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise CommandError("invalid_argument", "A chain is a JSON object.")
    return data


def _chain_spec(data: dict[str, Any]) -> ChainSpec:
    """The chain's own fields, checked. It has no region (that is per sound) and no stop_after
    (a Studio view)."""
    from .fx.chain import ChainSpec

    for key in ("region", "stop_after"):
        if data.get(key) is not None:
            raise CommandError("invalid_argument", f"A chain file cannot set {key}.")
    return parse_model(ChainSpec, data, "Invalid chain: ")


def parse_chain(data: dict[str, Any]) -> ChainSpec:
    """A chain ready to render, checked. A module that is off is not: it changes nothing."""
    from .fx.chain import prepare

    spec = _chain_spec(data)
    try:
        prepare(spec)
    except ValueError as exc:
        reason = " ".join(str(exc).split())
        raise CommandError("invalid_argument", f"Invalid chain: {reason}") from exc
    return spec


def current_chain(data: dict[str, Any]) -> dict[str, Any]:
    """A chain as it is saved and opened in the Studio: every module, also one that is off, in
    its module's current version with all its parameters filled in."""
    from .fx.modules import MODULES

    spec = _chain_spec(data)
    modules: list[dict[str, Any]] = []
    for m in spec.modules:
        definition = MODULES[m.type]
        try:
            params = definition.parse_params(m.version, m.params)
        except ValueError as exc:
            reason = validation_message(exc) if isinstance(exc, ValidationError) else str(exc)
            raise CommandError(
                "invalid_argument", f"Invalid chain: {definition.label}: {reason}"
            ) from exc
        modules.append(
            {
                "id": m.id,
                "type": m.type,
                "version": definition.version,
                "enabled": m.enabled,
                "params": params.model_dump(mode="json"),
            }
        )
    return {
        "version": spec.version,
        "modules": modules,
        "output_gain_db": spec.output_gain_db,
        "mono": spec.mono,
    }


def chain_text(chain: dict[str, Any]) -> str:
    """A chain file's text."""
    return json.dumps(chain, indent=2, ensure_ascii=False) + "\n"


def open_chain(config: Config, name: str) -> dict[str, Any]:
    """The saved chain called `name`, as `current_chain` gives it."""
    path = find_chain(config, name)
    if path is None:
        raise CommandError("not_found", f"No saved chain is called {name!r}.")
    return current_chain(read_chain_file(path))


def save_chain(
    config: Config, name: str, data: dict[str, Any], *, replace: bool = False
) -> tuple[Path, bool]:
    """Write a chain under `name`; returns its file and whether it replaced one. A name in use is
    refused without `replace`. Written beside its target first, so a failure leaves no half file."""
    stem = clean_name(name)
    text = chain_text(current_chain(data))
    existing = find_chain(config, stem)
    if existing is not None and not replace:
        raise CommandError("invalid_argument", f"A chain called {existing.stem!r} already exists.")
    target = existing or config.chains_dir / f"{stem}{EXTENSION}"
    tmp: str | None = None
    try:
        folder = to_os_path(config.chains_dir)
        os.makedirs(folder, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".", suffix=".tmp", dir=folder)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(tmp, to_os_path(target))
    except OSError as exc:
        if tmp is not None:
            with suppress(OSError):
                os.remove(tmp)
        raise CommandError("failed", f"Could not save the chain: {exc}") from exc
    return target, existing is not None
