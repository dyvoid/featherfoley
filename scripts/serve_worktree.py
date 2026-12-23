"""Serve a branch as a test build next to the running app, without touching the checkout.

    uv run --no-project python scripts/serve_worktree.py <branch> [--port 8800] [--refresh]
    uv run --no-project python scripts/serve_worktree.py --stop [--port 8800]
    uv run --no-project python scripts/serve_worktree.py --remove

Uses one git worktree beside the checkout (in `featherfoley-test/`, a sibling of the checkout
folder), created on first use and moved to <branch> on every later run, so its Python environment
and node_modules are installed once and reused. It syncs the Python environment, builds the web
UI, then serves it in the foreground on --port. Stop it with Ctrl-C, or from anywhere with --stop:
that finds the process listening on --port (nothing is written to disk to track it), refuses
unless its executable or one of its arguments is in `featherfoley-test/`, and kills its process
tree. --remove stops the server on --port first, then deletes the worktree.

The checkout's own config, running app and library data are only read. The test build gets a
generated config (`featherfoley-test/config.toml`: a copy of the checkout's config.toml with its
own port and data folder) and a copy of the checkout's index in `featherfoley-test/data/`, so
library edits made while testing (favorites, tags, notes, saves to the library) never reach the
real library. The index copy is made once; --refresh replaces it with the checkout's current one.
Cached waveforms are copied too, on every run those the test folder does not have yet, so the
test build does not have to read each sound in full to draw it.

Standard library only, so it runs from any Python 3.11+ (or `uv run --no-project`).
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import socket
import subprocess
import sys
from pathlib import Path

DEFAULT_PORT = 8800


def _run(cmd: list[str], cwd: Path, env: dict[str, str] | None = None) -> None:
    exe = shutil.which(cmd[0])
    if exe is None:
        sys.exit(f"'{cmd[0]}' was not found on PATH.")
    # The caller's activated venv (if any) is not the worktree's: uv would warn about the mismatch.
    clean = {k: v for k, v in (env or os.environ).items() if k != "VIRTUAL_ENV"}
    subprocess.run([exe, *cmd[1:]], cwd=cwd, env=clean, check=True)


def _git(args: list[str], cwd: Path) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


def _checkout_root() -> Path:
    """The main checkout: the folder whose .git holds the worktrees, wherever this runs from."""
    common = Path(_git(["rev-parse", "--path-format=absolute", "--git-common-dir"], Path.cwd()))
    return common.parent


def _port_in_use(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def _listener_pid(port: int) -> int | None:
    """PID of the process listening on `port` on localhost, found live (no state files)."""
    if sys.platform == "win32":
        out = subprocess.run(
            ["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True
        ).stdout
        for line in out.splitlines():
            parts = line.split()
            if len(parts) >= 5 and parts[3] == "LISTENING" and parts[1].endswith(f":{port}"):
                return int(parts[4])
        return None
    out = subprocess.run(
        ["lsof", "-ti", f"tcp:{port}", "-sTCP:LISTEN"], capture_output=True, text=True
    ).stdout.split()
    return int(out[0]) if out else None


def _process_files(pid: int) -> list[str]:
    """The executable and command-line arguments of `pid`, found live. The executable alone does
    not identify a test server: a venv's python is a launcher (Windows) or a symlink (POSIX), so
    the process holding the port runs the base interpreter, and only its arguments (the venv's
    `featherfoley` script) point into the test folder."""
    if sys.platform == "win32":
        query = (
            f"$p = Get-CimInstance Win32_Process -Filter 'ProcessId={pid}';"
            " $p.ExecutablePath; $p.CommandLine"
        )
        cmd = ["powershell", "-NoProfile", "-Command", query]
        out = subprocess.run(cmd, capture_output=True, text=True).stdout.splitlines()
        exe = out[0].strip() if out else ""
        line = out[1] if len(out) > 1 else ""
        args = [a or b for a, b in re.findall(r'"([^"]*)"|(\S+)', line)]
        return [exe, *args] if exe else args
    try:
        exe = os.readlink(f"/proc/{pid}/exe")
        args = Path(f"/proc/{pid}/cmdline").read_bytes().decode(errors="replace").split("\0")
        return [exe, *args]
    except OSError:  # no /proc (macOS)
        out = subprocess.run(
            ["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True
        )
        return out.stdout.split()


def _norm(path: str | Path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def _stop_server(port: int, test_dir: Path) -> None:
    """Kill the test server on `port`, but only if it runs from the test folder."""
    pid = _listener_pid(port)
    if pid is None:
        print(f"[test-link] Nothing is listening on port {port}.")
        return
    files = [f for f in _process_files(pid) if f]
    inside = _norm(test_dir) + os.sep
    if not any(_norm(f).startswith(inside) for f in files):
        what = files[0] if files else "unknown"
        sys.exit(f"Port {port} is held by PID {pid} ({what}), not a test server. Left alone.")
    if sys.platform == "win32":
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], check=True)
    else:
        import signal

        os.kill(pid, signal.SIGTERM)
    print(f"[test-link] Stopped the server on port {port} (PID {pid}).")


def _set_keys(text: str, section: str, values: dict[str, str]) -> str:
    """Set `key = value` lines inside one [section] of a TOML text, adding what is missing."""
    lines = text.splitlines()
    out: list[str] = []
    current = ""
    pending = dict(values)
    section_end_seen = False
    for line in lines:
        header = re.match(r"\s*\[([^\]]+)\]\s*$", line)
        if header:
            if current == section and pending:
                out.extend(f"{k} = {v}" for k, v in pending.items())
                pending.clear()
            current = header.group(1).strip()
            section_end_seen = current == section
        elif current == section:
            key = re.match(r"\s*([A-Za-z0-9_]+)\s*=", line)
            if key and key.group(1) in pending:
                line = f"{key.group(1)} = {pending.pop(key.group(1))}"
        out.append(line)
    if pending:
        if not section_end_seen and current != section:
            out.append(f"\n[{section}]")
        out.extend(f"{k} = {v}" for k, v in pending.items())
    return "\n".join(out) + "\n"


def _toml_str(path: Path) -> str:
    return '"' + str(path).replace("\\", "/") + '"'


def _copy_peaks(real_data: Path, test_data: Path) -> None:
    """Add the waveform peaks the test data lacks. Copies, never links: the test server writes
    there. An outdated entry is harmless, the app checks it against the file's indexed mtime."""
    source = real_data / "peaks"
    if not source.is_dir():
        return
    target = test_data / "peaks"
    target.mkdir(parents=True, exist_ok=True)
    have = set(os.listdir(target))
    missing = [n for n in os.listdir(source) if n.endswith(".json") and n not in have]
    if not missing:
        return
    print(f"[test-link] Copying {len(missing)} cached waveforms...")
    for name in missing:
        try:
            shutil.copyfile(source / name, target / name)
        except FileNotFoundError:  # the running app may drop an entry meanwhile
            pass


