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
import sys
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any, Literal, TypeVar

import typer
from pydantic import BaseModel, ValidationError
from rich.console import Console
from rich.markup import escape
from rich.table import Table

# Typer vendors Click and raises its own copies of Click's exceptions; catching the `click`
# package's classes would miss them.
from typer._click import exceptions as click_exc

from .commands import (
    COMMANDS,
    EXIT_CODES,
    CommandContext,
    CommandError,
    CompactHit,
    EvalResult,
    IndexResult,
    SearchResult,
    SimilarResult,
    SoundDetail,
    StatsResult,
    run_command,
)
from .config import Config, load_config
from .search_types import SearchMode
from .server_client import ServerUnavailable, call_server, probe_server

app = typer.Typer(
    name="featherfoley",
    help=(
        "Local semantic and hybrid search engine for sound-effects libraries.\n\n"
        "Results go to stdout, logs to stderr. Output is JSON when stdout is not a terminal "
        "(or with --json). Exit codes: 0 ok, 1 failed, 2 usage or invalid argument, 3 not "
        "found, 4 model or index mismatch, 5 backend unavailable."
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
    # load_config falls back to defaults for a missing file; an explicit path must exist.
    if config_file is not None and not config_file.is_file():
        raise CommandError("not_found", f"Config file not found: {config_file}")
    try:
        cfg: Config = load_config(config_file)
    except Exception as exc:  # noqa: BLE001 - TOML and validation errors alike
        raise CommandError("invalid_argument", f"Could not load the config: {exc}") from exc
    return CommandContext(config=cfg, log=_log)


def _run(name: str, params: dict[str, Any], ctx: CommandContext, server: bool | None) -> Any:
    """Run on a running local server when the command allows it, else in this process.
    `server`: None tries the server first, True requires it, False never uses it."""
    cmd = COMMANDS[name]
    if cmd.server and server is not False:
        try:
            url = probe_server(ctx.config)
            payload = call_server(url, name, params)
        except ServerUnavailable as exc:
            if server:
                raise CommandError("backend_unavailable", f"Server required, but {exc}.") from exc
            if not str(exc).startswith("no server"):
                _log(f"Running in-process: {exc}.")
        else:
            _log(f"Answered by the server at {url}.")
            try:
                return cmd.result.model_validate(payload), "server"
            except ValidationError as exc:
                # A server from another version of the app, with a different result shape.
                reason = "the server's answer does not match this version of the CLI"
                if server:
                    raise CommandError(
                        "backend_unavailable", f"Server required, but {reason}."
                    ) from exc
                _log(f"Running in-process: {reason}.")
    elif server:
        raise CommandError("usage", f"'{name}' always runs in-process.")
    return run_command(name, ctx, params), "in-process"


def _execute(
    name: str,
    params: dict[str, Any],
    json_flag: bool | None,
    config_file: Path | None,
    render: Callable[[Any], None],
    server: bool | None = False,
) -> None:
    """Run command `name` and print its result, or its error with the contract's exit code."""
    json_mode = _json_mode(json_flag)
    try:
        result, execution = _run(name, params, _context(config_file), server)
    except CommandError as exc:
        _emit_error(exc, json_mode)
        raise typer.Exit(code=exc.exit_code) from exc
    if json_mode:
        _write_json({"execution": execution, **result.model_dump(mode="json")})
    else:
        render(result)
    for warning in getattr(result, "warnings", []):
        err_console.print(f"[yellow]Warning:[/yellow] {escape(warning)}")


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


# --- Commands -----------------------------------------------------------------------------------


@app.command("search")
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
    min_dur: Annotated[float | None, typer.Option("--min-dur", help="Minimum seconds.")] = None,
    max_dur: Annotated[float | None, typer.Option("--max-dur", help="Maximum seconds.")] = None,
    min_lufs: Annotated[float | None, typer.Option("--min-lufs", help="Minimum LUFS.")] = None,
    max_lufs: Annotated[float | None, typer.Option("--max-lufs", help="Maximum LUFS.")] = None,
    sample_rate: Annotated[
        int | None, typer.Option("--sample-rate", help="Only this sample rate (Hz).")
    ] = None,
    channels: Annotated[
        int | None, typer.Option("--channels", help="Only this channel count.")
    ] = None,
    format_filter: Annotated[
        str | None, typer.Option("--format", help="Only this format (wav, flac, ...).")
    ] = None,
    root_filter: Annotated[
        str | None, typer.Option("--root", help="Only files under this library root.")
    ] = None,
    favorites: Annotated[bool, typer.Option("--favorites", help="Only favorites.")] = False,
    user_tag: Annotated[
        str | None, typer.Option("--user-tag", help="Only sounds with this user tag.")
    ] = None,
    min_loop: Annotated[
        float | None, typer.Option("--min-loop", help="Minimum loop score (0 to 1).")
    ] = None,
    detail: Detail = False,
    as_json: JsonFlag = None,
    server: ServerFlag = None,
    config_file: ConfigFile = None,
) -> None:
    """Search the library by description, keywords and filters."""

    def render(res: SearchResult) -> None:
        for s in res.searches:
            _render_hits_table(s.results, title=f"Search: '{s.query}' ({res.mode})")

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
            "detail": detail,
        },
        as_json,
        config_file,
        render,
        server=server,
    )


