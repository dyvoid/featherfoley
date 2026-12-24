"""Typer CLI for FeatherFoley: a thin front end over the shared command layer (`commands.py`).

Output contract (ADR 0013):
- results go to stdout, logs and progress to stderr;
- `--json` prints the command's result model as JSON; it is the default when stdout is not a
  terminal, and `--no-json` forces the human-readable view;
- failures exit with the code in `commands.EXIT_CODES`; under JSON the error is printed to
  stdout as `{"error": {"code", "message"}}`, so stdout always holds exactly one JSON document;
- stdout and stderr are always UTF-8, whatever the console code page.
"""

from __future__ import annotations

import io
import json
import logging
import os
import re
import socket
import sys
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any, Literal, TypeVar

import typer
from pydantic import BaseModel, Field
from pydantic.fields import FieldInfo
from rich.console import Console
from rich.markup import escape
from rich.table import Table

# Typer vendors Click and raises its own copies of Click's exceptions; catching the `click`
# package's classes would miss them.
from typer._click import exceptions as click_exc

from .chain_files import is_chain_path
from .commands import (
    COMMANDS,
    EXIT_CODES,
    BrowseResult,
    CommandContext,
    CommandError,
    CompactHit,
    EvalResult,
    ExportResult,
    IndexResult,
    IndexStatus,
    PathsResult,
    RootEntry,
    RootsResult,
    SearchResult,
    SelectResult,
    SimilarResult,
    SoundDetail,
    StatsResult,
    StatusResult,
    UserDataResult,
    format_eta,
)
from .commands_analysis import (
    ALL_FIELDS,
    HITS_MIN_GAP_S,
    AnalyzeResult,
    HitsResult,
    PictureInfo,
    PictureResult,
    SoundAnalysis,
    TextMatchResult,
)
from .commands_chains import ChainSaveResult, ChainsResult
from .commands_fx import (
    FxApplyResult,
    FxModulesResult,
    FxRenderResult,
    FxTraceResult,
    LoopFindResult,
    LoopWriteResult,
    OutputFormatsResult,
    SplitPlanResult,
    SplitWriteResult,
    VariationsParams,
    VariationsResult,
)
from .commands_library import (
    DUPLICATE_MAX_LENGTH_DIFF_S,
    DUPLICATE_THRESHOLD,
    DuplicatesResult,
    ProblemsResult,
)
from .config import Config, ConfigNotFoundError, load_config
from .dispatch import run as _run
from .dispatch import wait_for_index, with_indexed_outputs
from .fx.loop_spec import LoopSpec
from .fx.split_spec import SplitSpec
from .fx.variation_spec import VariationSpec
from .search_types import SearchMode, SortMode

app = typer.Typer(
    name="featherfoley",
    help=(
        "Local semantic and hybrid search engine for sound-effects libraries.\n\n"
        "Results go to stdout, logs to stderr. Output is JSON when stdout is not a terminal "
        "(or with --json). Exit codes: 0 ok, 1 failed, 2 usage or invalid argument, 3 not "
        "found, 4 model or index mismatch, 5 backend unavailable.\n\n"
        "AI agents: `featherfoley skill show` prints how to use this tool (task recipes); "
        "`featherfoley skill install <agent>` installs it as a skill."
    ),
    add_completion=False,
    pretty_exceptions_enable=False,
)
console = Console()
# soft_wrap: a redirected stderr would otherwise be hard-wrapped at 80 columns, mid-path.
err_console = Console(stderr=True, soft_wrap=True)

R = TypeVar("R", bound=BaseModel)

DEBUG_ENV = "FEATHERFOLEY_DEBUG"


# --- Output plumbing ----------------------------------------------------------------------------


def force_utf8_stdio() -> None:
    """Make stdout/stderr UTF-8. A Windows pipe defaults to the ANSI code page (cp1252), which
    can't encode most file names or tag text and crashes the write."""
    for stream in (sys.stdout, sys.stderr):
        enc = (getattr(stream, "encoding", None) or "").lower().replace("-", "").replace("_", "")
        if isinstance(stream, io.TextIOWrapper) and enc != "utf8":
            stream.reconfigure(encoding="utf-8", errors="replace")


def _stdout_is_terminal() -> bool:
    try:
        return sys.stdout.isatty()
    except (AttributeError, ValueError):
        return False


def _json_mode(flag: bool | None) -> bool:
    return flag if flag is not None else not _stdout_is_terminal()


