"""Configuration models and loader for FeatherFoley."""

from __future__ import annotations

import json
import os
import threading
import tomllib
from collections.abc import Callable
from pathlib import Path, PurePath
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

_settings_lock = threading.Lock()

DEFAULT_EXTENSIONS: list[str] = [
    ".wav",
    ".flac",
    ".aif",
    ".aiff",
    ".mp3",
    ".ogg",
    ".opus",
    ".m4a",
    ".wma",
    ".aac",
]


class LibraryConfig(BaseModel):
    roots: list[str] = Field(default_factory=list)
    extensions: list[str] = Field(default_factory=lambda: list(DEFAULT_EXTENSIONS))


class PathsConfig(BaseModel):
    data_dir: str = "./data"
    #: "auto": the bundled ffmpeg and the in-process probe (ADR 0012); or an executable path or
    #: a name on PATH to override. A relative path is relative to the config file (ADR 0036).
    ffmpeg: str = "auto"
    ffprobe: str = "auto"


class EmbeddingConfig(BaseModel):
    model_id: str = "laion/larger_clap_general"
    precision: Literal["fp16", "fp32"] = "fp16"
    window_s: float = Field(default=10.0, gt=0)
    hop_s: float = Field(default=5.0, gt=0)
    max_chunks_per_file: int = Field(default=120, ge=1)
    batch_size: int = Field(default=32, ge=1)

    @model_validator(mode="after")
    def _hop_not_larger_than_window(self) -> EmbeddingConfig:
        if self.hop_s > self.window_s:
            raise ValueError("embedding.hop_s must be <= embedding.window_s (gaps otherwise)")
        return self


class IndexingConfig(BaseModel):
    decode_workers: int = Field(default_factory=lambda: max(1, (os.cpu_count() or 4) - 2), ge=0)
    commit_every_files: int = Field(default=50, ge=1)


class SearchConfig(BaseModel):
    vector_candidates: int = Field(default=300, ge=1)
    keyword_candidates: int = Field(default=100, ge=1)
    rrf_k: int = Field(default=60, gt=0)
    default_k: int = Field(default=30, ge=1)
    vector_weight: float = Field(default=1.0, ge=0.0)
    keyword_weight: float = Field(default=1.0, ge=0.0)
    #: Raw similarity cutoffs for 1, 2, 3 and 4 match bars. Text search and Find similar score on
    #: different scales (audio against audio runs much higher), so each has its own set.
    text_match_steps: list[float] = Field(default_factory=lambda: [0.10, 0.20, 0.30, 0.40])
    similar_match_steps: list[float] = Field(default_factory=lambda: [0.30, 0.50, 0.65, 0.78])

    @model_validator(mode="after")
    def _steps_ascend(self) -> SearchConfig:
        for name in ("text_match_steps", "similar_match_steps"):
            steps: list[float] = getattr(self, name)
            if len(steps) != 4 or any(a >= b for a, b in zip(steps, steps[1:], strict=False)):
                raise ValueError(f"search.{name} must be four ascending values")
        return self


class ServerConfig(BaseModel):
    host: str = "127.0.0.1"
    port: int = Field(default=8765, ge=1, le=65535)


class ModelConfig(BaseModel):
    """When the search model is in memory (ADR 0024)."""

    start_warm: bool = True
    #: Minutes the model stays loaded after its last use: -1 keeps it until the server quits,
    #: 0 unloads it as soon as nothing uses it.
    keep_warm_minutes: int = Field(default=-1, ge=-1)


class StudioConfig(BaseModel):
    #: Memory for Studio sources and rendered effect stages, shared; LRU beyond it.
    fx_cache_mb: int = Field(default=1024, ge=64)
    #: Longest loop the loop finder suggests, in seconds; -1 lifts the limit.
    loop_max_length_s: float = Field(default=60.0, ge=-1)

    @field_validator("loop_max_length_s")
    @classmethod
    def _loop_max(cls, v: float) -> float:
        if v != -1 and v <= 0:
            raise ValueError("loop_max_length_s must be above 0, or -1 for no limit")
        return v


