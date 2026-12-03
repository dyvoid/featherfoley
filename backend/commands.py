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

import json
from collections.abc import Callable
from dataclasses import asdict, dataclass
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING, Any, Generic, Literal, TypeVar

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

from .config import Config
from .search_types import MAX_K, SearchMode

# The engine, the store and the model are imported where a command runs, not here: a CLI call
# that a running server answers must not pay for loading torch and LanceDB.
if TYPE_CHECKING:
    from .embed import EmbedderProtocol
    from .search import SearchEngine, SearchHit
    from .store import SearchFilters, SfxStore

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
    ) -> None:
        self.config = config
        self._store = store
        self.embedder = embedder
        self._log = log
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
    #: Read-only and quick: a running server may answer it (CLI2). Long or file-writing commands
    #: (index, eval) always run in the calling process.
    server: bool = False


COMMANDS: dict[str, Command[Any, Any]] = {}


def command(
    name: str, params: type[P], result: type[R], *, server: bool = False
) -> Callable[[Callable[[CommandContext, P], R]], Callable[[CommandContext, P], R]]:
    def register(fn: Callable[[CommandContext, P], R]) -> Callable[[CommandContext, P], R]:
        summary = (fn.__doc__ or "").strip().splitlines()[0] if fn.__doc__ else name
        COMMANDS[name] = Command(
            name=name, summary=summary, params=params, result=result, run=fn, server=server
        )
        return fn

    return register


def _validation_message(exc: ValidationError) -> str:
    parts: list[str] = []
    for err in exc.errors():
        loc = ".".join(str(p) for p in err.get("loc", ()) if p != "__root__")
        msg = str(err.get("msg", "invalid value"))
        msg = msg.removeprefix("Value error, ")
        parts.append(f"{loc}: {msg}" if loc else msg)
    return "; ".join(parts) or "invalid parameters"


def parse_params(name: str, params: BaseModel | dict[str, Any]) -> BaseModel:
    """Validate raw parameters for command `name`; a bad value is an `invalid_argument` error."""
    cmd = COMMANDS.get(name)
    if cmd is None:
        raise CommandError("usage", f"Unknown command: {name}")
    if isinstance(params, cmd.params):
        return params
    raw = params.model_dump() if isinstance(params, BaseModel) else params
    try:
        return cmd.params.model_validate(raw)
    except ValidationError as exc:
        raise CommandError("invalid_argument", _validation_message(exc)) from exc


def run_command(name: str, ctx: CommandContext, params: BaseModel | dict[str, Any]) -> BaseModel:
    """Run a registered command. Every failure leaves as a `CommandError`."""
    from .store import ModelMismatchError

    parsed = parse_params(name, params)
    try:
        return COMMANDS[name].run(ctx, parsed)
    except CommandError:
        raise
    except ModelMismatchError as exc:
        raise CommandError("model_mismatch", str(exc)) from exc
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


class SearchParams(FilterParams):
    queries: list[str] = Field(
        min_length=1,
        max_length=MAX_QUERIES,
        description=(
            "One or more queries, each run with the same filters. Natural language and keywords; "
            'inline filters work too (dur:<2, fmt:wav, loop:true, fav:true, tag:x, -exclude, "phrase").'
        ),
    )
    k: int | None = _k_field("Default: the configured default_k.")
    mode: SearchMode = Field("hybrid", description="hybrid, audio_only or keyword_only.")
    detail: bool = Field(False, description="Return every stored field and the full tag set.")

    @field_validator("queries")
    @classmethod
    def _no_blank_queries(cls, v: list[str]) -> list[str]:
        if any(not q.strip() for q in v):
            raise ValueError("queries must not be empty")
        return v


class QueryResults(BaseModel):
    query: str
    count: int
    results: list[FullHit | CompactHit] = Field(
        description="Compact hits, or full hits when detail is set."
    )


class SearchResult(BaseModel):
    mode: SearchMode
    searches: list[QueryResults] = Field(description="One entry per query, in the order given.")


@command("search", SearchParams, SearchResult, server=True)
def search(ctx: CommandContext, p: SearchParams) -> SearchResult:
    """Search the library by description, keywords and filters."""
    filters = p.to_filters()
    out: list[QueryResults] = []
    for q in p.queries:
        hits = ctx.engine.search(query=q, k=p.k, mode=p.mode, filters=filters)
        out.append(QueryResults(query=q, count=len(hits), results=_hits(hits, p.detail)))
    return SearchResult(mode=p.mode, searches=out)


# --- similar ------------------------------------------------------------------------------------


class SimilarParams(BaseModel):
    reference: str = Field(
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


@command("similar", SimilarParams, SimilarResult, server=True)
def similar(ctx: CommandContext, p: SimilarParams) -> SimilarResult:
    """Find sounds that sound like a reference file."""
    from .decode import DecodeError

    try:
        hits = ctx.engine.find_similar(file_id_or_path=p.reference, k=p.k)
    except FileNotFoundError as exc:
        raise CommandError("not_found", str(exc)) from exc
    except DecodeError as exc:
        raise CommandError("invalid_argument", f"Not a readable audio file: {p.reference}") from exc
    except ValueError as exc:
        raise CommandError("failed", str(exc)) from exc
    return SimilarResult(reference=p.reference, count=len(hits), results=_hits(hits, p.detail))


# --- detail -------------------------------------------------------------------------------------


class DetailParams(BaseModel):
    sound: str = Field(min_length=1, description="A file_id or an indexed file path.")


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


@command("index", IndexParams, IndexResult)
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
            f"VRAM: {s.gpu_memory_mb:.0f} MB | ETA: {eta_s:.0f}s"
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
                embedder=_LazyEmbedder(ctx),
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


class _LazyEmbedder:
    """Loads CLAP on first use through the context's engine, so keyword-only evals never do."""

    def __init__(self, ctx: CommandContext) -> None:
        self._ctx = ctx

    @property
    def model_id(self) -> str:
        if self._ctx.embedder is not None:
            return self._ctx.embedder.model_id
        return self._ctx.config.embedding.model_id

    def __getattr__(self, name: str) -> Any:
        return getattr(self._ctx.engine.embedder, name)
