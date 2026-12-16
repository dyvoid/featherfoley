# ADR 0025: The CLI Finds the App It Belongs To, Without Writing Anything Down

- **Status:** Accepted; item 1's working-folder step superseded by [ADR 0036](0036-the-working-folder-never-configures-the-app.md)
- **Date:** 2026-12-04
- **Amends:** [ADR 0013](0013-cli-first-agent-interface.md) (how a command run from any folder
  reaches the user's library)

## Context

The intended use is the Unity CLI's: the user starts FeatherFoley (`start.bat`, which runs
`featherfoley serve` from the checkout), tells an agent it is running, and the agent works on the
library from its own folder. Two things broke that. The `featherfoley` command lived only in the
checkout's `.venv`, so an agent's shell could not find it. And a command run outside the checkout,
with no config, fell back to defaults: it created an empty library in the current folder and
answered every search with nothing, a silent wrong answer.

A file written by the running server (its port and config) was rejected: a crash or a power cut
leaves it behind, stale. The running server already announces itself on its port, and that cannot
go stale.

## Decision

1. **With no config given, the CLI uses the config of the install it runs from.** The lookup
   (`config.find_config`): `FEATHERFOLEY_CONFIG`, then `config.toml` (or `config.example.toml`) in
   the working folder, then `config.toml` in the checkout the package lives in
   (`config.INSTALL_DIR`). The server `start.bat` runs uses that same file, so a command from any
   folder opens the same library, and the CLI2 probe of the configured port finds that server.
   Nothing is stored, so nothing goes stale; it also works while the app is closed (commands then
   run in-process).
2. **No config is an error, not defaults**, for every front end that opens the user's library
   (CLI, `mcp`, `serve`): `load_config(required=True)` raises `ConfigNotFoundError`, which the CLI
   reports as `not_found` (exit 3) with what to do. A `FEATHERFOLEY_CONFIG` that names a missing
   file is the same error.
3. **`start.bat` keeps one user PATH entry pointing at the checkout's `.venv\Scripts`**, the
   folder it runs from. On every start it adds it if missing and replaces earlier FeatherFoley
   entries (a `.venv\Scripts` holding `featherfoley.exe`, or a missing one with "featherfoley" in
   its path), so moving the checkout heals on the next start; a leftover entry only fails "not
   found" (`scripts/ensure-path.ps1`). It edits the registry value keeping its type, so `%VARIABLES%`
   in it stay as they are, never with `setx`, which truncates long values. Windows hands a changed
   PATH only to programs started afterwards.

## Considered

- **A running-instance file** (port, config path, pid): rejected, stale after a crash.
- **Asking the running server for its config path:** works for a CLI installed apart from the
  checkout, which no one does today; the install-relative lookup is simpler and also works with
  the app closed. Revisit if the CLI is ever packaged on its own.
- **A shim script in `~/.local/bin`:** another file to keep current; the PATH entry is one value
  start.bat rewrites anyway.

## Consequences

- An agent needs to be told once that `featherfoley` exists; `featherfoley --help` leads it to the
  skill.
- A CLI installed outside a checkout (a wheel, `uv tool`) has no install config and needs
  `--config` or `FEATHERFOLEY_CONFIG`.