class OutputConfig(BaseModel):
    """How exports are encoded (ADR 0026)."""

    #: Dither on every reduction to 16-bit: plain TPDF, or noise-shaped TPDF.
    dither: Literal["tpdf", "noise_shaped"] = "tpdf"


class Config(BaseModel):
    library: LibraryConfig = Field(default_factory=LibraryConfig)
    paths: PathsConfig = Field(default_factory=PathsConfig)
    embedding: EmbeddingConfig = Field(default_factory=EmbeddingConfig)
    indexing: IndexingConfig = Field(default_factory=IndexingConfig)
    search: SearchConfig = Field(default_factory=SearchConfig)
    server: ServerConfig = Field(default_factory=ServerConfig)
    studio: StudioConfig = Field(default_factory=StudioConfig)
    model: ModelConfig = Field(default_factory=ModelConfig)
    output: OutputConfig = Field(default_factory=OutputConfig)
    variants: dict[str, dict[str, Any]] = Field(default_factory=dict)

    @property
    def db_dir(self) -> Path:
        return Path(self.paths.data_dir) / "lancedb"

    @property
    def peaks_dir(self) -> Path:
        return Path(self.paths.data_dir) / "peaks"

    @property
    def transcode_dir(self) -> Path:
        return Path(self.paths.data_dir) / "transcode_cache"

    @property
    def chains_dir(self) -> Path:
        """Saved effects chains, one JSON file each (`chain_files`, ADR 0043)."""
        return Path(self.paths.data_dir) / "chains"

    @property
    def settings_file(self) -> Path:
        return Path(self.paths.data_dir) / "settings.json"

    def save_library_roots(self, roots: list[str]) -> None:
        with _settings_lock:
            self._save_library_roots_locked(roots)

    def _save_library_roots_locked(self, roots: list[str]) -> None:
        """Write the roots to `settings.json`; the caller holds `_settings_lock`."""
        from .scan import normalize_path

        cleaned: list[str] = []
        seen: set[str] = set()
        for r in roots:
            if not r or not str(r).strip():
                continue
            norm = normalize_path(r)
            low = norm.lower()
            if low not in seen:
                seen.add(low)
                cleaned.append(norm)
        sf = self.settings_file
        sf.parent.mkdir(parents=True, exist_ok=True)
        payload: dict[str, Any] = {}
        if sf.is_file():
            try:
                loaded = json.loads(sf.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    payload = loaded
            except Exception:
                payload = {}
        payload["roots"] = cleaned
        tmp = sf.with_suffix(f".json.{os.getpid()}.{threading.get_ident()}.tmp")
        try:
            tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
            tmp.replace(sf)
        except Exception:
            try:
                if tmp.is_file():
                    tmp.unlink()
            except Exception:
                pass
            raise
        # Only once the file is written: a failed write must not leave the process
        # running on roots that were never saved.
        self.library.roots = cleaned

    def reload_library_roots(self) -> list[str]:
        """The library roots, read again from `settings.json` (the one place they are saved) so a
        long-running process sees roots another process added or removed. Without a readable
        file, the roots from `config.toml` stay."""
        with _settings_lock:
            return self._reload_library_roots_locked()

    def _reload_library_roots_locked(self) -> list[str]:
        sf = self.settings_file
        if sf.is_file():
            try:
                data = json.loads(sf.read_text(encoding="utf-8"))
                if isinstance(data, dict) and isinstance(data.get("roots"), list):
                    self.library.roots = [str(r) for r in data["roots"] if str(r).strip()]
            except Exception:
                pass
        return list(self.library.roots)

    def update_library_roots(self, change: Callable[[list[str]], list[str]]) -> list[str]:
        """Read the saved roots, apply `change` and save, all under one hold of the settings lock
        so overlapping updates (UI and CLI, a double click) cannot lose each other's change.
        `change` gets the current roots and returns the new ones; it may raise to abort. Nothing
        is written when it returns them unchanged. Returns the roots after the update."""
        with _settings_lock:
            current = [r for r in self._reload_library_roots_locked() if str(r).strip()]
            new = change(list(current))
            if new != current:
                self._save_library_roots_locked(new)
            return list(self.library.roots)

    def with_overrides(self, overrides: dict[str, Any]) -> Config:
        data = self.model_dump()
        _deep_merge(data, overrides)
        return Config.model_validate(data)

    def apply_variant(self, variant_name: str) -> Config:
        if variant_name not in self.variants:
            raise KeyError(
                f"Unknown config variant '{variant_name}'. Available: {list(self.variants)}"
            )
        return self.with_overrides(self.variants[variant_name])


def _deep_merge(base: dict[str, Any], updates: dict[str, Any]) -> None:
    for key, val in updates.items():
        if isinstance(val, dict) and isinstance(base.get(key), dict):
            _deep_merge(base[key], val)
        else:
            base[key] = val


#: The folder FeatherFoley runs from when it is a checkout (the parent of the package folder,
#: `backend/`): its config.toml is the one the app started from there uses.
INSTALL_DIR = Path(__file__).resolve().parent.parent


class ConfigNotFoundError(FileNotFoundError):
    """No config anywhere FeatherFoley looks: using defaults would open an empty library in
    whatever folder the caller is in and answer every search with nothing."""


def find_config() -> Path | None:
    """The config to use when none is given (ADR 0025, ADR 0036): FEATHERFOLEY_CONFIG, then the
    config.toml of the install this runs from, so a command run from any folder opens the library
    the app there serves. Never a config in the working folder: one shipped in a downloaded pack
    or repo would choose the executables the CLI runs."""
    env_path = os.environ.get("FEATHERFOLEY_CONFIG")
    if env_path:
        return Path(env_path)
    installed = INSTALL_DIR / "config.toml"
    return installed if installed.is_file() else None


def _relative_to_config(value: str, path_type: type[PurePath] = Path) -> bool:
    """True for an executable path to complete against the config's folder: one with a folder
    part and neither a drive nor a root. Bare names stay PATH lookups; absolute paths stay as
    they are. Half-anchored Windows paths, `D:tools\\ffmpeg.exe` (the working folder on D:) and
    `\\tools\\ffmpeg.exe` (that folder on some drive), are left as they are too: not absolute,
    so `find_executable` refuses them and the bundled ffmpeg runs (ADR 0036)."""
    path = path_type(value)
    return len(path.parts) > 1 and not path.drive and not path.root


def load_config(config_path: str | Path | None = None, *, required: bool = False) -> Config:
    """The config at `config_path`, or the one `find_config` finds. Without one: defaults, or
    with `required`, `ConfigNotFoundError` (what front ends that open the user's library use)."""
    resolved = Path(config_path) if config_path is not None else find_config()
    if required and (resolved is None or not resolved.is_file()):
        raise ConfigNotFoundError(
            "No FeatherFoley config found. Start FeatherFoley once with start.bat (it creates "
            "config.toml), pass --config PATH, or set FEATHERFOLEY_CONFIG."
            if resolved is None
            else f"Config file not found: {resolved}"
        )

    if resolved is not None and resolved.is_file():
        with resolved.open("rb") as f:
            raw = tomllib.load(f)
        cfg = Config.model_validate(raw)
        if not Path(cfg.paths.data_dir).is_absolute():
            cfg.paths.data_dir = str((resolved.parent / cfg.paths.data_dir).resolve())
        # A relative executable path is relative to the config, never the working folder; a bare
        # name stays a PATH lookup (ADR 0036).
        for key in ("ffmpeg", "ffprobe"):
            value = getattr(cfg.paths, key)
            if _relative_to_config(value):
                setattr(cfg.paths, key, str((resolved.parent / value).resolve()))
    else:
        cfg = Config()
        cfg.paths.data_dir = str(Path(cfg.paths.data_dir).resolve())

    cfg.reload_library_roots()
    return cfg
