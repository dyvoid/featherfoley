# ADR 0036: The Working Folder Never Configures the App

- **Status:** Accepted
- **Date:** 2026-12-16
- **Supersedes:** [ADR 0025](0025-cli-finds-the-app-it-belongs-to.md) item 1 (the working-folder
  step of the config lookup)

## Context

ADR 0025 looked for `config.toml` (or `config.example.toml`) in the working folder before the
install's own. The CLI and the stdio MCP server are meant to run from any folder, often an agent's
project, a cloned repository or a downloaded sound pack. A `config.toml` there is common (many
tools use the name) and can name the executable FeatherFoley runs for every decode (`[paths]
ffmpeg`, `ffprobe`), so running a command in such a folder ran whatever that file pointed at. A
relative executable path, or a bare name on Windows, also resolved against the working folder even
with the user's own config.

The same class reached the model process: started with `python -m`, it put the working folder
first on its import path, so a `numpy.py` there was imported in place of the real one.

## Decision

1. **Config lookup:** `--config`, then `FEATHERFOLEY_CONFIG`, then the install's `config.toml`
   (`config.INSTALL_DIR`). The working folder is never searched.
2. **Executables:** a relative `[paths] ffmpeg` / `ffprobe` path is relative to the config file,
   like `data_dir`; a bare name is looked up only in absolute PATH folders
   (`ffmpeg.find_executable`), never the working folder.
3. **Child Python processes** start with `-P`, so the working folder is not on their import path.

## Consequences

- A config kept next to a project no longer applies by itself: pass `--config` or set
  `FEATHERFOLEY_CONFIG`. The checkout's own `config.toml`, which `start.bat` creates, works from
  any folder as before.
- `config.example.toml` is only a template; it is never loaded unless named explicitly.