def _prepare_config(root: Path, test_dir: Path, port: int, refresh: bool) -> Path:
    source = next(
        (p for p in (root / "config.toml", root / "config.example.toml") if p.is_file()), None
    )
    if source is None:
        sys.exit(f"No config.toml in {root}: start the app there once so it exists.")
    text = source.read_text(encoding="utf-8")
    data_match = re.search(r"^\s*data_dir\s*=\s*\"([^\"]*)\"", text, re.M)
    real_data = (root / (data_match.group(1) if data_match else "./data")).resolve()
    test_data = test_dir / "data"
    if refresh and test_data.exists():
        shutil.rmtree(test_data)
    if not test_data.exists():
        print(f"[test-link] Copying the library index from {real_data} (once)...")
        test_data.mkdir(parents=True)
        for name in ("lancedb", "settings.json"):
            src = real_data / name
            if src.is_dir():
                shutil.copytree(src, test_data / name)
            elif src.is_file():
                shutil.copy2(src, test_data / name)
    _copy_peaks(real_data, test_data)
    text = _set_keys(text, "paths", {"data_dir": _toml_str(test_data)})
    text = _set_keys(text, "server", {"host": '"127.0.0.1"', "port": str(port)})
    config = test_dir / "config.toml"
    config.write_text(text, encoding="utf-8")
    return config


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("branch", nargs="?", help="Branch to serve (local, or fetched from origin).")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--refresh", action="store_true", help="Recopy the library index.")
    ap.add_argument("--stop", action="store_true", help="Stop the test server on --port.")
    ap.add_argument(
        "--remove",
        action="store_true",
        help="Stop the test server on --port, then delete the test worktree (drops its caches).",
    )
    args = ap.parse_args()
    sys.stdout.reconfigure(line_buffering=True)  # type: ignore[union-attr]

    if not args.branch and not (args.remove or args.stop):
        ap.error("a branch is required")
    root = _checkout_root()
    test_dir = root.parent / "featherfoley-test"
    worktree = test_dir / "wt"

    if args.stop or args.remove:
        _stop_server(args.port, test_dir)
    if args.stop:
        return
    if args.remove:
        if worktree.exists():
            _git(["worktree", "remove", "--force", str(worktree)], root)
        print(f"[test-link] Removed {worktree}")
        return

    if _port_in_use(args.port):
        sys.exit(f"Port {args.port} is in use: another test server (or the app) is running there.")

    has_local = (
        subprocess.run(
            ["git", "rev-parse", "--verify", "--quiet", f"refs/heads/{args.branch}"],
            cwd=root,
            stdout=subprocess.DEVNULL,
        ).returncode
        == 0
    )
    ref = args.branch if has_local else f"origin/{args.branch}"
    # Detached: the worktree never claims the branch, so the checkout can still use it.
    if not worktree.exists():
        worktree.parent.mkdir(parents=True, exist_ok=True)
        _git(["worktree", "add", "--detach", str(worktree), ref], root)
    else:
        # The one worktree is reused: its .venv and node_modules stay, so a switch only costs
        # the difference (uv and npm are no-ops when the lockfiles did not change).
        _git(["checkout", "--detach", "--force", ref], worktree)

    config = _prepare_config(root, test_dir, args.port, args.refresh)
    env = {**os.environ, "FEATHERFOLEY_CONFIG": str(config)}

    print("[test-link] Syncing the Python environment...")
    _run(["uv", "sync"], worktree)
    print("[test-link] Building the web UI...")
    _run(["npm", "install", "--no-audit", "--no-fund"], worktree / "web")
    _run(["npm", "run", "build"], worktree / "web")

    print(f"[test-link] Serving {args.branch} at http://127.0.0.1:{args.port}")
    print("[test-link] Search works once the model has loaded (about a minute on a cold start).")
    _run(["uv", "run", "featherfoley", "serve", "--no-open"], worktree, env)


if __name__ == "__main__":
    main()