@app.command("similar")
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
    mcp_only: Annotated[
        bool,
        typer.Option("--mcp", help="Run the MCP server instead of the HTTP API."),
    ] = False,
    mcp_transport: Annotated[
        Literal["stdio", "sse", "streamable-http"],
        typer.Option("--mcp-transport", help="MCP transport when --mcp is set."),
    ] = "stdio",
    config_file: ConfigFile = None,
    open_browser: Annotated[
        bool,
        typer.Option(
            "--open/--no-open",
            help="Open the web UI in the default browser once the server answers.",
        ),
    ] = False,
) -> None:
    """Start the web server and UI (or the MCP server with --mcp)."""
    import uvicorn

    from .api import create_app
    from .mcp_server import run_mcp_server

    try:
        cfg = _context(config_file).config
    except CommandError as exc:
        _emit_error(exc, json_mode=False)
        raise typer.Exit(code=exc.exit_code) from exc
    bind_host = host or cfg.server.host
    bind_port = port or cfg.server.port

    if mcp_only:
        run_mcp_server(transport=mcp_transport, host=bind_host, port=bind_port, config=cfg)
        return

    if open_browser:
        _open_browser_when_ready(bind_host, bind_port)

    fastapi_app = create_app(config=cfg)
    err_console.print(
        f"[bold green]Starting FeatherFoley server on http://{bind_host}:{bind_port}[/bold green]"
    )
    uvicorn.run(fastapi_app, host=bind_host, port=bind_port, log_level="info")


_FILE_ID = re.compile(r"[0-9a-f]{24}")


def _absolute_reference(reference: str) -> str:
    """A relative path made absolute against this shell's working directory, since a server has
    its own. abspath, not resolve: following links would change which indexed path it names.
    Only path-like text is touched (a separator, an extension, or an existing file), so a file_id
    or a mistyped id stays as it was typed; an indexed file that is gone still resolves by path."""
    text = reference.strip()
    if not text or _FILE_ID.fullmatch(text) or os.path.isabs(text):
        return reference
    looks_like_path = "/" in text or "\\" in text or bool(Path(text).suffix) or Path(text).exists()
    return os.path.abspath(text) if looks_like_path else reference


def _open_browser_when_ready(host: str, port: int) -> None:
    """Open the web UI in the default browser once the server answers."""
    import threading
    import time
    import urllib.error
    import urllib.request
    import webbrowser

    display_host = host if host not in ("0.0.0.0", "::", "") else "127.0.0.1"
    url = f"http://{display_host}:{port}"

    def wait_and_open() -> None:
        deadline = time.monotonic() + 120.0
        while time.monotonic() < deadline:
            try:
                urllib.request.urlopen(f"{url}/api/health", timeout=2)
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


def _render_hits_table(hits: list[CompactHit], title: str) -> None:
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

    for idx, h in enumerate(hits, start=1):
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
