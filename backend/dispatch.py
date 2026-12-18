"""Where a command runs: on the running local server or in this process (ADR 0013, CLI2 and CLI3).

Shared by the front ends that run commands for a caller outside the server: the CLI and the MCP
adapter. Progress and the reason for a fallback go to `ctx.log`, never into a result.
"""

from __future__ import annotations

import threading
import time
from contextlib import nullcontext
from typing import Any

from pydantic import BaseModel, ValidationError

from .commands import COMMANDS, Command, CommandContext, CommandError, SelectResult, run_command
from .commands_fx import IndexFilesResult
from .config import Config
from .server_client import ServerUnavailable, call_server, probe_server, server_url

#: Files per `index_files` request when fx outputs are indexed (CPU CLAP: about 1 s each), so
#: each request to a server answers well within its timeout.
INDEX_CHUNK = 25
#: How often a wait for a background index run asks the server for progress.
RESCAN_POLL_S = 2.0


def run(
    name: str,
    params: dict[str, Any],
    ctx: CommandContext,
    server: bool | None,
    *,
    quiet: bool = False,
) -> tuple[BaseModel, str]:
    """Run on a running local server when the command allows it, else in this process; returns
    the result and where it ran (`server` or `in-process`). `server`: None tries the server
    first, True requires it, False never uses it. Library writes follow `run_write`."""
    cmd = COMMANDS[name]
    params = _resolve_selection(name, params, ctx, server)
    if cmd.writes:
        return run_write(cmd, params, ctx, server)
    if cmd.server and server is not False:
        try:
            url, model_state = probe_server(ctx.config, check_model=cmd.uses_model)
            if cmd.uses_model and model_state not in (None, "ready"):
                ctx.log("The server's search model is not loaded yet; it loads now if needed.")
            payload = call_server(url, name, params, library_only=ctx.library_only)
        except ServerUnavailable as exc:
            if server:
                raise CommandError("backend_unavailable", f"Server required, but {exc}.") from exc
            if exc.kind != "none":
                ctx.log(f"Running in-process: {exc}.")
        else:
            if not quiet:
                ctx.log(f"Answered by the server at {url}.")
            try:
                return cmd.result.model_validate(payload), "server"
            except ValidationError as exc:
                # A server from another version of the app, with a different result shape.
                reason = "the server's answer does not match this version of the CLI"
                if server:
                    raise CommandError(
                        "backend_unavailable", f"Server required, but {reason}."
                    ) from exc
                ctx.log(f"Running in-process: {reason}.")
    elif server:
        raise CommandError("usage", f"'{name}' always runs in-process.")
    return run_command(name, ctx, params), "in-process"


def _resolve_selection(
    name: str, params: dict[str, Any], ctx: CommandContext, server: bool | None
) -> dict[str, Any]:
    """A command given `select` in place of sounds gets the sounds it picks, from the `select`
    command: on the server when one runs, so a search uses its model and an in-process command
    such as fx_apply does not load a second one. The command resolves it itself otherwise."""
    selection = params.get("select")
    if name == "select" or not selection or params.get("sounds"):
        return params
    picked, _ = run("select", dict(selection), ctx, server, quiet=True)
    assert isinstance(picked, SelectResult)
    ctx.log(f"The selection picks {picked.count} sound(s).")
    return {**params, "select": None, "sounds": [s.file_id for s in picked.sounds]}


def library_server(config: Config) -> str | None:
    """The URL of the server that serves this library (whatever its model), or None when none
    does. A server that answers but cannot take commands may serve it: that is an error, since
    writing next to it could conflict with its own writes."""
    try:
        return probe_server(config, check_model=False).url
    except ServerUnavailable as exc:
        if exc.kind != "unusable":
            return None
        raise CommandError(
            "backend_unavailable",
            f"Cannot change the library: {exc}. Library changes go through the server serving "
            "it, so they cannot conflict with its own writes; restart the server, or stop it.",
        ) from exc


