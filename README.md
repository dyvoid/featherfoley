# FeatherFoley

[![CI](https://github.com/dyvoid/featherfoley/actions/workflows/ci.yml/badge.svg)](https://github.com/dyvoid/featherfoley/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white)
![TypeScript](https://img.shields.io/badge/TypeScript-5.6-3178C6?logo=typescript&logoColor=white)
![CUDA](https://img.shields.io/badge/CUDA-fp16%20CLAP-76B900?logo=nvidia&logoColor=white)
![LanceDB](https://img.shields.io/badge/LanceDB-Hybrid%20RRF-6E56CF)
![MCP](https://img.shields.io/badge/MCP-stdio%20%7C%20HTTP-000000)

A local, offline search engine for large personal sound-effects libraries (30–100 GB+) using natural-language descriptions (`laion/larger_clap_general` audio-text embeddings), hybrid keyword ranking (BM25 + Reciprocal Rank Fusion), and audio similarity — plus a sound-design studio in the browser for trimming, an effects chain, seamless looping, and round-robin variation generation, with an MCP server.

## Features

- **Hybrid Audio + Lexical Retrieval:** Combines 512-d CLAP embeddings over 10s/5s overlapping audio windows with native LanceDB BM25 full-text search over filenames, folder hierarchies, container tags, BWF `bext`, and iXML metadata via Reciprocal Rank Fusion (`k = 60`).
- **Inline Query Syntax & Hard Filters:** Filter inline (`dur:0-2`, `loop:true`, `fmt:wav`, `tag:impact`, `fav:true`, `"exact phrase"`, `-exclusion` of words starting with the term) or via the collapsible filter drawer (duration range, integrated LUFS range, format, loopable only, tag, favorites).
- **Scale-Ready Browsing & Infinite Scroll:** Browse empty queries or filtered views across 10k–100k+ file libraries with `offset`/`limit` pagination, sort modes (`Relevance`, `Name A–Z`, `Name Z–A`, `Shortest first`, `Longest first`, `Loudest first`, `Quietest first`), automatic infinite scroll, and viewport-lazy waveform rendering.
- **Studio Auditioning Workspace:**
  - Continuous anti-aliased mirror-envelope mini-waveforms with pointer-drag scrubbing, best-window highlights on long files, and a real-time 16-band Web Audio FFT spectrum & peak-hold meter.
  - Instant HTTP `Range` (`206 Partial Content`) playback starting at the best-matching 10s window offset, with on-the-fly WAV transcoding (bundled `ffmpeg`) and disk caching for non-browser-native formats (AIFF, multichannel, 32-bit float).
  - Keyboard-first workflow (<kbd>↑</kbd>/<kbd>↓</kbd> navigate, <kbd>Space</kbd> play/pause, <kbd>R</kbd> reveal in Explorer, <kbd>F</kbd> toggle favorite, <kbd>Enter</kbd> toggle inspector, <kbd>/</kbd> focus search, <kbd>E</kbd> edit in Studio) and drag-and-drop reference audio matching.
- **Studio:** Library and Studio are tabs (<kbd>Alt</kbd>+<kbd>1</kbd> / <kbd>Alt</kbd>+<kbd>2</kbd>) that each keep their state. Send a result there with **Edit in Studio** (<kbd>E</kbd>), or open or drop any audio file. Edits are non-destructive and rendered by the backend's effects chain ([ADR 0011](docs/adr/0011-backend-effects-chain.md)); the browser plays, displays and runs the Create tools.
  - **Edit tab** — trim with IN/OUT markers and fields (plus Trim silence), then a free-order **effects chain**: Gain, Normalize (with presets), Clipper, Fades, Reverse, Utility (DC offset, polarity, channel swap, stereo width), a five-band EQ with a live spectrum, and Pitch (semitones and cents, length kept). Add, bypass, drag to reorder, collapse and remove modules; knobs reset with double-click or Ctrl+click; an Output fader with a live meter; undo / redo. Select a module to see its own output on the waveform, with its input faintly behind it, or switch to the final output.
  - **Create tab** — **Loop**: a seamless loop with a crossfaded seam (pre-roll, post-roll or internal), an automatic loop-point finder and a seam scope. **Variations**: round-robin takes with pitch and volume curves, in Foley or Melodic mode. **Split**: cut a long recording into pieces at its pauses; join pieces, add and move cuts by hand, and switch pieces off to leave them out.
  - **Output** — every page **saves into a library folder** (indexed like any other file) or **downloads** (WAV, FLAC, MP3, Ogg Vorbis or Opus; several files as one zip). 16-bit WAV and FLAC are dithered (`[output] dither` in `config.toml`). Outputs keep the source WAV's BWF/iXML metadata (its description only when the length is unchanged), loops saved as WAV carry loop points, and the Split page can write one WAV with a marker at each piece. **Edit** makes a loop or take the file being edited, with Undo.
- **First-Run Folder Setup & Live Background Indexing:** Add or remove library folders directly from the UI (with native Windows folder picker support); files are decoded and embedded in the background and search unlocks automatically as soon as the first batch commits.
- **MCP Server:** Exposes `search_sounds`, `batch_search`, `find_similar`, `get_sound`, and `library_stats` over `stdio` and `streamable-http`.

## Requirements

Two things to install. The launcher sets up everything else: it installs Python and all Python and web
dependencies, PyTorch with its own CUDA libraries, and ffmpeg (a build ships with the Python
packages).

| Install | What it is for | On Windows |
|---|---|---|
| [**uv**](https://docs.astral.sh/uv/getting-started/installation/) | Installs Python (3.12, pinned in `.python-version`) and the backend's packages | `winget install --id=astral-sh.uv -e` |
| [**Node.js**](https://nodejs.org/en/download) 20 or newer (LTS) | Builds the web UI; `npm` comes with it | The installer from the link |

Open a new terminal after installing, so the new commands are found. To use your own ffmpeg
instead of the bundled one, set `[paths] ffmpeg` (and optionally `ffprobe`) in `config.toml` to
its path; `"auto"` (the default) uses the bundled build.

**Computer:** Windows 10/11 or Linux. An NVIDIA GPU with 8 GB+ VRAM makes indexing fast; it only
needs a current [NVIDIA driver](https://www.nvidia.com/en-us/drivers/) (the 580 series or newer
for the CUDA 13 build of PyTorch used here), no separate CUDA install. Without a GPU everything
runs on the CPU, slower.

## Quick Start

Run the launcher script to install dependencies, build the web UI, and start the server at `http://127.0.0.1:8765`:

```powershell
# Windows (Command Prompt / PowerShell)
.\start.bat
```

```bash
# Git Bash / Linux / macOS
./start.sh
```

On first launch, add one or more audio folders in the web UI (or via the **Folders** dialog) to start background indexing.

### Manual Setup & CLI Usage

```powershell
# 1. Install Python dependencies (includes CUDA PyTorch)
uv sync --extra dev

# 2. Create local configuration
Copy-Item config.example.toml config.toml

# 3. Index one or more sound library folders from the CLI
uv run featherfoley index "D:/SFX"

# 4. Search from the CLI (JSON when piped; --json / --no-json to choose)
uv run featherfoley search "slow wooden floor creak, large empty house" -k 20
uv run featherfoley search "metallic clang dur:0.5-4 -voice" -q "door slam" --mode hybrid
uv run featherfoley similar <file_id-or-path>
uv run featherfoley detail <file_id-or-path>
# With `featherfoley serve` running, read commands answer from it (its model loads per `[model]`
# in config.toml); --in-process skips it, --server requires it. Restart `serve` after updating the
# app: the CLI does not use a server from an older version.
# Windows PowerShell 5.1 with a UTF-8 $OutputEncoding adds a BOM when it pipes one program into
# another; featherfoley's own stdin ignores it, other programs may need utf-8-sig.

# Library: roots, indexing, favorites, tags, notes, paths, export
uv run featherfoley status                        # roots, background indexer, file counts
uv run featherfoley roots add "D:/SFX/Foley"      # indexed right away when `serve` runs
uv run featherfoley rescan --wait                 # background index run on the server
uv run featherfoley favorite <sound>... [--off]
uv run featherfoley tag <sound>... --add wind --remove draft
uv run featherfoley note <sound> "use for the cliff scene"
uv run featherfoley browse --favorites --user-tag wind
uv run featherfoley paths <sound>...
uv run featherfoley export <sound>... --to D:/Picks   # or --zip D:/picks.zip; never overwrites
# '-' reads sounds from stdin, one per line:
#   uv run featherfoley search wind | jq -r '.searches[].results[].file_id' | uv run featherfoley export - --to picks
# Effects chains (the Studio's modules) over files, folders or search results
uv run featherfoley fx modules                    # modules, parameters, chain file format (--json)
uv run featherfoley fx render chain.json <sound> -o out.flac --bit-depth 24
uv run featherfoley fx apply chain.json D:/SFX/Raw --to D:/SFX/Processed --suffix _clean
# Outputs written inside a library folder are indexed right away (--no-index to skip).
# While `serve` runs, library changes go through it (it is the library's one writer), and
# `index` is refused there: use `rescan`.

# 5. View library statistics
uv run featherfoley stats

# 6. Run evaluation harness
uv run featherfoley eval eval/queries.example.yaml -v hybrid -v audio_only -v keyword_only --show-misses

# 7. Build frontend and serve Web UI + HTTP API on http://127.0.0.1:8765
cd web
npm install
npm run build
cd ..
uv run featherfoley serve
```

### When the search model is in memory

Text searches and "find similar" use a search model that takes memory (VRAM on a GPU, RAM
otherwise) and a few seconds to load. `[model]` in `config.toml` decides when it is loaded:
`start_warm` loads it when the server starts, and `keep_warm_minutes` is how long it stays loaded
after its last use (-1, the default: until the server quits; 0: unload right after each search).
An unload gives its memory back to the system; the next search loads it again and the Library
shows that it is loading ([ADR 0024](docs/adr/0024-search-model-lifecycle.md)).

### Using the UI from another machine on your LAN

Run the server on the machine that holds the library, bound to all interfaces, and allow the port
through its firewall:

```powershell
uv run featherfoley serve --host 0.0.0.0
```

Open `http://<that-machine's-IP>:8765` (e.g. `http://192.168.1.10:8765`) from the other computer;
by machine name (`http://mypc.local:8765`) the app loads, but search and every other `POST` are
refused (DNS-rebinding protection). Everything that writes to the library (folder setup, saving
into it, favorites, tags, notes, "Reveal in Explorer") is done in the app on the host itself at
`http://localhost:8765`; remote browsers can search, play, find similar sounds, edit in the Studio
and download the result, and those host-only controls are hidden there. There is no authentication, so use this on a trusted network only
([ADR 0008](docs/adr/0008-lan-access-from-other-machines.md), [ADR 0023](docs/adr/0023-lan-clients-are-read-only.md)).

### Using it from an AI agent

On Windows, `start.bat` puts `featherfoley` on your user PATH (and moves the entry along when the
folder moves), so an agent can run it from any folder; open a new terminal or agent after the first
start. With no `--config`, the command uses this folder's `config.toml`, so it reaches the same
library and the running server ([ADR 0025](docs/adr/0025-cli-finds-the-app-it-belongs-to.md)).
`featherfoley --help` points an agent at the skill.

Install the agent skill, and the agent learns the CLI from it (task recipes plus a command
reference generated from your installed version). Install again after updating FeatherFoley.

```powershell
uv run featherfoley skill install claude   # or codex, cursor, gemini; --project, or --dir DIR
uv run featherfoley skill show             # print SKILL.md (--reference for the reference)
uv run featherfoley skill uninstall claude # remove it again (files you added there stay)
```

The full command reference is also in [docs/cli-reference.md](docs/cli-reference.md).

### Running the MCP Server

```powershell
# Stdio, for a local MCP client (Claude Desktop, Cursor, ...): the command its config launches
uv run featherfoley mcp

# Streamable HTTP; on a host other machines reach, only tools that change nothing are served
uv run featherfoley mcp --transport streamable-http --host 127.0.0.1 --port 8766
```

Every CLI command is a tool of the same name (`search`, `similar`, `browse`, `favorite`,
`fx_apply`, ...), with the same parameters, results and errors; `index` and `eval` stay CLI-only.
Searches and library changes go through a running `featherfoley serve` when there is one.
`rescan` takes `wait` to answer only when indexing has ended. Clients that show them also get two
resources (the effect modules, the library status) and prompts (find sounds, find a loop, process
sounds). Clients
set up for `serve --mcp` and the old tool names (`search_sounds`, `get_sound`, ...) need updating:
the command is now `featherfoley mcp`.

## Verification & Testing

```powershell
# Python lint, format, type check, and test suite
uv run --extra dev ruff check backend tests
uv run --extra dev black --check backend tests
uv run --extra dev mypy backend tests
uv run --extra dev pytest -v -p no:cacheprovider

# Frontend TypeScript check and production bundle build, then the e2e suite
cd web
npm run build
npm run test:e2e
```

## Troubleshooting

- **Model mismatch error on index/search:** FeatherFoley refuses to mix embeddings from different checkpoints in one database. Pass `--reindex` to `featherfoley index` (or click **Rebuild all** in the Folders modal) to rebuild the tables with the new model, or point `paths.data_dir` in `config.toml` to a new directory.
- **Browser cannot play high-bit-depth WAV / multichannel / AIFF files:** The `/api/audio/{file_id}` endpoint automatically detects non-browser-native formats and transcodes them on the fly to a cached 48 kHz 16-bit PCM WAV stream with full HTTP `Range` support.

## Project Structure

```
.github/workflows/  GitHub Actions CI (Python lint/type/test, web build and e2e on main & PRs)
backend/            Python package `featherfoley`
  fx/               Studio effects chain: modules, chain executor, stage cache, /api/fx routes
  cli.py            Typer CLI: index, search, similar, detail, stats, eval, serve
  commands.py       Shared command layer behind the CLI (and MCP): params, results, errors
  server_client.py  Runs CLI commands on a running local server when there is one
  config.py         Pydantic settings loaded from config.toml + persisted settings.json
  scan.py           Library walker, Windows long/unicode paths, manifest diffing
  ffmpeg.py         Which ffmpeg runs (bundled, or a configured override)
  decode.py         ffmpeg decoding, in-process probe (ffprobe optional)
  metadata.py       Container tags, BWF bext, iXML, and path/filename tokenizer
  features.py       Duration, integrated LUFS, peak dBFS, loop score, waveform peaks
  embed_common.py   Embedder protocol and deterministic 10s/5s windowing (no torch)
  embed.py          CLAP embedder, run in the model process
  model_host.py     Loads the search model on demand, unloads it when idle
  model_worker.py   The search model's own process
  indexer.py        Multi-worker CPU decode + GPU batch indexer with progressive commits
  store.py          LanceDB tables (files, chunks, user_data), browse pagination, and FTS/KNN queries
  search.py         Hybrid retrieval, inline query parser, RRF fusion, sort modes, similarity
  loop_search.py    Loop suggestions for the Studio's Loop page (period and length from the source)
  api.py            FastAPI HTTP server, background index manager, HTTP Range streaming, transcode cache
  mcp_server.py     MCP adapter: the commands as MCP tools (`featherfoley mcp`)
  eval/harness.py   Evaluation harness (Recall@10/50, MRR, nDCG@20, variant comparison)
web/                React + TypeScript + Vite + dyvoided.2 design system SPA
  src/components/   MiniWaveform, SpectrumMeter, DetailPanel, FolderTree, DsSelect/DsRange
  src/editor/       Studio: StudioView, EditorWaveform, SeamScope, the chain UI (chain/),
                    the backend client (audio/fxClient), loop / split DSP
  e2e/              Playwright tests against a mocked API (the Keyboard Contract)
tests/              Unit and integration test suite
docs/               Architecture, ADRs, roadmap, and git workflow
start.bat           Windows one-step install, build, and launch script
start.sh            Shell one-step install, build, and launch script
build_spec.md       Full system specification and acceptance criteria
AGENTS.md           Context and instructions for AI agents
PICKUP.md           Session handoff state
```

## Documentation

- [Build Specification](build_spec.md)
- [Architecture Overview](docs/architecture/overview.md)
- [Architecture Decisions](docs/adr/)
- [Roadmap](docs/ROADMAP.md)
- [Git Strategy](docs/git-strategy.md)

## Credits

FeatherFoley stands on a lot of good open source work: LAION's CLAP model for search, LanceDB,
PyTorch and Transformers, FFmpeg and libsndfile for audio in and out, FastAPI, React, Vite, Lucide
icons, and the Geist, Familjen Grotesk and JetBrains Mono fonts. Thank you to everyone behind them.
[Third-Party Notices](THIRD_PARTY_NOTICES.md) lists each one with its license.

## License

[MIT](LICENSE). Third-party parts keep their own licenses; see
[Third-Party Notices](THIRD_PARTY_NOTICES.md).
