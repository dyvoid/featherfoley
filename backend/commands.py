"""The shared command layer: every capability the CLI, MCP and API expose, defined once.

A command has a name, a typed parameter model, a typed result model and a function that runs it
against a `CommandContext`. Front ends never carry their own logic: they build the parameters,
call `run_command` and render the result (a table, JSON, an MCP payload). Failures are always a
`CommandError` with a stable `code`; `EXIT_CODES` maps each code to the CLI's exit status.

Adding a capability: define its params and result models, write the function and register it
with `@command(...)`. The registry (`COMMANDS`) is what later milestones generate the MCP tools
and the agent reference from, so parameter and field descriptions are user-facing text.
"""

from __future__ import annotations

import importlib
import json
from collections.abc import Callable
from contextlib import suppress
from dataclasses import asdict, dataclass, replace
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, Generic, Literal, Protocol, TypeVar

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

from .config import Config
from .search_types import MAX_K, SearchMode, SortMode

# The engine, the store and the model are imported where a command runs, not here: a CLI call
# that a running server answers must not pay for loading torch and LanceDB.
if TYPE_CHECKING:
    from .embed_common import EmbedderProtocol
    from .scan import RootProbe
    from .search import SearchEngine, SearchHit
    from .store import SearchFilters, SfxStore, UserDataRecord


def _not_blank(v: str) -> str:
    s = v.strip()
    if not s:
        raise ValueError("must not be empty")
    return s


#: Text with surrounding whitespace removed; blank is refused.
NonBlank = Annotated[str, AfterValidator(_not_blank)]
#: A sound reference: a file_id or a path.
SoundRef = NonBlank


# --- Errors -------------------------------------------------------------------------------------

ErrorCode = Literal[
    "usage",
    "invalid_argument",
    "not_found",
    "model_mismatch",
    "backend_unavailable",
    "failed",
    "internal",
]

#: HTTP status per error code, for the server's command endpoint.
HTTP_STATUS: dict[str, int] = {
    "usage": 400,
    "invalid_argument": 400,
    "not_found": 404,
    "model_mismatch": 409,
    "backend_unavailable": 503,
    "failed": 422,
    "internal": 500,
}

#: Exit status per error code. 0 is success; the table is part of the CLI contract.
EXIT_CODES: dict[str, int] = {
    "usage": 2,
    "invalid_argument": 2,
    "not_found": 3,
    "model_mismatch": 4,
    "backend_unavailable": 5,
    "failed": 1,
    "internal": 1,
}


class CommandError(Exception):
    """A command failed in a way the caller should see: a stable code plus a readable message."""

    def __init__(self, code: ErrorCode, message: str) -> None:
        super().__init__(message)
        self.code: ErrorCode = code
        self.message = message

    @property
    def exit_code(self) -> int:
        return EXIT_CODES[self.code]

    def to_dict(self) -> dict[str, Any]:
        return {"error": {"code": self.code, "message": self.message}}


# --- Context ------------------------------------------------------------------------------------


class BackgroundIndexer(Protocol):
    """The server's background indexer (`api.BackgroundIndexManager`), as commands see it."""

    def get_status(self) -> dict[str, Any]: ...

    def trigger_scan(self, reindex: bool = False) -> None: ...


class CommandContext:
    """What a command runs against. The store and the search engine open on first use, and the
    CLAP model loads only when a command actually needs it (text or audio-file queries, indexing).
    """

    def __init__(
        self,
        config: Config,
        store: SfxStore | None = None,
        embedder: EmbedderProtocol | None = None,
        log: Callable[[str], None] | None = None,
        engine: SearchEngine | None = None,
        indexer: BackgroundIndexer | None = None,
        library_only: bool = False,
    ) -> None:
        self.config = config
        #: The caller may read only the library (a remote MCP client, ADR 0023): a sound must be
        #: an indexed one, and a chain an object or a saved one rather than any file here.
        self.library_only = library_only
        self._store = store
        self.embedder = embedder
        self._log = log
        #: A running server's background indexer; None in a CLI process, which has none.
        self.indexer = indexer
        if engine is not None:
            # A running server's warm engine; cached_property reads the instance dict first.
            self.__dict__["engine"] = engine

    @cached_property
    def store(self) -> SfxStore:
        from .store import SfxStore

        return self._store if self._store is not None else SfxStore(self.config.db_dir)

    @cached_property
    def engine(self) -> SearchEngine:
        from .search import SearchEngine

        return SearchEngine(config=self.config, store=self.store, embedder=self.embedder)

    def log(self, message: str) -> None:
        """Progress and diagnostics: never part of a command's result (the CLI sends it to stderr)."""
        if self._log is not None:
            self._log(message)


# --- Registry -----------------------------------------------------------------------------------

P = TypeVar("P", bound=BaseModel)
R = TypeVar("R", bound=BaseModel)


@dataclass(frozen=True)
class Command(Generic[P, R]):
    name: str
    summary: str
    params: type[P]
    result: type[R]
    run: Callable[[CommandContext, P], R]
    #: Quick: a running server may run it (CLI2). Long commands (index, eval) never go there.
    server: bool = False
    #: Changes the library (index, settings or user data). A library has one writer at a time:
    #: the server serving it, when one runs. So a write that may run on the server goes there
    #: whenever one serves this library and runs in-process only when none does; a write that
    #: may not (index) is refused while one does (CLI3, ADR 0013).
    writes: bool = False
    #: Embeds the query with the model: a server may answer only if it runs the CLI's model.
    #: The rest only read or change the index, so any server serving the library will do.
    uses_model: bool = False


COMMANDS: dict[str, Command[Any, Any]] = {}


def command(
    name: str,
    params: type[P],
    result: type[R],
    *,
    server: bool = False,
    writes: bool = False,
    uses_model: bool = False,
) -> Callable[[Callable[[CommandContext, P], R]], Callable[[CommandContext, P], R]]:
    def register(fn: Callable[[CommandContext, P], R]) -> Callable[[CommandContext, P], R]:
        summary = (fn.__doc__ or "").strip().splitlines()[0] if fn.__doc__ else name
        COMMANDS[name] = Command(
            name=name,
            summary=summary,
            params=params,
            result=result,
            run=fn,
            server=server,
            writes=writes,
            uses_model=uses_model,
        )
        return fn

    return register


def format_eta(seconds: float) -> str:
    """Duration as its two largest units: "45s", "12m 30s", "3h 35m", "2d 4h"."""
    total = max(0, round(seconds))
    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)
    if days:
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h {minutes}m"
    if minutes:
        return f"{minutes}m {secs}s"
    return f"{secs}s"


def validation_message(exc: ValidationError) -> str:
    parts: list[str] = []
    for err in exc.errors():
        loc = ".".join(str(p) for p in err.get("loc", ()) if p != "__root__")
        msg = str(err.get("msg", "invalid value"))
        msg = msg.removeprefix("Value error, ")
        parts.append(f"{loc}: {msg}" if loc else msg)
    return "; ".join(parts) or "invalid parameters"


M = TypeVar("M", bound=BaseModel)


def parse_model(model: type[M], raw: dict[str, Any], prefix: str = "") -> M:
    """Validate raw parameters against `model`; a bad value is an `invalid_argument` error, its
    message starting with `prefix`."""
    try:
        return model.model_validate(raw)
    except ValidationError as exc:
        raise CommandError("invalid_argument", prefix + validation_message(exc)) from exc