def run_write(
    cmd: Command[Any, Any], params: dict[str, Any], ctx: CommandContext, server: bool | None
) -> tuple[BaseModel, str]:
    """A library has one writer: the server serving it when one runs (its store lock orders the
    caller's writes with its background indexer and the web UI), else this process."""
    if server and not cmd.server:
        raise CommandError("usage", f"'{cmd.name}' always runs in-process.")
    url = library_server(ctx.config)
    if url is None:
        if server:
            raise CommandError(
                "backend_unavailable",
                f"Server required, but none serves this library at {server_url(ctx.config)}.",
            )
        return run_command(cmd.name, ctx, params), "in-process"
    if not cmd.server:
        raise CommandError(
            "failed",
            f"The server at {url} serves this library, and '{cmd.name}' here would write the "
            "index next to it. Index on the server with `featherfoley rescan`, or stop it first.",
        )
    if server is False:
        raise CommandError(
            "usage",
            f"The server at {url} serves this library, so changes to it go through the server. "
            "Leave out --in-process, or stop the server.",
        )
    try:
        payload = call_server(url, cmd.name, params, library_only=ctx.library_only)
    except ServerUnavailable as exc:
        raise CommandError(
            "backend_unavailable",
            f"The server did not confirm the change: {exc}. It may have been made; check with "
            "`featherfoley status` or `featherfoley detail`.",
        ) from exc
    ctx.log(f"Done by the server at {url}.")
    try:
        return cmd.result.model_validate(payload), "server"
    except ValidationError as exc:
        raise CommandError(
            "backend_unavailable",
            "The server made the change, but its answer does not match this version of the "
            "CLI; restart the server.",
        ) from exc


def index_outputs(targets: list[str], ctx: CommandContext) -> tuple[IndexFilesResult, str] | None:
    """Index files written into the library, through the server serving it when one runs.
    A failure is logged, not raised: the files are written, only indexing is missing."""
    if not targets:
        return None
    files: list[Any] = []
    execution = "in-process"
    for i in range(0, len(targets), INDEX_CHUNK):
        try:
            part, execution = run("index_files", {"paths": targets[i : i + INDEX_CHUNK]}, ctx, None)
        except CommandError as exc:
            ctx.log(
                f"Written, but {len(targets) - i} file(s) not indexed: {exc.message} "
                "`featherfoley rescan` indexes them later."
            )
            break
        assert isinstance(part, IndexFilesResult)
        files += part.files
        ctx.log(f"Indexed {len(files)}/{len(targets)} ({execution}).")
    if not files:
        return None
    result = IndexFilesResult(count=len(files), files=files)
    for f in result.files:
        if f.status != "ok":
            ctx.log(f"Not indexed: {f.path}: {f.error}")
    return result, execution


def with_indexed_outputs(result: Any, execution: str, ctx: CommandContext) -> tuple[Any, str]:
    """An fx_render, fx_apply or variations_generate result, with the outputs it wrote into the library indexed."""
    if not result.in_library:
        return result, execution
    files = [result.file] if hasattr(result, "file") else result.files
    done = index_outputs([f.target for f in files if f.target], ctx)
    return result.model_copy(update={"indexed": done[0] if done else None}), execution


def wait_for_index(
    result: Any, execution: str, ctx: CommandContext, lock: threading.Lock | None = None
) -> tuple[Any, str]:
    """Follow a background index run on the server until it ends, progress to `ctx.log`.
    `lock`, when given, is held only for each progress request, not for the whole wait."""
    last = ""
    while result.indexing.state == "running":
        ix = result.indexing
        line = f"[{ix.indexed_ok + ix.errors}/{ix.to_index}] {ix.files_per_min:.1f} files/min"
        if line != last:
            ctx.log(line)
            last = line
        time.sleep(RESCAN_POLL_S)
        with lock or nullcontext():
            result, execution = run("status", {}, ctx, True, quiet=True)
    if result.indexing.state == "error":
        raise CommandError("failed", f"The index run failed: {result.indexing.error}")
    return result, execution
