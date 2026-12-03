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
from typing import Any

from .commands import EXIT_CODES, CommandError
from .config import Config

#: How long the health probe waits. A server on this machine answers in a few milliseconds; a
#: longer wait only delays the in-process fallback when the port is taken by something else.
HEALTH_TIMEOUT_S = 0.5
#: How long one command may take on the server. The first text query after the server starts
#: loads the CLAP model there, which can take tens of seconds on a CPU.
COMMAND_TIMEOUT_S = 180.0


class ServerUnavailable(Exception):
    """No suitable server answered; the reason says why (shown when falling back)."""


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


def probe_server(config: Config) -> str:
    """The base URL of a running server for this config's library, or ServerUnavailable."""
    url = server_url(config)
    try:
        with _opener().open(f"{url}/api/health", timeout=HEALTH_TIMEOUT_S) as resp:
            health = json.loads(resp.read().decode("utf-8"))
    except (OSError, ValueError) as exc:
        raise ServerUnavailable(f"no server at {url}") from exc
    if not isinstance(health, dict) or health.get("status") != "ok":
        raise ServerUnavailable(f"{url} is not a FeatherFoley server")
    db = health.get("database_path")
    if not isinstance(db, str):
        raise ServerUnavailable(f"the server at {url} is too old to run commands")
    if not _same_path(db, str(Path(config.db_dir))):
        raise ServerUnavailable(f"the server at {url} serves another library ({db})")
    model = health.get("embedding_model")
    if model != config.embedding.model_id:
        raise ServerUnavailable(f"the server at {url} is configured for another model ({model})")
    return url


def call_server(url: str, name: str, params: dict[str, Any]) -> dict[str, Any]:
    """Run command `name` on the server. A command error comes back as `CommandError`; a
    transport failure (refused, reset, timeout, not our API) as `ServerUnavailable`."""
    req = urllib.request.Request(
        f"{url}/api/commands/{name}",
        data=json.dumps(params).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with _opener().open(req, timeout=COMMAND_TIMEOUT_S) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        err = _command_error(exc)
        if err is not None:
            raise err from exc
        raise ServerUnavailable(f"the server refused the command (HTTP {exc.code})") from exc
    except TimeoutError as exc:
        # The server took the command and is still working on it: running it again here would
        # double the wait, so this is an error rather than a fallback.
        raise CommandError(
            "backend_unavailable",
            f"The server at {url} did not answer within {COMMAND_TIMEOUT_S:.0f} s; "
            "retry, or pass --in-process.",
        ) from exc
    except (OSError, ValueError) as exc:
        raise ServerUnavailable(f"the server did not answer ({exc})") from exc
    if not isinstance(payload, dict):
        raise ServerUnavailable("the server sent an unexpected answer")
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
