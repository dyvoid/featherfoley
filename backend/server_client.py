"""Running a command on a local `featherfoley serve` (ADR 0013, CLI2).

A running server has the model and the index open, so it answers in milliseconds where a fresh
process pays the torch import and the CLAP load. The CLI asks this module first for commands
marked `server=True` and runs the command itself when no suitable server answers.

Rules:
- Local only: the server is always reached at 127.0.0.1 on the configured port, never at the
  configured bind host, so a CLI never drives another machine.
- Same library only: the server's database must be the one the CLI's config points at.
- No proxies: loopback requests bypass HTTP(S)_PROXY and the Windows system proxy.
- Standard library only, so this path imports neither torch nor LanceDB.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Literal, NamedTuple

from .commands import EXIT_CODES, CommandError
from .config import Config

#: How long the health probe waits. A server on this machine answers in a few milliseconds; a
#: longer wait only delays the in-process fallback when the port is taken by something else.
HEALTH_TIMEOUT_S = 0.5
#: How long one command may take on the server. The first text query after the server starts
#: loads the CLAP model there, which can take tens of seconds on a CPU.
COMMAND_TIMEOUT_S = 180.0


ServerProblem = Literal["none", "foreign", "other_library", "other_model", "unusable"]


class ServerUnavailable(Exception):
    """No suitable server answered; the message says why (shown when falling back).

    `kind` tells a library write whether running in-process is safe: it is when nothing listens
    ("none"), when the port belongs to something else ("foreign") and when the server serves
    another library. It is not for "unusable": a FeatherFoley server answered but cannot take
    the command (an older version of the app, a broken answer), and it may serve this library.
    "other_model" only arises when the probe checks the model."""

    def __init__(self, message: str, kind: ServerProblem) -> None:
        super().__init__(message)
        self.kind: ServerProblem = kind


def server_url(config: Config) -> str:
    # A server bound to an IPv6 address listens on ::1 only (Windows sockets are IPv6-only).
    loopback = "[::1]" if ":" in config.server.host else "127.0.0.1"
    return f"http://{loopback}:{config.server.port}"


def _opener() -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _same_path(a: str, b: str) -> bool:
    def norm(p: str) -> str:
        return os.path.normcase(os.path.abspath(p)).rstrip("\\/")

    return norm(a) == norm(b)


class ServerInfo(NamedTuple):
    url: str
    #: The server's search model state (ADR 0024), or None from a server too old to say.
    model_state: str | None


def probe_server(config: Config, *, check_model: bool = True) -> ServerInfo:
    """A running server for this config's library, or ServerUnavailable.
    `check_model=False` accepts a server with another embedding model: library writes (roots,
    favorites, tags) do not use the model, and they must go to the server that owns the index."""
    url = server_url(config)
    try:
        with _opener().open(f"{url}/api/health", timeout=HEALTH_TIMEOUT_S) as resp:
            health = json.loads(resp.read().decode("utf-8"))
    except (OSError, ValueError) as exc:
        raise ServerUnavailable(f"no server at {url}", "none") from exc
    if not isinstance(health, dict) or health.get("status") != "ok":
        raise ServerUnavailable(f"{url} is not a FeatherFoley server", "foreign")
    db = health.get("database_path")
    if not isinstance(db, str):
        raise ServerUnavailable(f"the server at {url} is too old to run commands", "unusable")
    if not _same_path(db, str(Path(config.db_dir))):
        raise ServerUnavailable(
            f"the server at {url} serves another library ({db})", "other_library"
        )
    model = health.get("embedding_model")
    if check_model and model != config.embedding.model_id:
        raise ServerUnavailable(
            f"the server at {url} is configured for another model ({model})", "other_model"
        )
    state = health.get("model_state")
    return ServerInfo(url, state if isinstance(state, str) else None)


#: Request header asking the server to run a command for a caller that may read only the
#: library (`CommandContext.library_only`). It can only narrow what a command does.
LIBRARY_ONLY_HEADER = "X-FeatherFoley-Library-Only"


def call_server(
    url: str, name: str, params: dict[str, Any], *, library_only: bool = False
) -> dict[str, Any]:
    """Run command `name` on the server. A command error comes back as `CommandError`; a
    transport failure (refused, reset, timeout, not our API) as `ServerUnavailable`."""
    headers = {"Content-Type": "application/json"}
    if library_only:
        headers[LIBRARY_ONLY_HEADER] = "1"
    req = urllib.request.Request(
        f"{url}/api/commands/{name}",
        data=json.dumps(params).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with _opener().open(req, timeout=COMMAND_TIMEOUT_S) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        err = _command_error(exc)
        if err is not None and exc.code == 404 and err.code == "usage":
            # The server's app version has no such command: it predates this CLI.
            raise ServerUnavailable(
                f"the server at {url} does not have '{name}' (it runs an older version of the "
                "app); restart it",
                "unusable",
            ) from exc
        if err is not None:
            raise err from exc
        raise ServerUnavailable(
            f"the server refused the command (HTTP {exc.code})", "unusable"
        ) from exc
    except TimeoutError as exc:
        # The server took the command and is still working on it: running it again here would
        # double the wait, so this is an error rather than a fallback.
        raise CommandError(
            "backend_unavailable",
            f"The server at {url} did not answer within {COMMAND_TIMEOUT_S:.0f} s; "
            "retry, or pass --in-process.",
        ) from exc
    except (OSError, ValueError) as exc:
        raise ServerUnavailable(f"the server did not answer ({exc})", "unusable") from exc
    if not isinstance(payload, dict):
        raise ServerUnavailable("the server sent an unexpected answer", "unusable")
    return payload


def _command_error(exc: urllib.error.HTTPError) -> CommandError | None:
    """The command's own error from an HTTP error response, or None when it is not one."""
    try:
        body = json.loads(exc.read().decode("utf-8"))
        err = body["error"]
        code, message = err["code"], str(err["message"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return CommandError(code, message) if code in EXIT_CODES else None