def parse_params(name: str, params: BaseModel | dict[str, Any]) -> BaseModel:
    """Validate raw parameters for command `name`; a bad value is an `invalid_argument` error."""
    cmd = COMMANDS.get(name)
    if cmd is None:
        raise CommandError("usage", f"Unknown command: {name}")
    if isinstance(params, cmd.params):
        return params
    raw = params.model_dump() if isinstance(params, BaseModel) else params
    return parse_model(cmd.params, raw)


def run_command(name: str, ctx: CommandContext, params: BaseModel | dict[str, Any]) -> BaseModel:
    """Run a registered command. Every failure leaves as a `CommandError`."""
    from .model_worker import ModelLoadError
    from .store import ModelMismatchError

    parsed = parse_params(name, params)
    try:
        return COMMANDS[name].run(ctx, parsed)
    except CommandError:
        raise
    except ModelMismatchError as exc:
        raise CommandError("model_mismatch", str(exc)) from exc
    except ModelLoadError as exc:
        raise CommandError(
            "backend_unavailable", f"The search model could not be loaded: {exc}"
        ) from exc
    except Exception as exc:  # noqa: BLE001 - the boundary: anything else is a bug or an I/O fault
        raise CommandError("internal", f"{type(exc).__name__}: {exc}") from exc


# --- Hits ---------------------------------------------------------------------------------------

#: Tag keys worth showing in a one-line summary, most descriptive first (matched case-insensitively).
#: Everything else (encoder, dates, coding history, technical iXML fields) is noise in a summary.
SUMMARY_TAG_KEYS: tuple[str, ...] = (
    "title",
    "description",
    "bext_description",
    "ixml_description",
    "ixml_fxname",
    "comment",
    "ixml_note",
    "ixml_notes",
    "ixml_category",
    "ixml_subcategory",
    "ixml_catid",
    "keywords",
    "ixml_keywords",
    "genre",
    "album",
    "artist",
)
SUMMARY_MAX_TAGS = 6
SUMMARY_MAX_VALUE_CHARS = 100


def summarize_tags(tags: dict[str, Any], filename: str = "") -> str:
    """A short `key: value | ...` line from the descriptive tags, skipping repeats of the name."""
    by_key = {str(k).lower(): str(v).strip() for k, v in tags.items() if str(v).strip()}
    seen = {Path(filename).stem.lower()} if filename else set()
    parts: list[str] = []
    for key in SUMMARY_TAG_KEYS:
        val = by_key.get(key)
        if not val or val.lower() in seen:
            continue
        seen.add(val.lower())
        if len(val) > SUMMARY_MAX_VALUE_CHARS:
            val = val[: SUMMARY_MAX_VALUE_CHARS - 1].rstrip() + "…"
        parts.append(f"{key}: {val}")
        if len(parts) >= SUMMARY_MAX_TAGS:
            break
    return " | ".join(parts)


class HitScores(BaseModel):
    rrf_score: float = Field(description="Fused rank score; higher is better.")
    clap_score: float | None = Field(description="Audio-text similarity, when the query used it.")
    bm25_score: float | None = Field(description="Keyword score, when the query used it.")
    match_level: int | None = Field(
        description=(
            "Match strength from 0 (very weak) to 4 (strong), graded for the kind of search "
            "that found the sound; null when there is no audio score."
        )
    )
    close_match: bool | None = Field(
        description="The match is strong enough to count as a close one (level 2 or more)."
    )


class CompactHit(BaseModel):
    """One search result, trimmed to what picking a sound needs."""

    file_id: str
    path: str
    filename: str
    duration_s: float
    format: str
    sample_rate: int
    channels: int
    lufs_integrated: float | None
    loop_score: float | None
    tags_summary: str = Field(description="The most descriptive embedded tags on one line.")
    best_offset_s: float = Field(description="Start of the best-matching window, in seconds.")
    best_end_s: float
    scores: HitScores
    favorite: bool
    user_tags: list[str]


class FullHit(CompactHit):
    """A search result with every stored field, including the full embedded tag set."""

    root: str
    folder: str
    peak_dbfs: float
    tags: dict[str, Any]
    search_text: str
    best_chunk_idx: int
    has_match: bool
    note: str


def compact_hit(hit: SearchHit) -> CompactHit:
    return CompactHit(
        file_id=hit.file_id,
        path=hit.path,
        filename=hit.filename,
        duration_s=round(hit.duration_s, 3),
        format=hit.format,
        sample_rate=hit.sample_rate,
        channels=hit.channels,
        lufs_integrated=(
            round(hit.lufs_integrated, 2) if hit.lufs_integrated is not None else None
        ),
        loop_score=round(hit.loop_score, 3) if hit.loop_score is not None else None,
        tags_summary=summarize_tags(hit.tags, hit.filename),
        best_offset_s=round(hit.best_offset_s, 3),
        best_end_s=round(hit.best_end_s, 3),
        scores=HitScores(
            rrf_score=round(hit.rrf_score, 6),
            clap_score=round(hit.clap_score, 4) if hit.clap_score is not None else None,
            bm25_score=round(hit.bm25_score, 4) if hit.bm25_score is not None else None,
            match_level=hit.match_level,
            close_match=hit.close_match,
        ),
        favorite=hit.favorite,
        user_tags=list(hit.user_tags),
    )


def full_hit(hit: SearchHit) -> FullHit:
    return FullHit(
        **compact_hit(hit).model_dump(),
        root=hit.root,
        folder=hit.folder,
        peak_dbfs=round(hit.peak_dbfs, 2),
        tags=hit.tags,
        search_text=hit.search_text,
        best_chunk_idx=hit.best_chunk_idx,
        has_match=hit.has_match,
        note=hit.note,
    )


def _hits(hits: list[SearchHit], detail: bool) -> list[CompactHit]:
    return [full_hit(h) if detail else compact_hit(h) for h in hits]


# --- Shared parameters --------------------------------------------------------------------------


