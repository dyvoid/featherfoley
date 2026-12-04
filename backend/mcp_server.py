"""`featherfoley mcp` (CLI6, ADR 0013): the command layer as MCP tools, generated, not hand-written.

One tool per command in `COMMANDS`: its parameters model is the input schema, its result model the
structured output, its docstring the description. A tool runs where the CLI would run the command
(`dispatch.run`): on the server serving the library when one runs, else in this process, which
keeps its search model per the `[model]` settings (ADR 0024). A failure is the command's error
object as the tool's text with `isError` set, so the client sees the real message and code.

A tool never takes another path: adding a command adds a tool, and its name, schema and errors
are the CLI's.
"""

from __future__ import annotations

import inspect
import json
import logging
import threading
from collections.abc import Callable
from importlib.metadata import version
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from pydantic import BaseModel, Field

from .commands import COMMANDS, Command, CommandContext, CommandError
from .config import Config, load_config
from .dispatch import library_server, with_indexed_outputs
from .dispatch import run as dispatch_run
from .embed_common import EmbedderProtocol

log = logging.getLogger(__name__)

#: Commands that are not tools: a full index run takes hours and is refused while a server serves
#: the library (`rescan` asks the server), eval is a developer's tool, and `index_files` runs as
#: part of fx_render and fx_apply.
NOT_TOOLS = frozenset({"index", "eval", "index_files"})
#: Commands that write files on this machine without changing the library.
WRITES_FILES = frozenset({"fx_render", "fx_apply", "export"})
#: Commands whose outputs inside a library folder are indexed afterwards, as the CLI does.
INDEXES_OUTPUTS = frozenset({"fx_render", "fx_apply"})

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})

INSTRUCTIONS = """FeatherFoley searches, organizes and processes the user's local sound-effects
library. Find sounds with `search` (a description plus filters such as max_duration or
min_loop_score) or `browse` (filters only); `similar` finds sounds like one. Results carry a
file_id: use it with the other tools. You cannot hear the sounds, so choose by duration,
loudness (lufs_integrated), loop_score, tags_summary and filename, and offer the user a short
list. `favorite`, `tag` and `note` change the user's library data: only when asked. `fx_modules`
lists the effect modules; `fx_render` and `fx_apply` take a chain as a JSON object (`{"version":
1, "modules": [{"id": "a", "type": "normalize", "version": 1, "params": {"peak_dbfs": -1}}]}`)
and write new files, never over existing ones. Paths are on the machine running FeatherFoley:
give absolute paths. A failed call returns {"error": {"code", "message"}}; the message says what
to do."""


def _changes_something(cmd: Command[Any, Any]) -> bool:
    return cmd.writes or cmd.name in WRITES_FILES


def tool_names(read_only: bool) -> list[str]:
    """The commands served as tools; `read_only` leaves out every one that changes anything."""
    return [
        name
        for name, cmd in COMMANDS.items()
        if name not in NOT_TOOLS and not (read_only and _changes_something(cmd))
    ]


def _description(cmd: Command[Any, Any]) -> str:
    doc = inspect.cleandoc(cmd.run.__doc__ or cmd.summary)
    if cmd.writes:
        doc += "\n\nChanges the user's library: only when the user asked for it."
    elif cmd.name in WRITES_FILES:
        doc += "\n\nWrites new files on the machine running FeatherFoley; never overwrites."
    return doc


def _signature(cmd: Command[Any, Any]) -> inspect.Signature:
    """The command's parameters as keyword arguments, so MCPServer derives the input schema from
    the params model's fields (types, constraints, descriptions, defaults)."""
    params: list[inspect.Parameter] = []
    for name, field in cmd.params.model_fields.items():
        annotation: Any = Annotated[
            (field.annotation, *field.metadata, Field(description=field.description))
        ]
        default = (
            inspect.Parameter.empty
            if field.is_required()
            else field.get_default(call_default_factory=True)
        )
        params.append(
            inspect.Parameter(
                name, inspect.Parameter.KEYWORD_ONLY, default=default, annotation=annotation
            )
        )
    return inspect.Signature(params, return_annotation=cmd.result)


def _tool(cmd: Command[Any, Any], ctx: CommandContext, lock: threading.Lock) -> Callable[..., Any]:
    def call(**kwargs: Any) -> BaseModel | CallToolResult:
        # One command at a time: they share this process's store and model.
        with lock:
            try:
                result, execution = dispatch_run(cmd.name, kwargs, ctx, None)
                if cmd.name in INDEXES_OUTPUTS:
                    result, execution = with_indexed_outputs(result, execution, ctx)
            except CommandError as exc:
                # Returned, not raised: a raised ToolError reaches the client prefixed with
                # "Error executing tool", and the error object should be the whole text.
                text = json.dumps(exc.to_dict(), ensure_ascii=False)
                return CallToolResult(content=[TextContent(type="text", text=text)], is_error=True)
        log.info("%s: %s", cmd.name, execution)
        return result

    call.__name__ = cmd.name
    call.__doc__ = _description(cmd)
    call.__signature__ = _signature(cmd)  # type: ignore[attr-defined]
    return call


def create_mcp_server(
    config: Config | None = None,
    *,
    read_only: bool = False,
    embedder: EmbedderProtocol | None = None,
    start_warm: bool = False,
) -> MCPServer:
    """The MCP server over `config`'s library. `embedder` replaces the model (tests)."""
    cfg = config or load_config()
    ctx = CommandContext(config=cfg, embedder=embedder, log=log.info)
    if start_warm and library_server(cfg) is None:
        # No server answers searches for this library, so this process will (ADR 0024).
        ctx.engine.model.start_warm()

    server = MCPServer(
        name="FeatherFoley",
        title="FeatherFoley",
        description="Search, organize and process a local sound-effects library.",
        instructions=INSTRUCTIONS,
        version=version("featherfoley"),
    )
    lock = threading.Lock()
    for name in tool_names(read_only):
        cmd = COMMANDS[name]
        changes = _changes_something(cmd)
        server.add_tool(
            _tool(cmd, ctx, lock),
            name=name,
            description=_description(cmd),
            annotations=ToolAnnotations(
                read_only_hint=not changes, destructive_hint=False, open_world_hint=False
            ),
            structured_output=True,
        )
    return server


def run_mcp_server(
    transport: Literal["stdio", "streamable-http"] = "stdio",
    host: str = "127.0.0.1",
    port: int = 8766,
    config: Config | None = None,
) -> None:
    """Serve until the client goes away. Over HTTP on an address other machines can reach, only
    the tools that change nothing are served (LAN clients are read-only, ADR 0023)."""
    cfg = config or load_config()
    read_only = transport != "stdio" and host not in LOOPBACK_HOSTS
    server = create_mcp_server(config=cfg, read_only=read_only, start_warm=cfg.model.start_warm)
    if transport == "stdio":
        server.run(transport="stdio")
    else:
        server.run(transport=transport, host=host, port=port)