def _write_json(payload: Any) -> None:
    indent = 2 if _stdout_is_terminal() else None
    sys.stdout.write(json.dumps(payload, indent=indent, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _emit_error(exc: CommandError, json_mode: bool) -> None:
    if json_mode:
        _write_json(exc.to_dict())
    err_console.print(f"[bold red]Error:[/bold red] {escape(exc.message)}")
    if os.environ.get(DEBUG_ENV) and exc.__cause__ is not None:
        traceback.print_exception(exc.__cause__, file=sys.stderr)


def _log(message: str) -> None:
    err_console.print(escape(message), highlight=False)


def _context(config_file: Path | None) -> CommandContext:
    # Never defaults: they would open an empty library in whatever folder this runs in.
    try:
        cfg: Config = load_config(config_file, required=True)
    except ConfigNotFoundError as exc:
        raise CommandError("not_found", str(exc)) from exc
    except Exception as exc:  # noqa: BLE001 - TOML and validation errors alike
        raise CommandError("invalid_argument", f"Could not load the config: {exc}") from exc
    return CommandContext(config=cfg, log=_log)


def _execute(
    name: str,
    params: dict[str, Any] | Callable[[], dict[str, Any]],
    json_flag: bool | None,
    config_file: Path | None,
    render: Callable[[Any], None],
    server: bool | None = False,
    then: Callable[[Any, str, CommandContext], tuple[Any, str]] | None = None,
) -> None:
    """Run command `name` and print its result, or its error with the contract's exit code.
    `params` may be a function, for input that can fail as a command error (stdin).
    `then` may follow up on the result (e.g. wait for a background run) and replace it."""
    json_mode = _json_mode(json_flag)
    try:
        ctx = _context(config_file)
        result, execution = _run(name, params() if callable(params) else params, ctx, server)
        if then is not None:
            result, execution = then(result, execution, ctx)
    except CommandError as exc:
        _emit_error(exc, json_mode)
        raise typer.Exit(code=exc.exit_code) from exc
    if json_mode:
        _write_json({"execution": execution, **result.model_dump(mode="json")})
    else:
        render(result)
    for warning in getattr(result, "warnings", []):
        err_console.print(f"[yellow]Warning:[/yellow] {escape(warning)}")


F = TypeVar("F", bound=Callable[..., Any])


def _runs(*names: str) -> Callable[[F], F]:
    """Names the command-layer commands a CLI command runs, for the generated reference
    (`skill.build_reference`): the CLI's words do not always match them."""
    unknown = [n for n in names if n not in COMMANDS]
    if unknown:
        raise ValueError(f"Unknown commands: {unknown}")

    def mark(fn: F) -> F:
        fn.__featherfoley_runs__ = names  # type: ignore[attr-defined]
        return fn

    return mark


JsonFlag = Annotated[
    bool | None,
    typer.Option(
        "--json/--no-json",
        help="JSON output. Default: JSON when stdout is not a terminal.",
        show_default=False,
    ),
]
ServerFlag = Annotated[
    bool | None,
    typer.Option(
        "--server/--in-process",
        help="Where to run. Default: a `featherfoley serve` running on this machine for the same "
        "library and model, on the config's [server] port, if there is one (fast, model already "
        "loaded); else in this process. --server requires it.",
        show_default=False,
    ),
]
ConfigFile = Annotated[
    Path | None,
    typer.Option("--config", "-c", help="Path to config.toml."),
]
TopK = Annotated[
    int | None,
    typer.Option("-k", "--top-k", help="Results per query (default: config default_k)."),
]
Detail = Annotated[
    bool,
    typer.Option("--detail", help="Every stored field and the full tag set per result."),
]
MinDur = Annotated[float | None, typer.Option("--min-dur", help="Minimum seconds.")]
MaxDur = Annotated[float | None, typer.Option("--max-dur", help="Maximum seconds.")]
FormatFilter = Annotated[
    str | None, typer.Option("--format", help="Only this format (wav, flac, ...).")
]
RootFilter = Annotated[
    str | None, typer.Option("--root", help="Only files under this library root.")
]
Favorites = Annotated[bool, typer.Option("--favorites", help="Only favorites.")]
UserTag = Annotated[str | None, typer.Option("--user-tag", help="Only sounds with this user tag.")]
MinLoop = Annotated[float | None, typer.Option("--min-loop", help="Minimum loop score (0 to 1).")]
FolderFilter = Annotated[
    list[str] | None,
    typer.Option(
        "--folder", help="Only files under this folder; given more than once, under any of them."
    ),
]
Offset = Annotated[int, typer.Option("--offset", help="Skip this many (paging).")]
Sounds = Annotated[
    list[str],
    typer.Argument(
        help="Sounds by file_id or indexed path; '-' reads them from stdin, one per line.",
        show_default=False,
    ),
]


# --- Commands -----------------------------------------------------------------------------------


@app.command("search")
@_runs("search")
def cmd_search(
    words: Annotated[
        list[str] | None,
        typer.Argument(
            help="The query; unquoted words form one query. Inline filters work too "
            '(dur:<2, fmt:wav, loop:true, fav:true, tag:x, -exclude, "phrase").',
            show_default=False,
        ),
    ] = None,
    more: Annotated[
        list[str] | None,
        typer.Option(
            "--query",
            "-q",
            help="Another query, run with the same filters (repeatable).",
        ),
    ] = None,
    k: TopK = None,
    mode: Annotated[
        SearchMode,
        typer.Option("--mode", "-m", help="hybrid, audio_only or keyword_only."),
    ] = "hybrid",
    min_dur: MinDur = None,
    max_dur: MaxDur = None,
    min_lufs: Annotated[float | None, typer.Option("--min-lufs", help="Minimum LUFS.")] = None,
    max_lufs: Annotated[float | None, typer.Option("--max-lufs", help="Maximum LUFS.")] = None,
    sample_rate: Annotated[
        int | None, typer.Option("--sample-rate", help="Only this sample rate (Hz).")
    ] = None,
    channels: Annotated[
        int | None, typer.Option("--channels", help="Only this channel count.")
    ] = None,
    format_filter: FormatFilter = None,
    root_filter: RootFilter = None,
    favorites: Favorites = False,
    user_tag: UserTag = None,
    min_loop: MinLoop = None,
    folder_filter: FolderFilter = None,
    sort: Annotated[
        SortMode,
        typer.Option(
            "--sort",
            help="Order of the results: relevance, or by name, duration or loudness.",
        ),
    ] = "relevance",
    offset: Offset = 0,
    detail: Detail = False,
    as_json: JsonFlag = None,
    server: ServerFlag = None,
    config_file: ConfigFile = None,
) -> None:
    """Search the library by description, keywords and filters."""

    def render(res: SearchResult) -> None:
        for s in res.searches:
            shown = f"{s.offset + 1}-{s.offset + s.count} of {s.total}" if s.count else ""
            _render_hits_table(
                s.results,
                title=f"Search: '{s.query}' ({res.mode}) {shown}".rstrip(),
                start=s.offset + 1,
            )

    _execute(
        "search",
        {
            "queries": ([" ".join(words)] if words else []) + list(more or []),
            "k": k,
            "mode": mode,
            "min_duration": min_dur,
            "max_duration": max_dur,
            "min_lufs": min_lufs,
            "max_lufs": max_lufs,
            "sample_rate": sample_rate,
            "channels": channels,
            "format": format_filter,
            "root": root_filter,
            "favorites_only": favorites,
            "user_tag": user_tag,
            "min_loop_score": min_loop,
            "folders": _absolute_folders(folder_filter),
            "sort": sort,
            "offset": offset,
            "detail": detail,
        },
        as_json,
        config_file,
        render,
        server=server,
    )


@app.command("similar")
@_runs("similar")
def cmd_similar(
    reference: Annotated[
        str,
        typer.Argument(help="A file_id, an indexed path, or any audio file.", show_default=False),
    ],
    k: TopK = None,
    detail: Detail = False,
    as_json: JsonFlag = None,
    server: ServerFlag = None,
    config_file: ConfigFile = None,
) -> None:
    """Find sounds that sound like a reference file."""

    def render(res: SimilarResult) -> None:
        _render_hits_table(res.results, title=f"Similar to: {res.reference}")

    _execute(
        "similar",
        {"reference": _absolute_reference(reference), "k": k, "detail": detail},
        as_json,
        config_file,
        render,
        server=server,
    )


@app.command("detail")
@_runs("detail")
def cmd_detail(
    sound: Annotated[
        str, typer.Argument(help="A file_id or an indexed file path.", show_default=False)
    ],
    as_json: JsonFlag = None,
    server: ServerFlag = None,
    config_file: ConfigFile = None,
) -> None:
    """Everything stored about one sound: metadata, tags, analysis windows, user data."""

    def render(d: SoundDetail) -> None:
        table = Table(title=escape(d.filename), show_header=False)
        table.add_column("Field", style="cyan")
        table.add_column("Value")
        rows: list[tuple[str, str]] = [
            ("file_id", d.file_id),
            ("Path", d.path),
            ("Status", d.status),
            ("Format", f"{d.format}, {d.sample_rate} Hz, {d.channels} ch"),
            ("Duration", f"{d.duration_s:.2f} s"),
            ("Loudness", _fmt(d.lufs_integrated, "{:.1f} LUFS")),
            ("Peak", f"{d.peak_dbfs:.1f} dBFS"),
            ("Loop score", _fmt(d.loop_score, "{:.2f}")),
            ("Favorite", "yes" if d.favorite else "no"),
            ("User tags", ", ".join(d.user_tags) or "-"),
            ("Note", d.note or "-"),
            ("Windows", str(len(d.chunks))),
        ]
        rows += [(f"tag: {k}", str(v)) for k, v in sorted(d.tags.items())]
        for name, value in rows:
            table.add_row(escape(name), escape(value))
        console.print(table)

    _execute(
        "detail", {"sound": _absolute_reference(sound)}, as_json, config_file, render, server=server
    )


@app.command("stats")
@_runs("stats")
def cmd_stats(
    as_json: JsonFlag = None, server: ServerFlag = None, config_file: ConfigFile = None
) -> None:
    """Library counts, total duration, the embedding model and the values filters can take."""

    def render(res: StatsResult) -> None:
        s = res.stats
        table = Table(title="FeatherFoley Library Statistics")
        table.add_column("Metric", style="cyan")
        table.add_column("Value", style="white")
        table.add_row("Database path", escape(res.database_path))
        table.add_row("Embedding model", escape(s.embedding_model or "-"))
        table.add_row("Embedding dimension", str(s.embedding_dim or "-"))
        table.add_row("Total files", str(s.total_files))
        table.add_row("OK files", str(s.ok_files))
        table.add_row("Error files", str(s.error_files))
        table.add_row("Missing files", str(s.missing_files))
        table.add_row("Total chunks", str(s.total_chunks))
        table.add_row(
            "Total audio duration",
            f"{s.total_duration_s:.1f} s ({s.total_duration_hours:.2f} hours)",
        )
        table.add_row("Total size", f"{s.total_size_bytes / (1024 * 1024):.2f} MB")
        table.add_row("Favorites", str(s.favorites_count))
        table.add_row("Roots", escape(", ".join(s.roots)) or "-")
        table.add_row(
            "Formats", ", ".join(f"{k}: {v}" for k, v in sorted(s.formats.items())) or "-"
        )
        console.print(table)

    _execute("stats", {}, as_json, config_file, render, server=server)


@app.command("index")
@_runs("index")
def cmd_index(
    roots: Annotated[
        list[str] | None,
        typer.Argument(help="Library folders to scan. Default: the configured roots."),
    ] = None,
    limit: Annotated[int | None, typer.Option("--limit", help="Scan at most N files.")] = None,
    reindex: Annotated[
        bool,
        typer.Option("--reindex", help="Re-index every file, and rebuild if the model changed."),
    ] = False,
    model: Annotated[
        str | None, typer.Option("--model", help="Embedding model ID (overrides config).")
    ] = None,
    fp16: Annotated[
        bool | None, typer.Option("--fp16/--fp32", help="GPU precision.", show_default=False)
    ] = None,
    as_json: JsonFlag = None,
    config_file: ConfigFile = None,
) -> None:
    """Scan library folders and index new or changed sounds."""

    def render(s: IndexResult) -> None:
        console.print(
            f"[bold green]Index run complete[/bold green] in {s.elapsed_seconds:.2f}s\n"
            f"  Scanned: {s.scanned} | Unchanged: {s.unchanged} | Indexed OK: {s.indexed_ok} | "
            f"Errors: {s.errors} | Missing: {s.marked_missing}\n"
            f"  Chunks: {s.chunks} | Audio: {s.audio_seconds / 60.0:.2f} min\n"
            f"  Throughput: {s.files_per_min:.1f} files/min "
            f"({s.audio_hours_per_hour:.1f}x realtime) | Peak GPU memory: {s.gpu_memory_mb:.0f} MB"
        )
        if s.offline_roots:
            err_console.print(
                "[yellow]Skipped offline or unreadable roots (their files were not marked "
                f"missing): {escape(', '.join(s.offline_roots))}[/yellow]"
            )

    precision: Literal["fp16", "fp32"] | None = None
    if fp16 is not None:
        precision = "fp16" if fp16 else "fp32"
    _execute(
        "index",
        {
            "roots": roots or None,
            "limit": limit,
            "reindex": reindex,
            "model": model,
            "precision": precision,
        },
        as_json,
        config_file,
        render,
    )


@app.command("eval")
@_runs("eval")
def cmd_eval(
    queries_file: Annotated[
        Path, typer.Argument(help="The YAML query set to evaluate.", show_default=False)
    ],
    config_variant: Annotated[
        list[str] | None,
        typer.Option(
            "--config-variant",
            "-v",
            help="Search modes or config [variants] to compare (default: all three modes).",
        ),
    ] = None,
    show_misses: Annotated[
        bool, typer.Option("--show-misses", help="List top results of low-recall queries.")
    ] = False,
    recall_threshold: Annotated[
        float, typer.Option("--recall-threshold", help="Recall@10 threshold for misses.")
    ] = 0.5,
    output_dir: Annotated[
        Path, typer.Option("--output-dir", help="Where the reports are saved.")
    ] = Path("eval/runs"),
    as_json: JsonFlag = None,
    config_file: ConfigFile = None,
) -> None:
    """Measure search quality on a YAML query set and save a report."""

    def render(res: EvalResult) -> None:
        console.print(Path(res.report_markdown).read_text(encoding="utf-8"), markup=False)
        console.print(
            f"\n[green]Saved the report to:[/green] {escape(res.report_markdown)} and "
            f"{escape(res.report_json)}"
        )

    _execute(
        "eval",
        {
            "queries_file": str(queries_file),
            "variants": config_variant or None,
            "show_misses": show_misses,
            "recall_threshold": recall_threshold,
            "output_dir": str(output_dir),
        },
        as_json,
        config_file,
        render,
    )


@app.command("serve")
def cmd_serve(
    host: Annotated[str | None, typer.Option("--host", help="Bind host.")] = None,
    port: Annotated[int | None, typer.Option("--port", help="Bind port.")] = None,
    config_file: ConfigFile = None,
    open_browser: Annotated[
        bool,
        typer.Option(
            "--open/--no-open",
            help="Open the web UI in the default browser once the server answers.",
        ),
    ] = False,
) -> None:
    """Start the web server and UI (`featherfoley mcp` is the MCP server)."""
    import uvicorn

    from .api import create_app

    try:
        cfg = _context(config_file).config
    except CommandError as exc:
        _emit_error(exc, json_mode=False)
        raise typer.Exit(code=exc.exit_code) from exc
    bind_host = host or cfg.server.host
    bind_port = port or cfg.server.port
    if bind_port != cfg.server.port:
        err_console.print(
            f"[yellow]Warning:[/yellow] the CLI looks for a server on the config's port "
            f"({cfg.server.port}) only; on {bind_port} it will not use this one, and library "
            "changes from the CLI will be written next to it instead of through it."
        )

    if open_browser:
        _open_browser_when_ready(bind_host, bind_port)

    fastapi_app = create_app(config=cfg)
    if cfg.model.start_warm:
        # Loads in the background while the server comes up (ADR 0024).
        fastapi_app.state.engine.model.start_warm()
    err_console.print(
        f"[bold green]Starting FeatherFoley server on http://{bind_host}:{bind_port}[/bold green]"
    )

    class _Server(uvicorn.Server):
        async def startup(self, sockets: list[socket.socket] | None = None) -> None:
            await super().startup(sockets)
            # Only once the port is ours: a second start next to a running app fails to bind, and
            # must not have begun writing to the library that app serves.
            fastapi_app.state.index_mgr.scan_on_start()

    server = _Server(uvicorn.Config(fastapi_app, host=bind_host, port=bind_port, log_level="info"))
    try:
        server.run()
    except KeyboardInterrupt:
        pass


@app.command("mcp")
def cmd_mcp(
    transport: Annotated[
        Literal["stdio", "streamable-http"],
        typer.Option(
            "--transport", "-t", help="stdio for a local client; streamable-http to serve."
        ),
    ] = "stdio",
    host: Annotated[
        str,
        typer.Option(
            "--host",
            help="HTTP bind host. Beyond this machine (e.g. 0.0.0.0) only tools that change "
            "nothing are served.",
        ),
    ] = "127.0.0.1",
    port: Annotated[int, typer.Option("--port", help="HTTP port.")] = 8766,
    config_file: ConfigFile = None,
) -> None:
    """Serve the commands as MCP tools, for agents that cannot run shell commands. Searches and
    library changes go through a running `featherfoley serve` when there is one."""
    from .mcp_server import run_mcp_server

    try:
        cfg = _context(config_file).config
    except CommandError as exc:
        _emit_error(exc, json_mode=False)
        raise typer.Exit(code=exc.exit_code) from exc
    run_mcp_server(transport=transport, host=host, port=port, config=cfg)


# --- Library commands (CLI3) --------------------------------------------------------------------


def _sound_refs(values: list[str]) -> list[str]:
    """The sounds as given, with '-' replaced by stdin's lines and relative paths made absolute."""
    refs: list[str] = []
    for v in values:
        if v == "-":
            refs += [line.strip() for line in _read_stdin().splitlines() if line.strip()]
        else:
            refs.append(v)
    return [_absolute_reference(r) for r in refs]


def _read_stdin() -> str:
    """stdin as UTF-8 whatever the console code page, without the BOM Windows PowerShell 5.1
    puts in front of what it pipes into a program."""
    buffer = getattr(sys.stdin, "buffer", None)
    if buffer is None:
        return sys.stdin.read().lstrip("\ufeffï»¿")
    try:
        return bytes(buffer.read()).decode("utf-8-sig").lstrip("\ufeff")
    except UnicodeDecodeError as exc:
        raise CommandError("invalid_argument", "stdin is not UTF-8 text.") from exc


def _render_user_data(res: UserDataResult) -> None:
    table = Table(title=f"Updated {res.count} sound(s)")
    table.add_column("File", style="bold white")
    table.add_column("Fav", justify="center")
    table.add_column("User tags")
    table.add_column("Note")
    for e in res.sounds:
        table.add_row(
            escape(Path(e.path).name),
            "*" if e.favorite else "",
            escape(", ".join(e.user_tags)),
            escape(e.note),
        )
    console.print(table)


@app.command("favorite")
@_runs("favorite")
def cmd_favorite(
    sounds: Sounds,
    off: Annotated[bool, typer.Option("--off", help="Unmark them instead.")] = False,
    as_json: JsonFlag = None,
    server: ServerFlag = None,
    config_file: ConfigFile = None,
) -> None:
    """Mark sounds as favorites (or unmark them with --off)."""
    _execute(
        "favorite",
        lambda: {"sounds": _sound_refs(sounds), "favorite": not off},
        as_json,
        config_file,
        _render_user_data,
        server=server,
    )


@app.command("tag")
@_runs("tag")
def cmd_tag(
    sounds: Sounds,
    add: Annotated[
        list[str] | None, typer.Option("--add", "-a", help="A user tag to add (repeatable).")
    ] = None,
    remove: Annotated[
        list[str] | None,
        typer.Option("--remove", "-r", help="A user tag to remove (repeatable)."),
    ] = None,
    as_json: JsonFlag = None,
    server: ServerFlag = None,
    config_file: ConfigFile = None,
) -> None:
    """Add or remove user tags on sounds."""
    _execute(
        "tag",
        lambda: {"sounds": _sound_refs(sounds), "add": add or [], "remove": remove or []},
        as_json,
        config_file,
        _render_user_data,
        server=server,
    )


@app.command("note")
@_runs("note")
def cmd_note(
    sound: Annotated[
        str, typer.Argument(help="A file_id or an indexed file path.", show_default=False)
    ],
    text: Annotated[
        str, typer.Argument(help="The note; an empty string clears it.", show_default=False)
    ],
    as_json: JsonFlag = None,
    server: ServerFlag = None,
    config_file: ConfigFile = None,
) -> None:
    """Set or clear the note on a sound."""
    _execute(
        "note",
        {"sound": _absolute_reference(sound), "note": text},
        as_json,
        config_file,
        _render_user_data,
        server=server,
    )


@app.command("browse")
@_runs("browse")
def cmd_browse(
    favorites: Favorites = False,
    user_tag: UserTag = None,
    root_filter: RootFilter = None,
    format_filter: FormatFilter = None,
    min_dur: MinDur = None,
    max_dur: MaxDur = None,
    min_loop: MinLoop = None,
    folder_filter: FolderFilter = None,
    sort: Annotated[
        str,
        typer.Option(
            "--sort",
            help="name_asc, name_desc, duration_asc, duration_desc, lufs_asc or lufs_desc.",
        ),
    ] = "name_asc",
    offset: Offset = 0,
    limit: Annotated[int, typer.Option("--limit", "-n", help="At most this many.")] = 50,
    as_json: JsonFlag = None,
    server: ServerFlag = None,
    config_file: ConfigFile = None,
) -> None:
    """List sounds by filters alone, without a query (favorites, a user tag, a root...)."""

    def render(res: BrowseResult) -> None:
        if not res.sounds:
            console.print("[yellow]No sounds[/yellow] match.")
            return
        table = Table(title=f"{res.offset + 1}-{res.offset + res.count} of {res.total}")
        table.add_column("File", style="bold white")
        table.add_column("Dur (s)", justify="right")
        table.add_column("LUFS", justify="right")
        table.add_column("User tags")
        table.add_column("Path", style="dim")
        for b in res.sounds:
            table.add_row(
                escape(("* " if b.favorite else "") + b.filename),
                f"{b.duration_s:.2f}",
                _fmt(b.lufs_integrated, "{:.1f}"),
                escape(", ".join(b.user_tags)),
                escape(b.path),
            )
        console.print(table)

    _execute(
        "browse",
        {
            "favorites_only": favorites,
            "user_tag": user_tag,
            "root": root_filter,
            "format": format_filter,
            "min_duration": min_dur,
            "max_duration": max_dur,
            "min_loop_score": min_loop,
            "folders": _absolute_folders(folder_filter),
            "sort": sort,
            "offset": offset,
            "limit": limit,
        },
        as_json,
        config_file,
        render,
        server=server,
    )


@app.command("duplicates")
@_runs("duplicates")
def cmd_duplicates(
    threshold: Annotated[
        float,
        typer.Option(
            "--threshold", help="Audio similarity from which sounds count as duplicates, 0.5 to 1."
        ),
    ] = DUPLICATE_THRESHOLD,
    max_length_diff: Annotated[
        float,
        typer.Option(
            "--max-length-diff",
            help="Most two duplicates may differ in length, in seconds (raise for trimmed copies).",
        ),
    ] = DUPLICATE_MAX_LENGTH_DIFF_S,
    favorites: Favorites = False,
    user_tag: UserTag = None,
    root_filter: RootFilter = None,
    format_filter: FormatFilter = None,
    min_dur: MinDur = None,
    max_dur: MaxDur = None,
    folder_filter: FolderFilter = None,
    offset: Offset = 0,
    limit: Annotated[int, typer.Option("--limit", "-n", help="At most this many groups.")] = 50,
    as_json: JsonFlag = None,
    server: ServerFlag = None,
    config_file: ConfigFile = None,
) -> None:
    """Find near-duplicate sounds: copies, conversions and re-exports that sound the same,
    grouped. Filters limit what is compared; nothing is changed."""

    def render(res: DuplicatesResult) -> None:
        if not res.groups:
            console.print(f"[green]No near-duplicates[/green] among {res.compared} sounds.")
            return
        console.print(
            f"[bold]{res.total_groups}[/bold] groups among {res.compared} sounds "
            f"(showing {res.offset + 1}-{res.offset + res.count}); first in each group: "
            "highest sample rate, largest file."
        )
        for n, group in enumerate(res.groups, start=res.offset + 1):
            table = Table(title=f"Group {n}: {group.count} sounds", title_justify="left")
            table.add_column("File", style="bold white")
            table.add_column("Dur (s)", justify="right")
            table.add_column("Format")
            table.add_column("Rate", justify="right")
            table.add_column("Ch", justify="right")
            table.add_column("Alike", justify="right")
            table.add_column("Path", style="dim")
            for d in group.sounds:
                table.add_row(
                    escape(d.filename),
                    f"{d.duration_s:.2f}",
                    escape(d.format),
                    str(d.sample_rate),
                    str(d.channels),
                    f"{d.similarity:.3f}",
                    escape(d.path),
                )
            console.print(table)

    _execute(
        "duplicates",
        {
            "threshold": threshold,
            "max_length_diff_s": max_length_diff,
            "favorites_only": favorites,
            "user_tag": user_tag,
            "root": root_filter,
            "format": format_filter,
            "min_duration": min_dur,
            "max_duration": max_dur,
            "folders": _absolute_folders(folder_filter),
            "offset": offset,
            "limit": limit,
        },
        as_json,
        config_file,
        render,
        server=server,
    )


@app.command("select")
@_runs("select")
def cmd_select(
    query: Annotated[
        str | None, typer.Option("--query", "-q", help="A search: take its top results.")
    ] = None,
    favorites: Favorites = False,
    user_tag: UserTag = None,
    root_filter: RootFilter = None,
    format_filter: FormatFilter = None,
    min_dur: MinDur = None,
    max_dur: MaxDur = None,
    min_loop: MinLoop = None,
    folder_filter: FolderFilter = None,
    limit: Annotated[
        int,
        typer.Option(
            "--limit",
            "-n",
            help="At most this many; filters alone that match more fail instead.",
        ),
    ] = 100,
    as_json: JsonFlag = None,
    server: ServerFlag = None,
    config_file: ConfigFile = None,
) -> None:
    """Pick sounds by a search or filters and print their file_ids, one per line, to pipe into
    tag, export or fx apply ('-' reads them): the dry run of a batch change."""

    def render(res: SelectResult) -> None:
        err_console.print(f"{res.count} sound(s) picked ({res.total} matched).")
        for s in res.sounds:
            console.print(s.file_id, highlight=False)

    _execute(
        "select",
        {
            "query": query,
            "favorites_only": favorites,
            "user_tag": user_tag,
            "root": root_filter,
            "format": format_filter,
            "min_duration": min_dur,
            "max_duration": max_dur,
            "min_loop_score": min_loop,
            "folders": _absolute_folders(folder_filter),
            "limit": limit,
        },
        as_json,
        config_file,
        render,
        server=server,
    )


@app.command("problems")
@_runs("problems")
def cmd_problems(
    kind: Annotated[
        str,
        typer.Option("--kind", help="error (indexing failed), missing (gone from disk) or all."),
    ] = "all",
    root_filter: RootFilter = None,
    offset: Offset = 0,
    limit: Annotated[int, typer.Option("--limit", "-n", help="At most this many files.")] = 100,
    as_json: JsonFlag = None,
    server: ServerFlag = None,
    config_file: ConfigFile = None,
) -> None:
    """List files the library could not index, with the reason, and files gone from disk."""

    def render(res: ProblemsResult) -> None:
        console.print(f"{res.errors} failed to index, {res.missing} missing from disk.")
        if not res.files:
            return
        table = Table(title=f"{res.offset + 1}-{res.offset + res.count} of {res.total}")
        table.add_column("Status")
        table.add_column("File", style="bold white")
        table.add_column("Reason")
        table.add_column("On disk")
        table.add_column("Path", style="dim")
        for f in res.files:
            table.add_row(
                "[red]error[/red]" if f.status == "error" else "[yellow]missing[/yellow]",
                escape(Path(f.native_path).name),
                escape(f.error or ""),
                "yes" if f.on_disk else "no",
                escape(f.native_path),
            )
        console.print(table)

    _execute(
        "problems",
        {"kind": kind, "root": root_filter, "offset": offset, "limit": limit},
        as_json,
        config_file,
        render,
        server=server,
    )


@app.command("paths")
@_runs("paths")
def cmd_paths(
    sounds: Sounds,
    as_json: JsonFlag = None,
    server: ServerFlag = None,
    config_file: ConfigFile = None,
) -> None:
    """The files on disk behind sounds (one native path per line on a terminal)."""

    def render(res: PathsResult) -> None:
        for e in res.paths:
            line = e.native_path if e.exists else f"{e.native_path}  (not on disk)"
            console.print(escape(line), highlight=False, soft_wrap=True)

    _execute(
        "paths",
        lambda: {"sounds": _sound_refs(sounds)},
        as_json,
        config_file,
        render,
        server=server,
    )


@app.command("export")
@_runs("export")
def cmd_export(
    sounds: Sounds,
    to: Annotated[
        Path | None,
        typer.Option("--to", help="Copy the original files into this folder (created if needed)."),
    ] = None,
    zip_file: Annotated[
        Path | None, typer.Option("--zip", help="Write them into this new .zip file instead.")
    ] = None,
    prefix: Annotated[
        str, typer.Option("--prefix", help="Put this in front of each file's name.")
    ] = "",
    as_json: JsonFlag = None,
    config_file: ConfigFile = None,
) -> None:
    """Copy the original files of sounds into a folder or a zip; existing files are kept."""
    if (to is None) == (zip_file is None):
        raise click_exc.UsageError("Give exactly one of --to FOLDER or --zip FILE.")

    def render(res: ExportResult) -> None:
        console.print(
            f"[bold green]Exported {res.count} file(s)[/bold green] "
            f"({res.total_bytes / (1024 * 1024):.1f} MB) to {escape(res.destination)}"
        )

    dest = to if to is not None else zip_file
    _execute(
        "export",
        lambda: {
            "sounds": _sound_refs(sounds),
            "destination": str(dest),
            "zip": zip_file is not None,
            "prefix": prefix,
        },
        as_json,
        config_file,
        render,
    )


def _render_roots(roots: list[RootEntry]) -> None:
    if not roots:
        console.print("[yellow]No library roots.[/yellow]")
    for r in roots:
        state = "" if r.available else "  [yellow](not reachable)[/yellow]"
        console.print(f"{escape(r.path)}{state}", highlight=False, soft_wrap=True)


def _render_indexing(ix: IndexStatus) -> None:
    if ix.state == "no_server":
        console.print("Indexer: no server runs, so nothing indexes in the background.")
    elif ix.state == "running":
        done = ix.indexed_ok + ix.errors
        console.print(
            f"Indexer: [cyan]running[/cyan], {done}/{ix.to_index} files "
            f"({ix.files_per_min:.1f} files/min, ETA {format_eta(ix.eta_seconds)})"
        )
    elif ix.state == "error":
        console.print(f"Indexer: [red]failed[/red]: {escape(ix.error or '')}")
    else:
        console.print("Indexer: idle")


def _render_status(res: StatusResult) -> None:
    _render_roots(res.roots)
    _render_indexing(res.indexing)
    f = res.files
    console.print(
        f"Files: {f.total_files} ({f.ok_files} ok, {f.error_files} errors, "
        f"{f.missing_files} missing)"
    )


@app.command("status")
@_runs("status")
def cmd_status(
    as_json: JsonFlag = None, server: ServerFlag = None, config_file: ConfigFile = None
) -> None:
    """Library roots, the background indexer's progress and file counts."""
    _execute("status", {}, as_json, config_file, _render_status, server=server)


@app.command("rescan")
@_runs("rescan")
def cmd_rescan(
    reindex: Annotated[
        bool, typer.Option("--reindex", help="Re-index every file, not only new and changed.")
    ] = False,
    wait: Annotated[
        bool, typer.Option("--wait", help="Wait for the run to end, progress on stderr.")
    ] = False,
    as_json: JsonFlag = None,
    config_file: ConfigFile = None,
) -> None:
    """Index every root in the background on the running server (`index` runs in this shell)."""
    _execute(
        "rescan",
        {"reindex": reindex},
        as_json,
        config_file,
        _render_status,
        server=None,
        then=wait_for_index if wait else None,
    )


roots_app = typer.Typer(help="List, add and remove library roots.", no_args_is_help=True)
app.add_typer(roots_app, name="roots")


@roots_app.command("list")
@_runs("status")
def cmd_roots_list(
    as_json: JsonFlag = None, server: ServerFlag = None, config_file: ConfigFile = None
) -> None:
    """The library roots and whether each is reachable."""
    _execute("status", {}, as_json, config_file, lambda r: _render_roots(r.roots), server=server)


def _render_roots_result(res: RootsResult) -> None:
    _render_roots(res.roots)
    if res.removed_files:
        console.print(f"Dropped {res.removed_files} sound(s) from the index.")
    _render_indexing(res.indexing)


@roots_app.command("add")
@_runs("roots_add")
def cmd_roots_add(
    path: Annotated[Path, typer.Argument(help="The folder to add.", show_default=False)],
    no_index: Annotated[bool, typer.Option("--no-index", help="Do not start indexing it.")] = False,
    as_json: JsonFlag = None,
    server: ServerFlag = None,
    config_file: ConfigFile = None,
) -> None:
    """Add a folder to the library and index it (on the running server)."""
    _execute(
        "roots_add",
        {"path": os.path.abspath(path), "index": not no_index},
        as_json,
        config_file,
        _render_roots_result,
        server=server,
    )


@roots_app.command("remove")
@_runs("roots_remove")
def cmd_roots_remove(
    path: Annotated[str, typer.Argument(help="A configured root.", show_default=False)],
    keep_files: Annotated[
        bool, typer.Option("--keep-files", help="Keep its sounds in the index.")
    ] = False,
    as_json: JsonFlag = None,
    server: ServerFlag = None,
    config_file: ConfigFile = None,
) -> None:
    """Remove a folder from the library and drop its sounds from the index."""
    _execute(
        "roots_remove",
        {"path": os.path.abspath(path), "keep_files": keep_files},
        as_json,
        config_file,
        _render_roots_result,
        server=server,
    )


# --- Audio commands (CLI4) ----------------------------------------------------------------------

fx_app = typer.Typer(
    help="Effects chains: list the modules, render one sound, apply a chain to many.",
    no_args_is_help=True,
)
app.add_typer(fx_app, name="fx")

ChainArg = Annotated[
    Path,
    typer.Argument(
        help="A chain JSON file (`featherfoley fx modules` shows the format), or a saved chain's "
        "name (`featherfoley fx chains`).",
        show_default=False,
    ),
]


def _chain_ref(chain: Path | None) -> str | None:
    """A chain argument as the commands take it: a file's absolute path, or a saved chain's name.
    A file in the current folder wins over a saved chain of the same name."""
    if chain is None:
        return None
    ref = str(chain)
    return os.path.abspath(ref) if is_chain_path(ref) or os.path.isfile(ref) else ref


FormatOpt = Annotated[
    str | None,
    typer.Option("--format", "-f", help="wav, flac, mp3, ogg or opus. Default: from the name."),
]
BitDepthOpt = Annotated[
    int | None,
    typer.Option("--bit-depth", help="WAV 16/24/32 (float), FLAC 16/24. Default: the source's."),
]
BitrateOpt = Annotated[
    int | None, typer.Option("--bitrate", help="MP3, Ogg, Opus bitrate in kbps. Default 192.")
]
SampleRateOpt = Annotated[
    int | None, typer.Option("--sample-rate", help="Resample the output (Hz).")
]
NoIndexOpt = Annotated[
    bool,
    typer.Option(
        "--no-index",
        help="Do not index outputs written inside a library folder (they are by default).",
    ),
]


StartOpt = Annotated[
    float | None,
    typer.Option("--start", help="Render from this time (seconds). Default: the start."),
]
EndOpt = Annotated[
    float | None, typer.Option("--end", help="Render up to this time (seconds). Default: the end.")
]
TrimSilenceOpt = Annotated[
    bool,
    typer.Option(
        "--trim-silence",
        help="Cut the silence (below -50 dBFS, or --silence-threshold) from the start and end "
        "of the sound.",
    ),
]
SilenceThresholdOpt = Annotated[
    float | None,
    typer.Option(
        "--silence-threshold",
        help="With --trim-silence: quieter than this counts as silence, in dBFS (-120 to -1; "
        "default -50). A sound that never gets louder than it is left whole.",
    ),
]


@fx_app.command("modules")
@_runs("fx_modules")
def cmd_fx_modules(as_json: JsonFlag = None, config_file: ConfigFile = None) -> None:
    """Every effect module, its parameters (range, default, unit) and the chain file format."""

    def render(res: FxModulesResult) -> None:
        table = Table(title="Effect modules")
        table.add_column("Type", style="bold white")
        table.add_column("v", justify="right")
        table.add_column("Category")
        table.add_column("Parameters")
        table.add_column("What it does", style="dim")
        for m in res.modules:
            params = ", ".join(m.params.get("properties", {}))
            table.add_row(
                escape(m.type),
                str(m.version),
                escape(m.category),
                escape(params),
                escape(m.description),
            )
        console.print(table)
        console.print("Full parameter schemas and the chain file format: --json.")

    _execute("fx_modules", {}, as_json, config_file, render)


@fx_app.command("formats")
@_runs("output_formats")
def cmd_fx_formats(as_json: JsonFlag = None, config_file: ConfigFile = None) -> None:
    """Output formats with their bit depths, bitrates and sample rates (`render`, `apply`)."""

    def render(res: OutputFormatsResult) -> None:
        table = Table(title="Output formats")
        table.add_column("Format", style="bold white")
        table.add_column("Bit depth / bitrate")
        table.add_column("Sample rates (Hz)")
        for f in res.formats:
            quality = (
                ", ".join("32 float" if d == 32 else f"{d}-bit" for d in f.bit_depths)
                if f.lossless
                else ", ".join(f"{r} kbps" for r in f.bitrates_kbps)
            )
            table.add_row(
                escape(f.format), escape(quality), escape(", ".join(map(str, f.sample_rates)))
            )
        console.print(table)
        console.print(
            "Defaults: the source's bit depth (nearest the format takes; "
            f"{res.default_bit_depth}-bit for a lossy source), {res.default_bitrate_kbps} kbps, "
            "the source's sample rate."
        )

    _execute("output_formats", {}, as_json, config_file, render)


@fx_app.command("chains")
@_runs("chains")
def cmd_fx_chains(as_json: JsonFlag = None, config_file: ConfigFile = None) -> None:
    """The saved chains (the Studio's Load chain). Use a name wherever a chain file goes."""

    def render(res: ChainsResult) -> None:
        for name in res.chains:
            console.print(escape(name), highlight=False)
        if not res.chains:
            console.print("No saved chains.")
        console.print(f"[dim]{escape(res.folder)}[/dim]", highlight=False)

    _execute("chains", {}, as_json, config_file, render)


@fx_app.command("save")
@_runs("chain_save")
def cmd_fx_save(
    chain: ChainArg,
    name: Annotated[
        str, typer.Argument(help="The name to save it under, as in the Studio.", show_default=False)
    ],
    replace: Annotated[
        bool, typer.Option("--replace", help="Replace the saved chain of this name.")
    ] = False,
    as_json: JsonFlag = None,
    config_file: ConfigFile = None,
) -> None:
    """Save a chain under a name, to load in the Studio or use by that name."""

    def render(res: ChainSaveResult) -> None:
        done = "Replaced" if res.replaced else "Saved"
        console.print(f"[bold green]{done}[/bold green] {escape(res.name)} ({escape(res.path)})")

    _execute(
        "chain_save",
        {"chain": _chain_ref(chain), "name": name, "replace": replace},
        as_json,
        config_file,
        render,
    )


@fx_app.command("render")
@_runs("fx_render", "index_files")
def cmd_fx_render(
    chain: ChainArg,
    sound: Annotated[
        str,
        typer.Argument(help="A file_id, an indexed path or any audio file.", show_default=False),
    ],
    output: Annotated[
        Path, typer.Option("--output", "-o", help="The file to write; must not exist.")
    ],
    start: StartOpt = None,
    end: EndOpt = None,
    trim_silence: TrimSilenceOpt = False,
    silence_threshold: SilenceThresholdOpt = None,
    fmt: FormatOpt = None,
    bit_depth: BitDepthOpt = None,
    bitrate: BitrateOpt = None,
    sample_rate: SampleRateOpt = None,
    no_index: NoIndexOpt = False,
    as_json: JsonFlag = None,
    config_file: ConfigFile = None,
) -> None:
    """Run an effects chain over one sound and write the result."""

    def render(res: FxRenderResult) -> None:
        f = res.file
        console.print(
            f"[bold green]Wrote[/bold green] {escape(f.target or '')} "
            f"({f.duration_s:.2f} s, {f.sample_rate} Hz, peak {f.peak_dbfs} dBFS)"
        )

    _execute(
        "fx_render",
        {
            "chain": _chain_ref(chain),
            "sound": _absolute_reference(sound),
            "output": os.path.abspath(output),
            "start": start,
            "end": end,
            "trim_silence": trim_silence,
            "silence_threshold_db": silence_threshold,
            "format": fmt,
            "bit_depth": bit_depth,
            "bitrate_kbps": bitrate,
            "sample_rate": sample_rate,
        },
        as_json,
        config_file,
        render,
        then=None if no_index else with_indexed_outputs,
    )


@fx_app.command("trace")
@_runs("fx_trace")
def cmd_fx_trace(
    chain: ChainArg,
    sound: Annotated[
        str,
        typer.Argument(help="A file_id, an indexed path or any audio file.", show_default=False),
    ],
    module: Annotated[
        str,
        typer.Option(
            "--module", "-m", help="The id of the dynamics module to trace, as the chain names it."
        ),
    ],
    step: Annotated[
        float,
        typer.Option("--step", help="Milliseconds per value in the series (--json)."),
    ] = 10.0,
    start: StartOpt = None,
    end: EndOpt = None,
    trim_silence: TrimSilenceOpt = False,
    silence_threshold: SilenceThresholdOpt = None,
    as_json: JsonFlag = None,
    config_file: ConfigFile = None,
) -> None:
    """How much a dynamics module in a chain (compressor, gate, de-esser, limiter or multiband
    compressor) turns the sound down over time."""

    def render(res: FxTraceResult) -> None:
        console.print(
            f"[bold]{escape(res.module)}[/bold] ({escape(res.type)}): most reduction "
            f"{res.most_reduction_db:.1f} dB at {res.most_reduction_at_s:.3f} s "
            f"of {res.duration_s:.2f} s"
        )
        for b in res.bands:
            console.print(f"{b.band}: {b.most_down_db:.1f} to {b.most_up_db:+.1f} dB")
        console.print("The reduction over time, one value per step: --json.")

    _execute(
        "fx_trace",
        {
            "chain": _chain_ref(chain),
            "sound": _absolute_reference(sound),
            "module": module,
            "step_ms": step,
            "start": start,
            "end": end,
            "trim_silence": trim_silence,
            "silence_threshold_db": silence_threshold,
        },
        as_json,
        config_file,
        render,
    )


@fx_app.command("apply")
@_runs("fx_apply", "index_files")
def cmd_fx_apply(
    chain: ChainArg,
    sounds: Annotated[
        list[str],
        typer.Argument(
            help="Sounds (file_id or path), audio files or folders; '-' reads them from stdin.",
            show_default=False,
        ),
    ],
    to: Annotated[Path, typer.Option("--to", help="The folder to write into.")],
    recursive: Annotated[
        bool, typer.Option("--recursive", "-r", help="Include subfolders of folders.")
    ] = False,
    suffix: Annotated[
        str, typer.Option("--suffix", help="Added to each name before the extension.")
    ] = "",
    trim_silence: TrimSilenceOpt = False,
    silence_threshold: SilenceThresholdOpt = None,
    fmt: FormatOpt = None,
    bit_depth: BitDepthOpt = None,
    bitrate: BitrateOpt = None,
    sample_rate: SampleRateOpt = None,
    no_index: NoIndexOpt = False,
    as_json: JsonFlag = None,
    config_file: ConfigFile = None,
) -> None:
    """Run an effects chain over many sounds or folders, one file each; existing files are kept.
    One failing file does not stop the rest: it is listed with its error."""

    def render(res: FxApplyResult) -> None:
        console.print(
            f"[bold green]Wrote {res.count} file(s)[/bold green] to {escape(res.destination)}"
        )
        for f in res.files:
            if f.error:
                err_console.print(f"[red]Failed:[/red] {escape(f.source)}: {escape(f.error)}")

    _execute(
        "fx_apply",
        lambda: {
            "chain": _chain_ref(chain),
            "sounds": _sound_refs(sounds),
            "destination": os.path.abspath(to),
            "recursive": recursive,
            "suffix": suffix,
            "trim_silence": trim_silence,
            "silence_threshold_db": silence_threshold,
            "format": fmt,
            "bit_depth": bit_depth,
            "bitrate_kbps": bitrate,
            "sample_rate": sample_rate,
        },
        as_json,
        config_file,
        render,
        then=None if no_index else with_indexed_outputs,
    )


# --- Analysis -----------------------------------------------------------------------------------


@app.command("analyze")
@_runs("analyze")
def cmd_analyze(
    sounds: Annotated[
        list[str],
        typer.Argument(
            help="Sounds (file_id or path) or audio files; '-' reads them from stdin.",
            show_default=False,
        ),
    ],
    chain: Annotated[
        Path | None,
        typer.Option(
            "--chain", help="Measure this chain's output instead, without writing a file."
        ),
    ] = None,
    fields: Annotated[
        list[str] | None,
        typer.Option(
            "--field",
            help=f"Only these measurements; repeat for several: {', '.join(ALL_FIELDS)}.",
        ),
    ] = None,
    compare: Annotated[
        bool,
        typer.Option(
            "--compare", help="With --chain: also measure the sound before it and what it changed."
        ),
    ] = False,
    start: StartOpt = None,
    end: EndOpt = None,
    trim_silence: TrimSilenceOpt = False,
    silence_threshold: SilenceThresholdOpt = None,
    as_json: JsonFlag = None,
    config_file: ConfigFile = None,
) -> None:
    """Measure sounds, or a chain's output: levels, true peak, loudness, silence, noise floor,
    stereo image, spectrum, onsets, envelope and pitch. One entry per sound; nothing is
    written."""

    def show(label: str, value: object, unit: str = "") -> None:
        text = "-" if value is None else f"{value}{unit}"
        console.print(f"  {label:<22}{escape(text)}")

    def render(result: AnalyzeResult) -> None:
        for i, res in enumerate(result.sounds):
            if i:
                console.print()
            render_one(res)

    def render_one(res: SoundAnalysis) -> None:
        if res.error is not None:
            console.print(
                f"[bold]{escape(Path(res.source).name)}[/bold]: [red]{escape(res.error)}[/red]",
                soft_wrap=True,
            )
            return
        what = " (chain output)" if res.chain_applied else ""
        console.print(
            f"[bold]{escape(Path(res.source).name)}[/bold]{what}: {res.duration_s:.3f} s, "
            f"{res.sample_rate} Hz, {res.channels} ch"
        )
        if res.format:
            f = res.format
            depth = "float" if f.float_samples else f"{f.bit_depth}-bit" if f.bit_depth else "lossy"
            show("format", f"{f.container} / {f.codec}, {depth}")
        if res.levels:
            lv = res.levels
            show("peak / true peak", f"{lv.peak_dbfs} dBFS / {lv.true_peak_dbtp} dBTP")
            show("RMS / crest factor", f"{lv.rms_dbfs} dBFS / {lv.crest_factor_db} dB")
            show("DC offset", lv.dc_offset_percent, " %")
            show("clipped samples", lv.clipped_samples)
        if res.loudness:
            ld = res.loudness
            show("integrated", ld.integrated_lufs, " LUFS")
            show("short-term max", ld.short_term_max_lufs, " LUFS")
            show("loudness range", ld.loudness_range_lu, " LU")
        if res.silence:
            si = res.silence
            show("silence start / end", f"{si.leading_silence_s} s / {si.trailing_silence_s} s")
            show("noise floor", si.noise_floor_dbfs, " dBFS")
        if res.stereo:
            sto = res.stereo
            show("stereo correlation", sto.correlation)
            show("balance (L-R)", sto.balance_db, " dB")
            show("mono fold-down", sto.mono_level_change_db, " dB")
        if res.spectrum:
            sp = res.spectrum
            show("centroid / rolloff", f"{sp.centroid_hz} Hz / {sp.rolloff_hz} Hz")
            show("flatness", sp.flatness)
            show("bands", ", ".join(f"{b.name} {b.level_db}" for b in sp.bands))
        if res.onsets:
            times = ", ".join(f"{t:.3f}" for t in res.onsets.times_s[:10])
            more = " ..." if res.onsets.count > 10 else ""
            show("onsets", f"{res.onsets.count}: {times}{more}" if res.onsets.count else 0)
        if res.envelope:
            ev = res.envelope
            tail = (
                f"{ev.tail_s} s{' (cut off)' if ev.tail_cut else ''}"
                if ev.tail_s is not None
                else None
            )
            rise = f"{ev.time_to_peak_s} s / {ev.attack_s} s" if ev.attack_s is not None else None
            show("time to peak / attack", rise)
            show("tail (-30 dB)", tail)
        if res.pitch:
            pt = res.pitch
            pitched = f"{pt.pitch_hz} Hz ({pt.note} {pt.cents:+} cents)" if pt.pitch_hz else None
            show("pitch", pitched)
            show("pitched share", pt.pitched_share)
        if res.change:
            ch = res.change
            console.print("[bold]What the chain changed[/bold]")
            show("peak / true peak", f"{ch.peak_change_db:+} dB / {ch.true_peak_change_db:+} dB")
            show("RMS", ch.rms_change_db, " dB")
            show("integrated", ch.integrated_change_lu, " LU")
            show("length", ch.duration_change_s, " s")
            show("clipped samples", ch.clipped_samples_added)
            show("bands", ", ".join(f"{b.name} {b.change_db:+}" for b in ch.bands))

    _execute(
        "analyze",
        lambda: {
            "sounds": _sound_refs(sounds),
            "chain": _chain_ref(chain),
            "fields": fields or None,
            "compare": compare,
            "start": start,
            "end": end,
            "trim_silence": trim_silence,
            "silence_threshold_db": silence_threshold,
        },
        as_json,
        config_file,
        render,
    )


@app.command("hits")
@_runs("hits")
def cmd_hits(
    sounds: Annotated[
        list[str],
        typer.Argument(
            help="Sounds (file_id or path) or audio files; '-' reads them from stdin.",
            show_default=False,
        ),
    ],
    min_gap: Annotated[
        float,
        typer.Option(
            "--min-gap", help="Hits closer together than this (s) count as one (steps: 0.2-0.3)."
        ),
    ] = HITS_MIN_GAP_S,
    max_hits: Annotated[
        int | None,
        typer.Option("--max-hits", "-n", help="Only the loudest this many, in time order."),
    ] = None,
    start: Annotated[
        Literal["first", "peak"],
        typer.Option(
            "--start",
            help="first: a hit's first sound; peak: its loudest transient (tight one-shots).",
        ),
    ] = "first",
    as_json: JsonFlag = None,
    config_file: ConfigFile = None,
) -> None:
    """Find each hit in sounds (steps, knocks, impacts): where to cut it in and out on zero
    crossings, its peak and envelope. Nothing is written; cut one out with fx render
    --start/--end."""

    def render(res: HitsResult) -> None:
        for i, s in enumerate(res.sounds):
            if i:
                console.print()
            name = escape(Path(s.source).name)
            if s.error is not None:
                console.print(f"[bold]{name}[/bold]: [red]{escape(s.error)}[/red]", soft_wrap=True)
                continue
            shown = f" (loudest {len(s.hits)} shown)" if len(s.hits) < s.count else ""
            console.print(f"[bold]{name}[/bold]: {s.count} hit(s){shown}")
            if not s.hits:
                continue
            table = Table(show_edge=False)
            for col in ("Start (s)", "End (s)", "Peak (dBFS)", "Attack (s)", "Tail (s)"):
                table.add_column(col, justify="right")
            for h in s.hits:
                tail = f"{h.tail_s:.3f}{' cut' if h.tail_cut else ''}"
                table.add_row(
                    f"{h.start_s:.6f}",
                    f"{h.end_s:.6f}",
                    f"{h.peak_dbfs:.1f}",
                    f"{h.attack_s:.3f}",
                    tail,
                )
            console.print(table)

    _execute(
        "hits",
        lambda: {
            "sounds": _sound_refs(sounds),
            "min_gap_s": min_gap,
            "max_hits": max_hits,
            "start": start,
        },
        as_json,
        config_file,
        render,
    )


@app.command("match")
@_runs("text_match")
def cmd_match(
    sounds: Annotated[
        list[str],
        typer.Argument(
            help="Sounds (file_id or path) or audio files; '-' reads them from stdin.",
            show_default=False,
        ),
    ],
    descriptions: Annotated[
        list[str],
        typer.Option("--description", "-d", help="What the sound should be; repeat for several."),
    ],
    chain: Annotated[
        Path | None,
        typer.Option("--chain", help="Score this chain's output instead, without writing a file."),
    ] = None,
    start: StartOpt = None,
    end: EndOpt = None,
    trim_silence: TrimSilenceOpt = False,
    silence_threshold: SilenceThresholdOpt = None,
    as_json: JsonFlag = None,
    server: ServerFlag = None,
    config_file: ConfigFile = None,
) -> None:
    """Score sounds against descriptions with the search model: does it still sound like what
    it should? Ranks candidates for a description too."""

    def render(res: TextMatchResult) -> None:
        table = Table(title="Text match")
        table.add_column("Sound", style="bold white")
        table.add_column("Description")
        table.add_column("Score", justify="right")
        table.add_column("Level", justify="right")
        table.add_column("Best part (s)", justify="right")
        for m in res.sounds:
            name = escape(Path(m.source).name)
            if m.error:
                table.add_row(name, f"[red]{escape(m.error)}[/red]", "", "", "")
                continue
            for sc in m.scores:
                table.add_row(
                    name,
                    escape(sc.description),
                    f"{sc.score:.3f}",
                    str(sc.match_level),
                    f"{sc.best_start_s:.2f}-{sc.best_end_s:.2f}",
                )
                name = ""
        console.print(table)

    _execute(
        "text_match",
        lambda: {
            "sounds": _sound_refs(sounds),
            "descriptions": descriptions,
            "chain": _chain_ref(chain),
            "start": start,
            "end": end,
            "trim_silence": trim_silence,
            "silence_threshold_db": silence_threshold,
        },
        as_json,
        config_file,
        render,
        server=server,
    )


class PictureFileResult(PictureInfo):
    """`picture`'s result as the CLI gives it: the PNG goes to a file, not into the JSON."""

    output: str = Field(description="The PNG file written.")


@app.command("picture")
@_runs("picture")
def cmd_picture(
    sound: Annotated[
        str,
        typer.Argument(help="A file_id, an indexed path or any audio file.", show_default=False),
    ],
    output: Annotated[
        Path, typer.Option("--output", "-o", help="The PNG file to write; must not exist.")
    ],
    chain: Annotated[
        Path | None,
        typer.Option("--chain", help="Draw this chain's output instead."),
    ] = None,
    view: Annotated[str, typer.Option("--view", help="both, waveform or spectrogram.")] = "both",
    width: Annotated[int, typer.Option("--width", help="Pixels, 200 to 4000.")] = 1200,
    height: Annotated[int, typer.Option("--height", help="Pixels, 100 to 2000.")] = 600,
    start: StartOpt = None,
    end: EndOpt = None,
    trim_silence: TrimSilenceOpt = False,
    silence_threshold: SilenceThresholdOpt = None,
    as_json: JsonFlag = None,
    config_file: ConfigFile = None,
) -> None:
    """Draw a sound, a part of it or a chain's output as a PNG: each channel's waveform above a
    spectrogram, with time and frequency marks."""
    import base64

    from .scan import to_os_path

    target = os.path.abspath(output)

    def params() -> dict[str, Any]:
        # Checked before drawing, so a bad name does not cost a decode.
        if Path(target).suffix.lower() != ".png":
            raise CommandError(
                "invalid_argument", f"The picture is a PNG: name it .png ({target})."
            )
        if os.path.exists(to_os_path(target)):
            raise CommandError("invalid_argument", f"Already exists, not overwritten: {target}")
        if not os.path.isdir(to_os_path(os.path.dirname(target))):
            raise CommandError("not_found", f"Folder not found: {os.path.dirname(target)}")
        return {
            "sound": _absolute_reference(sound),
            "chain": _chain_ref(chain),
            "view": view,
            "width": width,
            "height": height,
            "start": start,
            "end": end,
            "trim_silence": trim_silence,
            "silence_threshold_db": silence_threshold,
        }

    def write(res: Any, execution: str, ctx: CommandContext) -> tuple[Any, str]:
        assert isinstance(res, PictureResult)
        try:
            with open(to_os_path(target), "xb") as fh:
                fh.write(base64.b64decode(res.png_base64))
        except FileExistsError as exc:
            raise CommandError(
                "invalid_argument", f"Already exists, not overwritten: {target}"
            ) from exc
        except OSError as exc:
            raise CommandError("failed", f"Could not write {target}: {exc}") from exc
        fields = res.model_dump(exclude={"png_base64"})
        return PictureFileResult(output=target, **fields), execution

    def render(res: PictureFileResult) -> None:
        console.print(
            f"[bold green]Wrote[/bold green] {escape(res.output)} ({res.width}x{res.height}, "
            f"{res.duration_s:.2f} s of the sound from {res.start_s:.2f} s)"
        )

    _execute(
        "picture",
        params,
        as_json,
        config_file,
        render,
        then=write,
    )


# --- Variations ---------------------------------------------------------------------------------

variations_app = typer.Typer(
    help="Round-robin takes: copies of one sound that differ a little each time it plays.",
    no_args_is_help=True,
)
app.add_typer(variations_app, name="variations")

_SPEC = VariationSpec.model_fields


def _allowed(field: FieldInfo) -> str:
    """The limits validation puts on a number, for its option's help; empty if it has none."""
    low = next((m.ge for m in field.metadata if hasattr(m, "ge")), None)
    high = next((m.le for m in field.metadata if hasattr(m, "le")), None)
    return "" if low is None or high is None else f" Allowed: {low} to {high}."


def _spec_help(field: str) -> str:
    info = _SPEC[field]
    return f"{info.description}{_allowed(info)} Default {info.default}."


@variations_app.command("generate")
@_runs("variations_generate", "index_files")
def cmd_variations_generate(
    sound: Annotated[
        str,
        typer.Argument(help="A file_id, an indexed path or any audio file.", show_default=False),
    ],
    to: Annotated[Path, typer.Option("--to", help="The folder to write the takes into.")],
    count: Annotated[
        int | None, typer.Option("--count", "-n", help=_spec_help("count"), show_default=False)
    ] = None,
    style: Annotated[
        str | None, typer.Option("--style", help=_spec_help("pitch_style"), show_default=False)
    ] = None,
    pitch: Annotated[
        float | None, typer.Option("--pitch", help=_spec_help("pitch_cents"), show_default=False)
    ] = None,
    snap: Annotated[
        bool,
        typer.Option("--snap-to-notes", help=_spec_help("snap_to_notes")),
    ] = False,
    movement: Annotated[
        float | None,
        typer.Option("--movement", help=_spec_help("movement_cents"), show_default=False),
    ] = None,
    level: Annotated[
        float | None, typer.Option("--level", help=_spec_help("level_db"), show_default=False)
    ] = None,
    tone: Annotated[
        float | None, typer.Option("--tone", help=_spec_help("tone_db"), show_default=False)
    ] = None,
    attack: Annotated[
        float | None, typer.Option("--attack", help=_spec_help("attack_db"), show_default=False)
    ] = None,
    timing: Annotated[
        float | None, typer.Option("--timing", help=_spec_help("timing_ms"), show_default=False)
    ] = None,
    tail: Annotated[
        float | None, typer.Option("--tail", help=_spec_help("tail_pct"), show_default=False)
    ] = None,
    seed: Annotated[
        int | None,
        typer.Option(
            "--seed",
            help="Batch seed: the same sound, settings and seed give the same takes."
            + _allowed(VariationsParams.model_fields["seed"]),
            show_default=False,
        ),
    ] = None,
    chain: Annotated[
        Path | None,
        typer.Option(
            "--chain", help="A chain JSON file, or a saved chain's name, run over the sound first."
        ),
    ] = None,
    fmt: Annotated[
        str | None, typer.Option("--format", "-f", help="wav, flac, mp3, ogg or opus. Default wav.")
    ] = None,
    bit_depth: BitDepthOpt = None,
    bitrate: BitrateOpt = None,
    sample_rate: SampleRateOpt = None,
    no_index: NoIndexOpt = False,
    as_json: JsonFlag = None,
    config_file: ConfigFile = None,
) -> None:
    """Make round-robin takes of one sound, one file each (<name>_var_01 and on). Settings left
    out keep their defaults; existing files are kept (a new name gets " (2)")."""
    given: dict[str, Any] = {
        "count": count,
        "pitch_style": style,
        "pitch_cents": pitch,
        "snap_to_notes": True if snap else None,
        "movement_cents": movement,
        "level_db": level,
        "tone_db": tone,
        "attack_db": attack,
        "timing_ms": timing,
        "tail_pct": tail,
    }

    def render(res: VariationsResult) -> None:
        console.print(
            f"[bold green]Wrote {res.count} take(s)[/bold green] to {escape(res.destination)} "
            f"(seed {res.seed})"
        )
        for f in res.files:
            console.print(
                f"  {escape(Path(f.target or '').name)}  {f.duration_s:.2f} s  "
                f"{f.semitones * 100:+.0f} cents  {f.level_db:+.1f} dB"
            )

    _execute(
        "variations_generate",
        {
            "sound": _absolute_reference(sound),
            "destination": os.path.abspath(to),
            "chain": _chain_ref(chain),
            "spec": {k: v for k, v in given.items() if v is not None},
            "seed": seed,
            "format": fmt,
            "bit_depth": bit_depth,
            "bitrate_kbps": bitrate,
            "sample_rate": sample_rate,
        },
        as_json,
        config_file,
        render,
        then=None if no_index else with_indexed_outputs,
    )


# --- Split -------------------------------------------------------------------------------------

split_app = typer.Typer(
    help="Split a long recording (e.g. a dialogue session) into pieces at its pauses.",
    no_args_is_help=True,
)
app.add_typer(split_app, name="split")

_SPLIT = SplitSpec.model_fields


def _split_help(field: str) -> str:
    return f"{_SPLIT[field].description} Default {_SPLIT[field].default}."


SplitSound = Annotated[
    str, typer.Argument(help="A file_id, an indexed path or any audio file.", show_default=False)
]
SplitThreshold = Annotated[
    float | None,
    typer.Option("--threshold", help=_split_help("threshold_db"), show_default=False),
]
SplitMinPause = Annotated[
    float | None,
    typer.Option("--min-pause", help=_split_help("min_pause_ms"), show_default=False),
]
SplitPadding = Annotated[
    float | None, typer.Option("--padding", help=_split_help("padding_ms"), show_default=False)
]
SplitMinPiece = Annotated[
    float | None,
    typer.Option("--min-piece", help=_split_help("min_piece_ms"), show_default=False),
]
SplitJoin = Annotated[
    list[float] | None,
    typer.Option(
        "--join",
        help="Join the pieces at the cut whose pause holds this time (s), e.g. a cut's time "
        "from `split plan`, or at a --cut of this time. They become one file, the pause between "
        "them kept. Repeat for more.",
        show_default=False,
    ),
]
SplitCutOpt = Annotated[
    list[float] | None,
    typer.Option(
        "--cut",
        help="Also cut at this time (s), moved onto the nearest zero crossing. Repeat for more.",
        show_default=False,
    ),
]
SplitNameOpt = Annotated[
    list[str] | None,
    typer.Option(
        "--name",
        help="Name a piece: NUMBER=NAME (the number from `split plan`), e.g. 3=door-slam. The "
        "name is its file name and its marker label. Repeat for more.",
        show_default=False,
    ),
]
SplitChain = Annotated[
    Path | None,
    typer.Option(
        "--chain", help="A chain JSON file, or a saved chain's name, run over the sound first."
    ),
]


def _split_names(given: list[str] | None) -> list[dict[str, Any]]:
    """`NUMBER=NAME` options as the command's `names`."""
    out: list[dict[str, Any]] = []
    for item in given or []:
        number, sep, name = item.partition("=")
        if not sep or not number.strip().isdecimal() or not name.strip():
            raise typer.BadParameter(
                f"{item!r}: use NUMBER=NAME, e.g. 3=door-slam", param_hint="--name"
            )
        out.append({"number": int(number), "name": name.strip()})
    return out


def _split_params(
    sound: str,
    chain: Path | None,
    threshold: float | None,
    min_pause: float | None,
    padding: float | None,
    min_piece: float | None,
    join: list[float] | None,
    cut: list[float] | None,
    name: list[str] | None,
) -> dict[str, Any]:
    given = {
        "threshold_db": threshold,
        "min_pause_ms": min_pause,
        "padding_ms": padding,
        "min_piece_ms": min_piece,
    }
    return {
        "sound": _absolute_reference(sound),
        "chain": _chain_ref(chain),
        "spec": {k: v for k, v in given.items() if v is not None},
        "joins_s": join or [],
        "cuts_s": cut or [],
        "names": _split_names(name),
    }


@split_app.command("plan")
@_runs("split_plan")
def cmd_split_plan(
    sound: SplitSound,
    threshold: SplitThreshold = None,
    min_pause: SplitMinPause = None,
    padding: SplitPadding = None,
    min_piece: SplitMinPiece = None,
    join: SplitJoin = None,
    cut: SplitCutOpt = None,
    name: SplitNameOpt = None,
    chain: SplitChain = None,
    as_json: JsonFlag = None,
    config_file: ConfigFile = None,
) -> None:
    """List the pieces and cuts a split would make, without writing anything."""

    def render(res: SplitPlanResult) -> None:
        console.print(f"[bold]{res.count} piece(s)[/bold] in {res.duration_s:.2f} s")
        for pc in res.pieces:
            console.print(
                f"  {pc.number:>3}  {escape(pc.name)}  {pc.start_s:.2f}-{pc.end_s:.2f} s  "
                f"({pc.duration_s:.2f} s)",
                highlight=False,
            )
            if len(pc.ranges) > 1:
                for r in pc.ranges:
                    console.print(
                        f"         {r.start_s:.2f}-{r.end_s:.2f} s  ({r.duration_s:.2f} s)",
                        highlight=False,
                    )
        joined = [c for c in res.cuts if c.state != "cut"]
        for c in joined:
            console.print(f"  cut at {c.at_s:.2f} s: {c.state}", highlight=False)

    _execute(
        "split_plan",
        _split_params(sound, chain, threshold, min_pause, padding, min_piece, join, cut, name),
        as_json,
        config_file,
        render,
    )


@split_app.command("write")
@_runs("split_write", "index_files")
def cmd_split_write(
    sound: SplitSound,
    to: Annotated[Path, typer.Option("--to", help="The folder to write into.")],
    threshold: SplitThreshold = None,
    min_pause: SplitMinPause = None,
    padding: SplitPadding = None,
    min_piece: SplitMinPiece = None,
    join: SplitJoin = None,
    cut: SplitCutOpt = None,
    name: SplitNameOpt = None,
    leave_out: Annotated[
        list[int] | None,
        typer.Option(
            "--leave-out",
            help="Don't write this piece (its number in `split plan`). Repeat for more.",
            show_default=False,
        ),
    ] = None,
    one_file: Annotated[
        bool,
        typer.Option(
            "--one-file",
            help="One WAV (<name>.split.wav) with a marker per piece; a left-out piece is cut "
            "out of it with the pause after it.",
        ),
    ] = False,
    fade_ms: Annotated[
        float | None,
        typer.Option(
            "--fade-ms",
            help="Length (ms) of the fade in and out at each piece's cut edges. Default 10.",
            show_default=False,
        ),
    ] = None,
    no_fade: Annotated[
        bool, typer.Option("--no-fade", help="Write the pieces without fades.")
    ] = False,
    chain: SplitChain = None,
    fmt: Annotated[
        str | None, typer.Option("--format", "-f", help="wav, flac, mp3, ogg or opus. Default wav.")
    ] = None,
    bit_depth: BitDepthOpt = None,
    bitrate: BitrateOpt = None,
    sample_rate: SampleRateOpt = None,
    no_index: NoIndexOpt = False,
    as_json: JsonFlag = None,
    config_file: ConfigFile = None,
) -> None:
    """Split a sound at its pauses and write the pieces, one file each (<name>_01 and on).
    Settings left out keep their defaults; existing files are kept (a new name gets " (2)")."""

    def render(res: SplitWriteResult) -> None:
        console.print(
            f"[bold green]Wrote {res.count} file(s)[/bold green] to {escape(res.destination)}"
        )
        for f in res.files:
            console.print(f"  {escape(Path(f.target or '').name)}  {f.duration_s:.2f} s")

    params = _split_params(sound, chain, threshold, min_pause, padding, min_piece, join, cut, name)
    if fade_ms is not None:
        params["spec"] = {**params["spec"], "fade_ms": fade_ms}
    if no_fade:
        params["spec"] = {**params["spec"], "fade": False}
    _execute(
        "split_write",
        {
            **params,
            "destination": os.path.abspath(to),
            "leave_out": leave_out or [],
            "one_file": one_file,
            "format": fmt,
            "bit_depth": bit_depth,
            "bitrate_kbps": bitrate,
            "sample_rate": sample_rate,
        },
        as_json,
        config_file,
        render,
        then=None if no_index else with_indexed_outputs,
    )


# --- Loop --------------------------------------------------------------------------------------

loop_app = typer.Typer(
    help="Find where a sound loops cleanly, and write a seamless loop of it.",
    no_args_is_help=True,
)
app.add_typer(loop_app, name="loop")

_LOOP = LoopSpec.model_fields

LoopSound = Annotated[
    str, typer.Argument(help="A file_id, an indexed path or any audio file.", show_default=False)
]
LoopChain = Annotated[
    Path | None,
    typer.Option(
        "--chain", help="A chain JSON file, or a saved chain's name, run over the sound first."
    ),
]


@loop_app.command("find")
@_runs("loop_find")
def cmd_loop_find(
    sound: LoopSound,
    min_length: Annotated[
        float, typer.Option("--min-length", help="Shortest loop to suggest (s).")
    ] = 1.5,
    end: Annotated[
        float | None,
        typer.Option(
            "--end",
            help="Keep the loop's end here (s) and find starts for it. Default: both ends free.",
            show_default=False,
        ),
    ] = None,
    window: Annotated[
        float, typer.Option("--window", help="Audio compared on each side of a join (ms).")
    ] = 400,
    count: Annotated[int, typer.Option("--count", help="Most suggestions to list.")] = 8,
    chain: LoopChain = None,
    as_json: JsonFlag = None,
    config_file: ConfigFile = None,
) -> None:
    """List where a sound loops cleanly, best first."""

    def render(res: LoopFindResult) -> None:
        if not res.candidates:
            console.print(f"No loops found. {escape(res.reason or '')}", highlight=False)
            return
        for c in res.candidates:
            console.print(
                f"  {c.number:>2}  {c.start_s:.3f}-{c.end_s:.3f} s  ({c.duration_s:.2f} s)  "
                f"join {round(c.score * 100)}%{'  repeats' if c.period else ''}",
                highlight=False,
            )

    _execute(
        "loop_find",
        {
            "sound": _absolute_reference(sound),
            "chain": _chain_ref(chain),
            "min_length_s": min_length,
            "end_s": end,
            "window_ms": window,
            "count": count,
        },
        as_json,
        config_file,
        render,
    )


@loop_app.command("write")
@_runs("loop_write", "index_files")
def cmd_loop_write(
    sound: LoopSound,
    to: Annotated[Path, typer.Option("--to", help="The folder to write into.")],
    start: Annotated[float, typer.Option("--start", help="Loop start (s).")] = 0,
    end: Annotated[
        float | None,
        typer.Option(
            "--end", help="Loop end (s). Default: the end of the sound.", show_default=False
        ),
    ] = None,
    fade: Annotated[
        float | None,
        typer.Option(
            "--fade",
            help=f"{_LOOP['fade_ms'].description} Default {_LOOP['fade_ms'].default}.",
            show_default=False,
        ),
    ] = None,
    placement: Annotated[
        str | None,
        typer.Option(
            "--placement",
            help=f"{_LOOP['placement'].description} Default {_LOOP['placement'].default}.",
            show_default=False,
        ),
    ] = None,
    snap: Annotated[
        bool,
        typer.Option(
            "--snap/--no-snap",
            help="Move the points given onto the nearest rising zero crossing.",
        ),
    ] = True,
    chain: LoopChain = None,
    fmt: Annotated[
        str | None, typer.Option("--format", "-f", help="wav, flac, mp3, ogg or opus. Default wav.")
    ] = None,
    bit_depth: BitDepthOpt = None,
    bitrate: BitrateOpt = None,
    sample_rate: SampleRateOpt = None,
    no_index: NoIndexOpt = False,
    as_json: JsonFlag = None,
    config_file: ConfigFile = None,
) -> None:
    """Write a seamless loop of a sound (<name>.loop): its end crossfaded into its start. A WAV
    gets loop points a sampler reads; an existing file is kept (a new name gets " (2)")."""

    def render(res: LoopWriteResult) -> None:
        level = f", level {res.level_dev_db:+.1f} dB" if res.fade_ms > 0 else ""
        console.print(
            f"[bold green]Wrote[/bold green] {escape(res.file.target or '')}  "
            f"{res.duration_s:.2f} s, seam {round(res.seam_score * 100)}%{level}"
        )

    given = {"fade_ms": fade, "placement": placement}
    _execute(
        "loop_write",
        {
            "sound": _absolute_reference(sound),
            "chain": _chain_ref(chain),
            "destination": os.path.abspath(to),
            "start_s": start,
            "end_s": end,
            "snap": snap,
            "spec": {k: v for k, v in given.items() if v is not None},
            "format": fmt,
            "bit_depth": bit_depth,
            "bitrate_kbps": bitrate,
            "sample_rate": sample_rate,
        },
        as_json,
        config_file,
        render,
        then=None if no_index else with_indexed_outputs,
    )


# --- Agent skill (CLI5) -------------------------------------------------------------------------

skill_app = typer.Typer(
    help="The agent skill: teaches an AI agent (Claude Code, Codex, Cursor, Gemini CLI) to use "
    "this CLI. Install it for an agent, or print it.",
    no_args_is_help=True,
)
app.add_typer(skill_app, name="skill")


@skill_app.command("install")
def cmd_skill_install(
    agent: Annotated[
        str | None,
        typer.Argument(
            help="claude (~/.claude/skills), codex (~/.codex/skills), or cursor or gemini "
            "(~/.agents/skills). With --project: .agents/skills, or .claude/skills for claude.",
            show_default=False,
        ),
    ] = None,
    project: Annotated[
        bool,
        typer.Option("--project", help="Install into this folder's project, not your home."),
    ] = False,
    base: Annotated[
        Path | None,
        typer.Option("--dir", help="Install into DIR/featherfoley instead, for any other agent."),
    ] = None,
    as_json: JsonFlag = None,
) -> None:
    """Write SKILL.md and a command reference generated from this version. Installing again
    updates both; run it after updating FeatherFoley."""
    from .skill import install

    json_mode = _json_mode(as_json)
    try:
        _check_skill_target(agent, base)
        res = install(agent, project, Path(os.path.abspath(base)) if base else None)
    except CommandError as exc:
        _emit_error(exc, json_mode)
        raise typer.Exit(code=exc.exit_code) from exc
    if json_mode:
        _write_json(res.model_dump(mode="json"))
    else:
        verb = "Updated" if res.updated else "Installed"
        console.print(f"[bold green]{verb}[/bold green] the skill in {escape(res.path)}")


@skill_app.command("uninstall")
def cmd_skill_uninstall(
    agent: Annotated[
        str | None,
        typer.Argument(help="The agent it was installed for.", show_default=False),
    ] = None,
    project: Annotated[
        bool, typer.Option("--project", help="Remove it from this folder's project.")
    ] = False,
    base: Annotated[
        Path | None, typer.Option("--dir", help="Remove DIR/featherfoley instead.")
    ] = None,
    as_json: JsonFlag = None,
) -> None:
    """Remove the skill (its two files; anything else you put in its folder stays)."""
    from .skill import uninstall

    json_mode = _json_mode(as_json)
    try:
        _check_skill_target(agent, base)
        res = uninstall(agent, project, Path(os.path.abspath(base)) if base else None)
    except CommandError as exc:
        _emit_error(exc, json_mode)
        raise typer.Exit(code=exc.exit_code) from exc
    if json_mode:
        _write_json(res.model_dump(mode="json"))
    else:
        console.print(f"[bold green]Removed[/bold green] the skill from {escape(res.path)}")
        for k in res.kept:
            console.print(f"  Kept {escape(k)}", highlight=False)


def _check_skill_target(agent: str | None, base: Path | None) -> None:
    from .skill import AGENT_SKILL_DIRS

    if agent is not None and agent not in AGENT_SKILL_DIRS:
        raise CommandError(
            "usage", f"Unknown agent '{agent}': use {', '.join(AGENT_SKILL_DIRS)}, or --dir."
        )
    if agent is not None and base is not None:
        raise CommandError("usage", "Give an agent or --dir, not both.")


@skill_app.command("show")
def cmd_skill_show(
    reference: Annotated[
        bool, typer.Option("--reference", help="Print the generated command reference instead.")
    ] = False,
) -> None:
    """Print SKILL.md as Markdown (always, even when piped), e.g. to install it by hand."""
    from .skill import build_reference, skill_text

    sys.stdout.write(build_reference() if reference else skill_text())
    sys.stdout.flush()


_FILE_ID = re.compile(r"[0-9a-f]{24}")


def _absolute_folders(folders: list[str] | None) -> list[str] | None:
    """`--folder` values made absolute against this shell's working directory, as sound
    references are: the filter matches indexed (absolute) paths, so a relative one matched
    nothing. Blank values are left for the command to refuse."""
    if not folders:
        return None
    return [os.path.abspath(f) if f.strip() else f for f in folders]


def _absolute_reference(reference: str) -> str:
    """A relative path made absolute against this shell's working directory, since a server has
    its own. abspath, not resolve: following links would change which indexed path it names.
    Only path-like text is touched (a separator, an extension, or an existing file), so a file_id
    or a mistyped id stays as it was typed; an indexed file that is gone still resolves by path."""
    text = reference.strip()
    if not text or _FILE_ID.fullmatch(text):
        return text
    if os.path.isabs(text):
        return text
    looks_like_path = "/" in text or "\\" in text or bool(Path(text).suffix) or Path(text).exists()
    return os.path.abspath(text) if looks_like_path else text


def _open_browser_when_ready(host: str, port: int) -> None:
    """Open the web UI in the default browser once the server answers."""
    import threading
    import time
    import urllib.error
    import urllib.request
    import webbrowser

    display_host = host if host not in ("0.0.0.0", "::", "") else "127.0.0.1"
    if ":" in display_host and not display_host.startswith("["):
        display_host = f"[{display_host}]"
    url = f"http://{display_host}:{port}"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def wait_and_open() -> None:
        deadline = time.monotonic() + 120.0
        while time.monotonic() < deadline:
            try:
                opener.open(f"{url}/api/health", timeout=2)
                break
            except urllib.error.HTTPError:
                # Server is up even if the endpoint itself errored.
                break
            except OSError:
                time.sleep(0.25)
        else:
            err_console.print(
                f"[yellow]Timed out waiting for the server; open {url} manually.[/yellow]"
            )
            return
        webbrowser.open(url)

    threading.Thread(target=wait_and_open, daemon=True).start()


# --- Rendering ----------------------------------------------------------------------------------


def _fmt(value: float | None, pattern: str) -> str:
    return pattern.format(value) if value is not None else "-"


def _render_hits_table(hits: list[CompactHit], title: str, start: int = 1) -> None:
    if not hits:
        console.print(f"[yellow]No results[/yellow] for {escape(title)}.")
        return

    table = Table(title=escape(title))
    table.add_column("#", justify="right", style="dim")
    table.add_column("File", style="bold white")
    table.add_column("Dur (s)", justify="right")
    table.add_column("Offset (s)", justify="right", style="cyan")
    table.add_column("RRF", justify="right", style="green")
    table.add_column("CLAP", justify="right")
    table.add_column("BM25", justify="right")
    table.add_column("LUFS", justify="right")
    table.add_column("Loop", justify="right")
    table.add_column("Path", style="dim")

    for idx, h in enumerate(hits, start=start):
        fav = "* " if h.favorite else ""
        table.add_row(
            str(idx),
            escape(f"{fav}{h.filename}"),
            f"{h.duration_s:.2f}",
            f"{h.best_offset_s:.1f}",
            f"{h.scores.rrf_score:.4f}",
            _fmt(h.scores.clap_score, "{:.3f}"),
            _fmt(h.scores.bm25_score, "{:.2f}"),
            _fmt(h.lufs_integrated, "{:.1f}"),
            _fmt(h.loop_score, "{:.2f}"),
            escape(h.path),
        )
    console.print(table)


# --- Entry point --------------------------------------------------------------------------------


def _argv_wants_json(argv: list[str]) -> bool:
    if "--no-json" in argv:
        return False
    return "--json" in argv or not _stdout_is_terminal()


def main(argv: list[str] | None = None) -> None:
    """Console entry point: UTF-8 stdio, quiet logging, and usage errors under the contract."""
    force_utf8_stdio()
    logging.basicConfig(level=logging.WARNING, format="%(message)s", stream=sys.stderr)
    args = list(sys.argv[1:] if argv is None else argv)
    try:
        # args=None from the console script keeps Typer's wildcard expansion on Windows.
        rv = app(args=argv, prog_name="featherfoley", standalone_mode=False)
    except click_exc.UsageError as exc:
        if _argv_wants_json(args):
            _write_json(CommandError("usage", exc.format_message()).to_dict())
        exc.show(file=sys.stderr)
        sys.exit(EXIT_CODES["usage"])
    except typer.Abort:
        err_console.print("Aborted.")
        sys.exit(130)
    except click_exc.ClickException as exc:
        exc.show(file=sys.stderr)
        sys.exit(exc.exit_code)
    sys.exit(rv if isinstance(rv, int) else 0)


if __name__ == "__main__":
    main()