class FilterParams(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    min_duration: float | None = Field(None, ge=0, description="Minimum duration in seconds.")
    max_duration: float | None = Field(None, ge=0, description="Maximum duration in seconds.")
    min_lufs: float | None = Field(None, description="Minimum integrated loudness (LUFS).")
    max_lufs: float | None = Field(None, description="Maximum integrated loudness (LUFS).")
    sample_rate: int | None = Field(None, gt=0, description="Only this sample rate, in Hz.")
    channels: int | None = Field(None, gt=0, description="Only this channel count.")
    format: str | None = Field(None, description="Only this audio format (e.g. wav, flac).")
    root: str | None = Field(None, description="Only files under this library root.")
    folders: list[NonBlank] | None = Field(
        None, description="Only files under one of these folders (paths as indexed)."
    )
    favorites_only: bool = Field(False, description="Only favorited sounds.")
    user_tag: str | None = Field(None, description="Only sounds with this user tag.")
    min_loop_score: float | None = Field(
        None, ge=0, le=1, description="Minimum loopability score, 0 to 1."
    )

    @model_validator(mode="after")
    def _ranges_in_order(self) -> FilterParams:
        for lo, hi in (("min_duration", "max_duration"), ("min_lufs", "max_lufs")):
            lo_v, hi_v = getattr(self, lo), getattr(self, hi)
            if lo_v is not None and hi_v is not None and lo_v > hi_v:
                raise ValueError(f"{lo} is above {hi}")
        return self

    def to_filters(self) -> SearchFilters:
        from .store import SearchFilters

        return SearchFilters(
            min_duration=self.min_duration,
            max_duration=self.max_duration,
            min_lufs=self.min_lufs,
            max_lufs=self.max_lufs,
            sample_rates=[self.sample_rate] if self.sample_rate is not None else None,
            channels=[self.channels] if self.channels is not None else None,
            formats=[self.format.lower().lstrip(".")] if self.format else None,
            roots=[self.root] if self.root else None,
            folders=list(self.folders) if self.folders else None,
            favorites_only=self.favorites_only,
            user_tag=self.user_tag,
            min_loop_score=self.min_loop_score,
        )


def _k_field(default_doc: str) -> Any:
    return Field(
        None, ge=1, le=MAX_K, description=f"Results per query, 1 to {MAX_K}. {default_doc}"
    )


# --- search -------------------------------------------------------------------------------------

MAX_QUERIES = 20


class SearchPageParams(FilterParams):
    """One page of one search: what the `search` command and the HTTP search route share."""

    k: int | None = _k_field("Default: the configured default_k.")
    offset: int = Field(0, ge=0, description="Skip this many results (paging).")
    mode: SearchMode = Field("hybrid", description="hybrid, audio_only or keyword_only.")
    sort: SortMode = Field(
        "relevance",
        description=(
            "relevance, name_asc, name_desc, duration_asc, duration_desc, lufs_asc or lufs_desc."
        ),
    )


class SearchParams(SearchPageParams):
    queries: list[str] = Field(
        min_length=1,
        max_length=MAX_QUERIES,
        description=(
            "One or more queries, each run with the same filters. Natural language and keywords; "
            'inline filters work too (dur:<2, fmt:wav, loop:true, fav:true, tag:x, -exclude, "phrase").'
        ),
    )
    detail: bool = Field(False, description="Return every stored field and the full tag set.")

    @field_validator("queries")
    @classmethod
    def _no_blank_queries(cls, v: list[str]) -> list[str]:
        if any(not q.strip() for q in v):
            raise ValueError("queries must not be empty")
        return v


class LibrarySearchParams(SearchPageParams):
    """The HTTP search route's request: one query, which may be blank to list by filters alone
    (the web app's library view). Unknown fields are refused, so a client that drifts from these
    names hears about it instead of losing a filter."""

    model_config = ConfigDict(extra="forbid")

    query: str = Field("", description="Natural language and keywords, with inline filters.")


def search_page(
    ctx: CommandContext, query: str, p: SearchPageParams
) -> tuple[list[SearchHit], int]:
    """One page of hits for `query` and how many match before paging. Shared by the `search`
    command and the HTTP search route, so every client pages, sorts and filters the same way."""
    return ctx.engine.search_page(
        query=query, k=p.k, offset=p.offset, mode=p.mode, sort=p.sort, filters=p.to_filters()
    )


class QueryResults(BaseModel):
    query: str
    offset: int
    count: int
    total: int = Field(description="How many sounds match, before paging.")
    results: list[FullHit | CompactHit] = Field(
        description="Compact hits, or full hits when detail is set."
    )


class SearchResult(BaseModel):
    mode: SearchMode
    sort: SortMode
    searches: list[QueryResults] = Field(description="One entry per query, in the order given.")


@command("search", SearchParams, SearchResult, server=True, uses_model=True)
def search(ctx: CommandContext, p: SearchParams) -> SearchResult:
    """Search the library by description, keywords and filters."""
    out: list[QueryResults] = []
    for q in p.queries:
        hits, total = search_page(ctx, q, p)
        out.append(
            QueryResults(
                query=q,
                offset=p.offset,
                count=len(hits),
                total=total,
                results=_hits(hits, p.detail),
            )
        )
    return SearchResult(mode=p.mode, sort=p.sort, searches=out)


# --- similar ------------------------------------------------------------------------------------


class SimilarParams(BaseModel):
    reference: SoundRef = Field(
        min_length=1, description="A file_id, an indexed path, or any audio file on disk."
    )
    k: int | None = _k_field("Default: the configured default_k.")
    detail: bool = Field(False, description="Return every stored field and the full tag set.")


class SimilarResult(BaseModel):
    reference: str
    count: int
    results: list[FullHit | CompactHit] = Field(
        description="Compact hits, or full hits when detail is set."
    )


def similar_hits(
    ctx: CommandContext, reference: str, k: int | None, library_only: bool = False
) -> list[SearchHit]:
    """The sounds most like `reference`: a file_id, an indexed path or, unless `library_only`,
    any audio file on disk. Shared by the `similar` command and the HTTP route, which serves
    LAN clients and so takes only library sounds."""
    from .decode import DecodeError

    if library_only and ctx.store.get_file_by_id_or_path(reference) is None:
        raise CommandError("not_found", f"Sound not found: {reference}")
    try:
        return ctx.engine.find_similar(file_id_or_path=reference, k=k)
    except FileNotFoundError as exc:
        raise CommandError("not_found", str(exc)) from exc
    except DecodeError as exc:
        raise CommandError("invalid_argument", f"Not a readable audio file: {reference}") from exc
    except ValueError as exc:
        raise CommandError("failed", str(exc)) from exc


@command("similar", SimilarParams, SimilarResult, server=True, uses_model=True)
def similar(ctx: CommandContext, p: SimilarParams) -> SimilarResult:
    """Find sounds that sound like a reference file."""
    hits = similar_hits(ctx, p.reference, p.k, library_only=ctx.library_only)
    return SimilarResult(reference=p.reference, count=len(hits), results=_hits(hits, p.detail))


# --- detail -------------------------------------------------------------------------------------


class DetailParams(BaseModel):
    sound: SoundRef = Field(min_length=1, description="A file_id or an indexed file path.")


class ChunkInfo(BaseModel):
    chunk_idx: int
    start_s: float
    end_s: float


class SoundDetail(BaseModel):
    """Everything stored about one sound."""

    file_id: str
    path: str
    filename: str
    root: str
    size_bytes: int
    format: str
    duration_s: float
    sample_rate: int
    channels: int
    lufs_integrated: float | None
    peak_dbfs: float
    loop_score: float | None
    tags: dict[str, Any]
    tags_summary: str
    search_text: str
    embedding_model: str
    status: str = Field(description="ok, error or missing.")
    favorite: bool
    user_tags: list[str]
    note: str
    chunks: list[ChunkInfo] = Field(description="The embedded analysis windows.")


_SILENCE_DBFS = -120.0


def _round_or(val: Any, digits: int, default: float) -> float:
    return round(float(val), digits) if val is not None else default


def _opt_round(val: Any, digits: int) -> float | None:
    return round(float(val), digits) if val is not None else None


@command("detail", DetailParams, SoundDetail, server=True)
def detail(ctx: CommandContext, p: DetailParams) -> SoundDetail:
    """Everything stored about one sound: metadata, tags, analysis windows, user data."""
    from .store import UserDataRecord

    st = ctx.store
    row = st.get_file_by_id_or_path(p.sound)
    if row is None:
        raise CommandError("not_found", f"Sound not found: {p.sound}")
    fid = str(row["file_id"])
    user = st.get_user_data_map([fid]).get(fid, UserDataRecord(file_id=fid))
    try:
        tags = json.loads(str(row.get("tags_json") or "{}"))
    except ValueError:
        tags = {}
    filename = Path(str(row["path"])).name
    return SoundDetail(
        file_id=fid,
        path=str(row["path"]),
        filename=filename,
        root=str(row.get("root") or ""),
        size_bytes=int(row.get("size_bytes") or 0),
        format=str(row.get("format") or ""),
        duration_s=round(float(row.get("duration_s") or 0.0), 3),
        sample_rate=int(row.get("sample_rate") or 0),
        channels=int(row.get("channels") or 0),
        lufs_integrated=_opt_round(row.get("lufs_integrated"), 2),
        peak_dbfs=_round_or(row.get("peak_dbfs"), 2, _SILENCE_DBFS),
        loop_score=_opt_round(row.get("loop_score"), 3),
        tags=tags,
        tags_summary=summarize_tags(tags, filename),
        search_text=str(row.get("search_text") or ""),
        embedding_model=str(row.get("embedding_model") or ""),
        status=str(row.get("status") or "ok"),
        favorite=user.favorite,
        user_tags=list(user.user_tags),
        note=user.note,
        chunks=[
            ChunkInfo(
                chunk_idx=int(c["chunk_idx"]),
                start_s=round(float(c["start_s"]), 2),
                end_s=round(float(c["end_s"]), 2),
            )
            for c in st.get_chunks_for_file(fid, include_vec=False)
        ],
    )


# --- stats --------------------------------------------------------------------------------------


class StatsParams(BaseModel):
    pass


class LibraryStats(BaseModel):
    total_files: int
    ok_files: int
    error_files: int
    missing_files: int
    total_chunks: int
    total_duration_s: float
    total_duration_hours: float
    total_size_bytes: int
    embedding_model: str | None
    embedding_dim: int | None
    roots: list[str]
    formats: dict[str, int]
    favorites_count: int


class AvailableFilters(BaseModel):
    formats: list[str]
    roots: list[str]
    sample_rates: list[int]
    channels: list[int]
    min_duration_s: float
    max_duration_s: float
    min_lufs: float
    max_lufs: float
    user_tags: list[str]


class StatsResult(BaseModel):
    database_path: str
    stats: LibraryStats
    available_filters: AvailableFilters = Field(description="Values the filters can take.")


@command("stats", StatsParams, StatsResult, server=True)
def stats(ctx: CommandContext, p: StatsParams) -> StatsResult:
    """Library counts, total duration, the embedding model and the values filters can take."""
    return StatsResult(
        database_path=str(ctx.config.db_dir),
        stats=LibraryStats.model_validate(ctx.store.get_library_stats()),
        available_filters=AvailableFilters.model_validate(ctx.store.get_available_filters()),
    )


# --- index --------------------------------------------------------------------------------------


class IndexParams(BaseModel):
    roots: list[str] | None = Field(
        None, description="Library folders to scan. Default: the configured roots."
    )
    limit: int | None = Field(None, ge=1, description="Scan at most this many files.")
    reindex: bool = Field(
        False, description="Re-index every file, and rebuild the index if the model changed."
    )
    model: str | None = Field(None, description="Embedding model ID; overrides the config.")
    precision: Literal["fp16", "fp32"] | None = Field(None, description="GPU precision.")


class IndexResult(BaseModel):
    scanned: int
    unchanged: int
    indexed_ok: int
    errors: int
    marked_missing: int
    chunks: int
    audio_seconds: float
    elapsed_seconds: float
    files_per_min: float
    audio_hours_per_hour: float
    gpu_memory_mb: float
    offline_roots: list[str] = Field(
        description="Roots that could not be read; their files were not marked missing."
    )


@command("index", IndexParams, IndexResult, writes=True)
def index(ctx: CommandContext, p: IndexParams) -> IndexResult:
    """Scan library folders and index new or changed sounds."""
    from .indexer import IndexStats, run_indexer

    cfg = ctx.config.model_copy(deep=True)
    if p.model is not None:
        cfg.embedding.model_id = p.model
    if p.precision is not None:
        cfg.embedding.precision = p.precision
    roots = list(p.roots) if p.roots else list(cfg.library.roots)
    if not roots:
        raise CommandError(
            "invalid_argument", "No library roots: pass folders or set [library] roots in config."
        )
    store = ctx.store

    stored_model, _ = store.get_stored_model_info()
    model_changed = bool(stored_model and stored_model != cfg.embedding.model_id)
    if model_changed and not p.reindex:
        raise CommandError(
            "model_mismatch",
            f"The index uses '{stored_model}' but '{cfg.embedding.model_id}' was requested. "
            "Refusing to mix models in one index: pass reindex to rebuild it, or use another "
            "data_dir.",
        )

    embedder = ctx.embedder
    if embedder is None:
        from .embed import ClapEmbedder

        ctx.log(f"Loading embedder {cfg.embedding.model_id} ({cfg.embedding.precision})...")
        # Loaded before the old tables are dropped, so a bad model ID can't destroy an index.
        embedder = ClapEmbedder(
            model_id=cfg.embedding.model_id,
            precision=cfg.embedding.precision,
            window_s=cfg.embedding.window_s,
            hop_s=cfg.embedding.hop_s,
            max_chunks_per_file=cfg.embedding.max_chunks_per_file,
            batch_size=cfg.embedding.batch_size,
        )

    if model_changed and p.reindex:
        store.db.drop_table("files")
        if "chunks" in store.table_names():
            store.db.drop_table("chunks")

    last_reported = 0

    def on_progress(s: IndexStats) -> None:
        nonlocal last_reported
        done = s.indexed_ok + s.indexed_errors
        if done == 0 or (done - last_reported < 10 and done < s.to_index_count):
            return
        last_reported = done
        remaining = max(0, s.to_index_count - done)
        eta_s = remaining / (s.files_per_min / 60.0) if s.files_per_min > 0 else 0.0
        ctx.log(
            f"[{done}/{s.to_index_count}] {s.files_per_min:.1f} files/min | "
            f"{s.audio_hours_per_hour:.1f}x realtime | errors: {s.indexed_errors} | "
            f"VRAM: {s.gpu_memory_mb:.0f} MB | ETA: {format_eta(eta_s)}"
        )

    s = run_indexer(
        config=cfg,
        store=store,
        embedder=embedder,
        roots=roots,
        limit=p.limit,
        reindex=p.reindex,
        progress_callback=on_progress,
    )
    return IndexResult(
        scanned=s.scanned_count,
        unchanged=s.skipped_unchanged,
        indexed_ok=s.indexed_ok,
        errors=s.indexed_errors,
        marked_missing=s.marked_missing,
        chunks=s.total_chunks,
        audio_seconds=round(s.total_audio_seconds, 2),
        elapsed_seconds=round(s.elapsed_seconds, 2),
        files_per_min=round(s.files_per_min, 2),
        audio_hours_per_hour=round(s.audio_hours_per_hour, 2),
        gpu_memory_mb=round(s.gpu_memory_mb, 1),
        offline_roots=list(s.offline_roots),
    )


# --- eval ---------------------------------------------------------------------------------------

BUILTIN_EVAL_VARIANTS: tuple[SearchMode, ...] = ("hybrid", "audio_only", "keyword_only")


class EvalParams(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    queries_file: str = Field(min_length=1, description="The YAML query set to evaluate.")
    variants: list[str] | None = Field(
        None,
        description=(
            "Search modes (hybrid, audio_only, keyword_only) or [variants] from the config to "
            "compare. Default: the three modes."
        ),
    )
    show_misses: bool = Field(False, description="Include top results of low-recall queries.")
    recall_threshold: float = Field(
        0.5, ge=0, le=1, description="Recall@10 below which a query counts as a miss."
    )
    output_dir: str = Field("eval/runs", description="Where the Markdown and JSON reports go.")


class EvalQueryResult(BaseModel):
    query_id: str
    query: str
    relevant_total_in_db: int
    recall_at_10: float
    recall_at_50: float
    mrr: float
    ndcg_at_20: float
    first_relevant_rank: int | None
    top_misses: list[dict[str, Any]]


class EvalVariant(BaseModel):
    variant_name: str
    mean_recall_at_10: float
    mean_recall_at_50: float
    mean_mrr: float
    mean_ndcg_at_20: float
    query_results: list[EvalQueryResult]


class EvalResult(BaseModel):
    variants: list[EvalVariant]
    report_markdown: str = Field(description="Path of the saved Markdown report.")
    report_json: str = Field(description="Path of the saved JSON report.")
    warnings: list[str] = Field(description="Problems with the query set, e.g. no relevant files.")


def eval_warnings(query_count: int, scored_count: int) -> list[str]:
    """Explain zero or partial metrics caused by queries whose relevant files aren't indexed."""
    if query_count == 0:
        return ["The query set is empty."]
    if scored_count == 0:
        return [
            f"None of the {query_count} queries has a relevant file in the index, so every "
            "metric is 0. Check the queries' relevant patterns against the indexed paths."
        ]
    if scored_count < query_count:
        return [
            f"{query_count - scored_count} of {query_count} queries have no relevant file in the "
            "index and are left out of the means."
        ]
    return []


@command("eval", EvalParams, EvalResult)
def run_eval(ctx: CommandContext, p: EvalParams) -> EvalResult:
    """Measure search quality on a YAML query set and save a report."""
    from .eval.harness import evaluate_queries, load_eval_queries, save_eval_run

    if not Path(p.queries_file).is_file():
        raise CommandError("not_found", f"Query file not found: {p.queries_file}")
    names = list(p.variants) if p.variants else list(BUILTIN_EVAL_VARIANTS)
    unknown = [n for n in names if n not in BUILTIN_EVAL_VARIANTS and n not in ctx.config.variants]
    if unknown:
        known = [*BUILTIN_EVAL_VARIANTS, *ctx.config.variants]
        raise CommandError(
            "invalid_argument",
            f"Unknown variant(s): {', '.join(unknown)}. Available: {', '.join(known)}",
        )
    try:
        queries = load_eval_queries(p.queries_file)
    except Exception as exc:  # noqa: BLE001 - YAML, schema and encoding errors alike
        raise CommandError("invalid_argument", f"Could not read {p.queries_file}: {exc}") from exc

    summaries = []
    # Borrowed on the first text query and held to the end, so keyword-only evals never load it.
    with ctx.engine.model.lazy(ctx.store) as model:
        for name in names:
            if name in BUILTIN_EVAL_VARIANTS:
                v_cfg, v_mode = ctx.config, name
            else:
                v_cfg = ctx.config.apply_variant(name)
                v_mode = ctx.config.variants[name].get("mode", "hybrid")
            summaries.append(
                evaluate_queries(
                    config=v_cfg,
                    store=ctx.store,
                    queries=queries,
                    embedder=model,
                    variant_name=name,
                    default_mode=v_mode,
                    recall_miss_threshold=p.recall_threshold,
                )
            )

    md_path, json_path = save_eval_run(
        summaries, output_dir=p.output_dir, show_misses=p.show_misses
    )
    scored = sum(1 for r in summaries[0].query_results if r.relevant_total_in_db > 0)
    return EvalResult(
        variants=[EvalVariant.model_validate(asdict(s)) for s in summaries],
        report_markdown=str(md_path),
        report_json=str(json_path),
        warnings=eval_warnings(len(queries), scored),
    )


# --- Library (CLI3) -----------------------------------------------------------------------------
#
# Writes go through one writer per library (see `Command.writes`): the commands below that change
# the library are marked `writes=True`, and the CLI sends them to the server serving the library
# when there is one. The store's write lock then orders them with the server's own writers (the
# background indexer, the web UI's saves).

#: How many sounds one command takes at most.
MAX_SOUNDS = 1000
MAX_TAG_CHARS = 100
MAX_NOTE_CHARS = 10_000


class SoundsParams(BaseModel):
    sounds: list[str] = Field(
        min_length=1,
        max_length=MAX_SOUNDS,
        description=f"Sounds by file_id or indexed file path, 1 to {MAX_SOUNDS}.",
    )

    @field_validator("sounds")
    @classmethod
    def _no_blank_sounds(cls, v: list[str]) -> list[str]:
        if any(not s.strip() for s in v):
            raise ValueError("sounds must not be empty")
        return [s.strip() for s in v]


def _resolve_sounds(ctx: CommandContext, refs: list[str]) -> list[dict[str, Any]]:
    """The indexed rows for `refs` (file_ids or paths), once each, in the order given. Any
    unknown reference fails the whole command before anything is changed."""
    st = ctx.store
    by_id = st.get_files_by_ids(refs)
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    missing: list[str] = []
    for ref in refs:
        row = by_id.get(ref) or st.get_file_by_id_or_path(ref)
        if row is None:
            missing.append(ref)
            continue
        fid = str(row["file_id"])
        if fid not in seen:
            seen.add(fid)
            rows.append(row)
    if missing:
        shown = ", ".join(missing[:10])
        more = f" and {len(missing) - 10} more" if len(missing) > 10 else ""
        raise CommandError("not_found", f"Not in the library: {shown}{more}")
    return rows


# --- selections: a search or filters in place of a list of sounds -------------------------------


class Selection(FilterParams):
    """Sounds picked by a search or by filters, for a command that takes many sounds, so a
    caller need not list every id. Run the `select` command with the same selection first to
    see what it picks."""

    query: str | None = Field(
        None,
        description="A search: its top results, up to limit. Leave out to take every sound the "
        "filters match (at least one filter then).",
    )
    limit: int = Field(
        100,
        ge=1,
        le=MAX_SOUNDS,
        description=f"At most this many sounds, 1 to {MAX_SOUNDS} ({MAX_K} with a query). A search "
        "takes its top ones; "
        "filters alone that match more fail instead, so nothing is cut at random.",
    )

    @field_validator("query")
    @classmethod
    def _query_not_blank(cls, v: str | None) -> str | None:
        return v.strip() or None if v is not None else None

    @model_validator(mode="after")
    def _picks_something(self) -> Selection:
        filters = self.model_dump(exclude={"query", "limit"}, exclude_defaults=True)
        if self.query is None and not filters:
            raise ValueError("give a query or at least one filter")
        if self.query is not None and self.limit > MAX_K:
            raise ValueError(f"a search picks at most {MAX_K} sounds (limit)")
        return self


def select_sounds(ctx: CommandContext, sel: Selection) -> tuple[list[str], int]:
    """The file_ids a selection picks, in order, and how many matched before the limit."""
    if sel.query is not None:
        page = SearchPageParams.model_validate(
            {**sel.model_dump(exclude={"query", "limit"}), "k": sel.limit}
        )
        hits, total = search_page(ctx, sel.query, page)
        ids = [h.file_id for h in hits]
    else:
        ids, total = ctx.store.browse_file_ids(
            filters=sel.to_filters(), sort="name_asc", offset=0, limit=sel.limit
        )
        if total > sel.limit:
            raise CommandError(
                "invalid_argument",
                f"The filters match {total} sounds, more than the limit of {sel.limit}: narrow "
                "them, or raise limit.",
            )
    if not ids:
        raise CommandError("not_found", "The selection picks no sounds.")
    return ids, total


class SelectableSoundsParams(SoundsParams):
    sounds: list[str] = Field(  # type: ignore[assignment]
        default_factory=list,
        max_length=MAX_SOUNDS,
        description=f"Sounds by file_id or indexed file path, up to {MAX_SOUNDS}; or leave out "
        "and give select.",
    )
    select: Selection | None = Field(
        None, description="Instead of sounds: a search or filters that pick them."
    )

    @model_validator(mode="after")
    def _sounds_or_select(self) -> SelectableSoundsParams:
        if bool(self.sounds) == (self.select is not None):
            raise ValueError("give sounds or select, not both")
        return self

    def refs(self, ctx: CommandContext) -> list[str]:
        """The sounds given, or those the selection picks."""
        return self.sounds if self.select is None else select_sounds(ctx, self.select)[0]


class SelectedSound(BaseModel):
    file_id: str
    path: str
    filename: str
    duration_s: float


class SelectResult(BaseModel):
    total: int = Field(description="Sounds that match before the limit (a search: all hits).")
    count: int = Field(description="Sounds the selection picks.")
    sounds: list[SelectedSound]


@command("select", Selection, SelectResult, server=True, uses_model=True)
def select(ctx: CommandContext, p: Selection) -> SelectResult:
    """See which sounds a selection (a search or filters) picks, without doing anything with
    them: the dry run before passing the same selection to tag, export or fx_apply."""
    ids, total = select_sounds(ctx, p)
    rows = ctx.store.get_files_by_ids(ids)
    sounds = [
        SelectedSound(
            file_id=fid,
            path=str(rows[fid]["path"]),
            filename=Path(str(rows[fid]["path"])).name,
            duration_s=round(float(rows[fid].get("duration_s") or 0.0), 3),
        )
        for fid in ids
        if fid in rows
    ]
    return SelectResult(total=total, count=len(sounds), sounds=sounds)


class UserDataEntry(BaseModel):
    file_id: str
    path: str
    favorite: bool
    user_tags: list[str]
    note: str


class UserDataResult(BaseModel):
    count: int
    sounds: list[UserDataEntry] = Field(description="The sounds' user data after the change.")


def _update_user_data(
    ctx: CommandContext, refs: list[str], change: Callable[[UserDataRecord], UserDataRecord]
) -> UserDataResult:
    rows = _resolve_sounds(ctx, refs)
    paths = {str(r["file_id"]): str(r["path"]) for r in rows}
    updated = ctx.store.update_user_data(list(paths), change)
    return UserDataResult(
        count=len(updated),
        sounds=[
            UserDataEntry(
                file_id=u.file_id,
                path=paths[u.file_id],
                favorite=u.favorite,
                user_tags=list(u.user_tags),
                note=u.note,
            )
            for u in updated
        ],
    )


# --- favorite -----------------------------------------------------------------------------------


class FavoriteParams(SoundsParams):
    favorite: bool = Field(True, description="True marks the sounds as favorites; false unmarks.")


@command("favorite", FavoriteParams, UserDataResult, server=True, writes=True)
def favorite(ctx: CommandContext, p: FavoriteParams) -> UserDataResult:
    """Mark sounds as favorites, or unmark them."""
    return _update_user_data(ctx, p.sounds, lambda u: replace(u, favorite=p.favorite))


# --- tag ----------------------------------------------------------------------------------------


def _clean_tags(tags: list[str]) -> list[str]:
    out: list[str] = []
    for t in tags:
        clean = t.strip()
        if not clean:
            raise ValueError("tags must not be empty")
        if len(clean) > MAX_TAG_CHARS:
            raise ValueError(f"tags are at most {MAX_TAG_CHARS} characters")
        out.append(clean)
    return out


class TagParams(SelectableSoundsParams):
    add: list[str] = Field(
        default_factory=list,
        description="User tags to add. A tag the sound has in any letter case is not added twice.",
    )
    remove: list[str] = Field(
        default_factory=list, description="User tags to remove, matched in any letter case."
    )

    @field_validator("add", "remove")
    @classmethod
    def _tags_clean(cls, v: list[str]) -> list[str]:
        return _clean_tags(v)

    @model_validator(mode="after")
    def _something_to_do(self) -> TagParams:
        if not self.add and not self.remove:
            raise ValueError("give tags to add or to remove")
        both = {t.lower() for t in self.add} & {t.lower() for t in self.remove}
        if both:
            raise ValueError(
                f"a tag cannot be added and removed at once: {', '.join(sorted(both))}"
            )
        return self


@command("tag", TagParams, UserDataResult, server=True, writes=True)
def tag(ctx: CommandContext, p: TagParams) -> UserDataResult:
    """Add or remove user tags on sounds."""
    drop = {t.lower() for t in p.remove}

    def change(u: UserDataRecord) -> UserDataRecord:
        tags = [t for t in u.user_tags if t.lower() not in drop]
        have = {t.lower() for t in tags}
        for t in p.add:
            if t.lower() not in have:
                tags.append(t)
                have.add(t.lower())
        return replace(u, user_tags=tags)

    return _update_user_data(ctx, p.refs(ctx), change)


# --- note ---------------------------------------------------------------------------------------


class NoteParams(BaseModel):
    sound: SoundRef = Field(min_length=1, description="A file_id or an indexed file path.")
    note: str = Field(max_length=MAX_NOTE_CHARS, description="The note; empty clears it.")


@command("note", NoteParams, UserDataResult, server=True, writes=True)
def note(ctx: CommandContext, p: NoteParams) -> UserDataResult:
    """Set or clear the note on a sound."""
    text = p.note.strip()
    return _update_user_data(ctx, [p.sound], lambda u: replace(u, note=text))


# --- browse -------------------------------------------------------------------------------------

BrowseSort = Literal[
    "name_asc", "name_desc", "duration_asc", "duration_desc", "lufs_asc", "lufs_desc"
]
MAX_BROWSE = 1000


class BrowseParams(FilterParams):
    sort: BrowseSort = Field("name_asc", description="Order of the list.")
    offset: int = Field(0, ge=0, description="Skip this many sounds (paging).")
    limit: int = Field(
        50, ge=1, le=MAX_BROWSE, description=f"At most this many, 1 to {MAX_BROWSE}."
    )


class BrowseItem(BaseModel):
    file_id: str
    path: str
    filename: str
    duration_s: float
    format: str
    sample_rate: int
    channels: int
    lufs_integrated: float | None
    loop_score: float | None
    tags_summary: str = Field(description="The most descriptive embedded tags on one line.")
    favorite: bool
    user_tags: list[str]
    note: str


class BrowseResult(BaseModel):
    total: int = Field(description="How many sounds match the filters, before paging.")
    offset: int
    count: int
    sounds: list[BrowseItem]


@command("browse", BrowseParams, BrowseResult, server=True)
def browse(ctx: CommandContext, p: BrowseParams) -> BrowseResult:
    """List sounds by filters alone, without a query: favorites, a user tag, a root, a format."""
    from .store import UserDataRecord

    st = ctx.store
    ids, total = st.browse_file_ids(
        filters=p.to_filters(), sort=p.sort, offset=p.offset, limit=p.limit
    )
    rows = st.get_files_by_ids(ids)
    users = st.get_user_data_map(ids)
    items: list[BrowseItem] = []
    for fid in ids:
        row = rows.get(fid)
        if row is None:
            continue
        user = users.get(fid, UserDataRecord(file_id=fid))
        filename = Path(str(row["path"])).name
        try:
            tags = json.loads(str(row.get("tags_json") or "{}"))
        except ValueError:
            tags = {}
        items.append(
            BrowseItem(
                file_id=fid,
                path=str(row["path"]),
                filename=filename,
                duration_s=round(float(row.get("duration_s") or 0.0), 3),
                format=str(row.get("format") or ""),
                sample_rate=int(row.get("sample_rate") or 0),
                channels=int(row.get("channels") or 0),
                lufs_integrated=_opt_round(row.get("lufs_integrated"), 2),
                loop_score=_opt_round(row.get("loop_score"), 3),
                tags_summary=summarize_tags(tags, filename),
                favorite=user.favorite,
                user_tags=list(user.user_tags),
                note=user.note,
            )
        )
    return BrowseResult(total=total, offset=p.offset, count=len(items), sounds=items)


# --- paths --------------------------------------------------------------------------------------


class PathEntry(BaseModel):
    file_id: str
    path: str = Field(description="The path as indexed (forward slashes).")
    native_path: str = Field(description="The same path in this system's form, for a shell.")
    exists: bool = Field(description="Whether the file is on disk now.")


class PathsResult(BaseModel):
    count: int
    paths: list[PathEntry]


@command("paths", SoundsParams, PathsResult, server=True)
def paths(ctx: CommandContext, p: SoundsParams) -> PathsResult:
    """The files on disk behind sounds: native paths and whether each still exists."""
    import os

    from .scan import to_os_path

    out: list[PathEntry] = []
    for row in _resolve_sounds(ctx, p.sounds):
        raw = str(row["path"])
        native = os.path.normpath(raw)
        out.append(
            PathEntry(
                file_id=str(row["file_id"]),
                path=raw,
                native_path=native,
                exists=os.path.isfile(to_os_path(native)),
            )
        )
    return PathsResult(count=len(out), paths=out)


# --- status, roots and background indexing ------------------------------------------------------


class RootEntry(BaseModel):
    path: str
    available: bool = Field(description="Whether the folder can be read now (a drive may be off).")


class IndexStatus(BaseModel):
    state: Literal["idle", "running", "error", "no_server"] = Field(
        description=(
            "The server's background indexer. no_server: no `featherfoley serve` runs for this "
            "library, so nothing indexes in the background (an index run started from another "
            "shell does not show here)."
        )
    )
    error: str | None = Field(default=None, description="Why the last background run failed.")
    scanned: int = 0
    unchanged: int = 0
    to_index: int = 0
    indexed_ok: int = 0
    errors: int = 0
    marked_missing: int = 0
    chunks: int = 0
    elapsed_seconds: float = 0.0
    files_per_min: float = 0.0
    eta_seconds: float = 0.0


class LibraryCounts(BaseModel):
    total_files: int
    ok_files: int
    error_files: int
    missing_files: int


class StatusResult(BaseModel):
    roots: list[RootEntry]
    indexing: IndexStatus
    files: LibraryCounts


class StatusParams(BaseModel):
    pass


def library_roots(
    ctx: CommandContext, probe: RootProbe | None = None, timeout_s: float | None = None
) -> list[RootEntry]:
    """The library roots and whether each is reachable. A caller that cannot wait for a slow
    drive passes the process's `probe` and a timeout, and may get the last known answer."""
    from .scan import RootProbe, normalize_path

    roots = [normalize_path(r) for r in ctx.config.reload_library_roots() if str(r).strip()]
    reachable = (probe or RootProbe()).check(roots, timeout_s)
    return [RootEntry(path=r, available=reachable[r]) for r in roots]


def _index_status(ctx: CommandContext) -> IndexStatus:
    if ctx.indexer is None:
        return IndexStatus(state="no_server")
    s = ctx.indexer.get_status()
    return IndexStatus(
        state=s["state"],
        error=s.get("error"),
        scanned=s["scanned_count"],
        unchanged=s["skipped_unchanged"],
        to_index=s["to_index_count"],
        indexed_ok=s["indexed_ok"],
        errors=s["indexed_errors"],
        marked_missing=s["marked_missing"],
        chunks=s["total_chunks"],
        elapsed_seconds=round(float(s["elapsed_seconds"]), 2),
        files_per_min=round(float(s["files_per_min"]), 2),
        eta_seconds=float(s["eta_seconds"]),
    )


def _status(ctx: CommandContext) -> StatusResult:
    stats = ctx.store.get_library_stats()
    return StatusResult(
        roots=library_roots(ctx),
        indexing=_index_status(ctx),
        files=LibraryCounts.model_validate(stats),
    )


@command("status", StatusParams, StatusResult, server=True)
def status(ctx: CommandContext, p: StatusParams) -> StatusResult:
    """Library roots, whether each is reachable, the background indexer's progress, file counts."""
    return _status(ctx)


class RootsResult(BaseModel):
    roots: list[RootEntry] = Field(description="The library roots after the change.")
    changed: bool = Field(description="False when the root was already there (add).")
    removed_files: int = Field(
        default=0, description="Indexed sounds dropped with the root (remove)."
    )
    indexing: IndexStatus
    warnings: list[str] = Field(default_factory=list)


class RootAddParams(BaseModel):
    path: NonBlank = Field(min_length=1, description="An absolute folder path.")
    index: bool = Field(
        True,
        description="Index it right away on the running server. Without a server nothing "
        "indexes in the background: run `featherfoley index` afterwards.",
    )


def _same_root(a: str, b: str) -> bool:
    from .scan import normalize_path

    return normalize_path(a).lower().rstrip("/") == normalize_path(b).lower().rstrip("/")


@command("roots_add", RootAddParams, RootsResult, server=True, writes=True)
def roots_add(ctx: CommandContext, p: RootAddParams) -> RootsResult:
    """Add a folder to the library roots and start indexing it."""
    import os

    from .scan import normalize_path, to_os_path

    norm = normalize_path(p.path)
    if not os.path.isdir(to_os_path(norm)):
        raise CommandError("not_found", f"Folder not found: {norm}")
    added = False

    def _add(current: list[str]) -> list[str]:
        nonlocal added
        added = not any(_same_root(r, norm) for r in current)
        return [*current, norm] if added else current

    ctx.config.update_library_roots(_add)
    changed = added
    warnings: list[str] = []
    if p.index and ctx.indexer is not None:
        ctx.indexer.trigger_scan(reindex=False)
    elif p.index:
        warnings.append(
            "Not indexed yet: no server runs for this library. Run `featherfoley index`."
        )
    return RootsResult(
        roots=library_roots(ctx), changed=changed, indexing=_index_status(ctx), warnings=warnings
    )


class RootRemoveParams(BaseModel):
    path: NonBlank = Field(min_length=1, description="A configured library root.")
    keep_files: bool = Field(
        False, description="Keep its sounds in the index; by default they are dropped."
    )


@command("roots_remove", RootRemoveParams, RootsResult, server=True, writes=True)
def roots_remove(ctx: CommandContext, p: RootRemoveParams) -> RootsResult:
    """Remove a folder from the library roots and drop its sounds from the index."""
    keep: list[str] = []

    def _remove(current: list[str]) -> list[str]:
        keep[:] = [r for r in current if not _same_root(r, p.path)]
        if len(keep) == len(current):
            raise CommandError("not_found", f"Not a library root: {p.path}")
        return list(keep)

    ctx.config.update_library_roots(_remove)
    removed = 0
    if not p.keep_files:
        removed = ctx.store.remove_root_files(p.path, keep_roots=keep)
    return RootsResult(
        roots=library_roots(ctx), changed=True, removed_files=removed, indexing=_index_status(ctx)
    )


class RescanParams(BaseModel):
    reindex: bool = Field(False, description="Re-index every file, not only new and changed ones.")


@command("rescan", RescanParams, StatusResult, server=True, writes=True)
def rescan(ctx: CommandContext, p: RescanParams) -> StatusResult:
    """Start a background index run of every root on the running server."""
    if ctx.indexer is None:
        raise CommandError(
            "backend_unavailable",
            "Background indexing runs in `featherfoley serve`, and none runs for this library; "
            "run `featherfoley index` instead.",
        )
    if not library_roots(ctx):
        raise CommandError("invalid_argument", "No library roots: add one first.")
    ctx.indexer.trigger_scan(reindex=p.reindex)
    return _status(ctx)


# --- export -------------------------------------------------------------------------------------


class ExportParams(SelectableSoundsParams):
    destination: str = Field(
        min_length=1,
        description="A folder to copy the files into (created if needed), or with zip, the "
        ".zip file to write (must not exist).",
    )
    zip: bool = Field(False, description="Write one .zip (stored, no compression) instead.")
    prefix: str = Field(
        default="",
        max_length=64,
        description='Put in front of each file\'s name ("ui_" makes "click.wav" "ui_click.wav").',
    )

    @field_validator("prefix")
    @classmethod
    def _plain_prefix(cls, v: str) -> str:
        from .filenames import usable_in_name

        if not usable_in_name(v):
            raise ValueError("prefix must be usable in a file name")
        return v


class ExportedFile(BaseModel):
    file_id: str
    source: str = Field(description="The original file.")
    target: str = Field(description="The copy: a file path, or the name inside the zip.")


class ExportResult(BaseModel):
    destination: str
    zip: bool
    count: int
    total_bytes: int
    files: list[ExportedFile]


def _unique_name(name: str, taken: set[str]) -> str:
    stem, ext = Path(name).stem, Path(name).suffix
    candidate, n = name, 2
    while candidate.lower() in taken:
        candidate = f"{stem} ({n}){ext}"
        n += 1
    taken.add(candidate.lower())
    return candidate


@command("export", ExportParams, ExportResult)
def export(ctx: CommandContext, p: ExportParams) -> ExportResult:
    """Copy the original files of sounds into a folder or one zip, never overwriting a file."""
    import os
    import shutil
    import zipfile

    from .scan import indexed_os_path, to_os_path

    rows = _resolve_sounds(ctx, p.refs(ctx))
    sources = [(str(r["file_id"]), os.path.normpath(str(r["path"]))) for r in rows]
    # Only the file that was indexed: never a link swapped in after the scan.
    gone = [os.path.normpath(str(r["path"])) for r in rows if indexed_os_path(r) is None]
    if gone:
        more = f" and {len(gone) - 5} more" if len(gone) > 5 else ""
        raise CommandError("not_found", f"Not on disk: {', '.join(gone[:5])}{more}")

    from .filenames import MAX_NAME

    too_long = [src for _, src in sources if len(p.prefix + Path(src).name) > MAX_NAME]
    if too_long:
        raise CommandError(
            "invalid_argument",
            f"With the prefix, the name is longer than {MAX_NAME} characters: {too_long[0]}",
        )
    dest = os.path.abspath(p.destination)
    files: list[ExportedFile] = []
    total = 0
    if p.zip:
        if Path(dest).suffix.lower() != ".zip":
            raise CommandError("invalid_argument", f"A zip destination ends in .zip: {dest}")
        if os.path.exists(to_os_path(dest)):
            raise CommandError("invalid_argument", f"Already exists, not overwritten: {dest}")
        os.makedirs(to_os_path(os.path.dirname(dest)), exist_ok=True)
        partial = dest + ".partial"
        taken: set[str] = set()
        try:
            with zipfile.ZipFile(to_os_path(partial), "w", zipfile.ZIP_STORED) as zf:
                for fid, src in sources:
                    arc = _unique_name(p.prefix + Path(src).name, taken)
                    zf.write(to_os_path(src), arcname=arc)
                    total += os.path.getsize(to_os_path(src))
                    files.append(ExportedFile(file_id=fid, source=src, target=arc))
            os.replace(to_os_path(partial), to_os_path(dest))
        except BaseException as exc:
            with suppress(OSError):
                os.remove(to_os_path(partial))
            if isinstance(exc, OSError):
                raise CommandError("failed", f"Export stopped, nothing was kept: {exc}") from exc
            raise
    else:
        if os.path.exists(to_os_path(dest)) and not os.path.isdir(to_os_path(dest)):
            raise CommandError("invalid_argument", f"Not a folder: {dest}")
        os.makedirs(to_os_path(dest), exist_ok=True)
        taken = {n.lower() for n in os.listdir(to_os_path(dest))}
        try:
            for fid, src in sources:
                target = os.path.join(dest, _unique_name(p.prefix + Path(src).name, taken))
                files.append(ExportedFile(file_id=fid, source=src, target=target))
                shutil.copy2(to_os_path(src), to_os_path(target))
                total += os.path.getsize(to_os_path(target))
        except BaseException as exc:
            # All or nothing, also on Ctrl+C: take back the copies this run made (a file that
            # was there before is never a target, so nothing else is removed).
            for f in files:
                with suppress(OSError):
                    os.remove(to_os_path(f.target))
            if isinstance(exc, OSError):
                raise CommandError("failed", f"Export stopped, nothing was kept: {exc}") from exc
            raise
    return ExportResult(
        destination=dest, zip=p.zip, count=len(files), total_bytes=total, files=files
    )


# The audio commands register themselves on import (kept apart: this module is long enough).
# Imported as a module, not by name, so importing `commands_fx` first works too.
importlib.import_module(f"{__package__}.commands_fx")
importlib.import_module(f"{__package__}.commands_analysis")
importlib.import_module(f"{__package__}.commands_library")
importlib.import_module(f"{__package__}.commands_chains")
