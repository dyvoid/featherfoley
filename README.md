# sfx-search

[![CI](https://github.com/dyvoid/sfx-search/actions/workflows/ci.yml/badge.svg)](https://github.com/dyvoid/sfx-search/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white)
![TypeScript](https://img.shields.io/badge/TypeScript-5.6-3178C6?logo=typescript&logoColor=white)
![CUDA](https://img.shields.io/badge/CUDA-fp16%20CLAP-76B900?logo=nvidia&logoColor=white)
![LanceDB](https://img.shields.io/badge/LanceDB-Hybrid%20RRF-6E56CF)
![MCP](https://img.shields.io/badge/MCP-stdio%20%7C%20HTTP-000000)

A local, offline search engine for large personal sound-effects libraries (30–100 GB+) using natural-language descriptions (`laion/larger_clap_general` audio-text embeddings), hybrid keyword ranking (BM25 + Reciprocal Rank Fusion), and audio similarity — plus an in-browser sound-design studio for trimming, EQ, seamless looping, and round-robin variation generation, with an MCP server.

## Features

- **Hybrid Audio + Lexical Retrieval:** Combines 512-d CLAP embeddings over 10s/5s overlapping audio windows with native LanceDB BM25 full-text search over filenames, folder hierarchies, container tags, BWF `bext`, and iXML metadata via Reciprocal Rank Fusion (`k = 60`).
- **Inline Query Syntax & Hard Filters:** Filter inline (`dur:0-2`, `loop:true`, `fmt:wav`, `tag:impact`, `fav:true`, `"exact phrase"`, `-exclusion` of words starting with the term) or via the collapsible filter drawer (duration range, integrated LUFS range, format, loopable only, tag, favorites).
- **Scale-Ready Browsing & Infinite Scroll:** Browse empty queries or filtered views across 10k–100k+ file libraries with `offset`/`limit` pagination, sort modes (`Relevance`, `Name A–Z`, `Name Z–A`, `Shortest first`, `Longest first`, `Loudest first`, `Quietest first`), automatic infinite scroll, and viewport-lazy waveform rendering.
- **Studio Auditioning Workspace:**
  - Continuous anti-aliased mirror-envelope mini-waveforms with pointer-drag scrubbing, best-window highlights on long files, and a real-time 16-band Web Audio FFT spectrum & peak-hold meter.
  - Instant HTTP `Range` (`206 Partial Content`) playback starting at the best-matching 10s window offset, with on-the-fly `ffmpeg` WAV transcoding and disk caching for non-browser-native formats (AIFF, multichannel, 32-bit float).
  - Keyboard-first workflow (<kbd>↑</kbd>/<kbd>↓</kbd> navigate, <kbd>Space</kbd> play/pause, <kbd>R</kbd> reveal in Explorer, <kbd>F</kbd> toggle favorite, <kbd>Enter</kbd> toggle inspector, <kbd>/</kbd> focus search, <kbd>E</kbd> edit in Studio) and drag-and-drop reference audio matching.
- **Studio (non-destructive, in-browser DSP):** Library and Studio are tabs (<kbd>Alt</kbd>+<kbd>1</kbd> / <kbd>Alt</kbd>+<kbd>2</kbd>) that each keep their state. Send a result to the Studio with **Edit in Studio** (<kbd>E</kbd>), or open or drop any audio file there, to work on a decoded copy through a real-time processing chain:
  - **Edit page** — **Trim & Gain** (draggable IN/OUT crop handles, boundary fades, a soft clipper that shaves stray peaks before normalizing (4x oversampled, or a fast draft mode for quick edits), with the clipped part shown on the waveform, gain, normalize) and **Tone & EQ** (biquad EQ chain with a live frequency-response graph). Edits apply live; each module has a Reset.
  - **Loop** (<kbd>3</kbd>, opens over the edit page) — loop-point editor on the edited sound with zoom-to-seam, zero-crossing snapping, adjustable crossfade, an automatic loop-candidate finder in a Web Worker, and a seam oscilloscope with continuity metrics.
  - **Variations** (<kbd>4</kbd>, opens over the edit page) — round-robin takes from the edited sound with pitch/volume modulation curves in Foley or Melodic mode; audition, re-roll and select takes.
  - **Split** (<kbd>5</kbd>, opens over the edit page) — cut a long recording (e.g. a dialogue session) into pieces at its pauses: threshold, minimum pause, padding and minimum piece length, with every cut shown on the waveform; click a cut (or <kbd>J</kbd>) to join pieces where a pause was inside a line, <kbd>P</kbd> plays one piece. Several files (pieces or takes) download as one zip by default.
  - Each page **saves to a library folder** (`/api/library/save`, indexed like any other file) or **downloads** its own output: the edit, the loop with its crossfade baked in, or the selected takes. **Replace source** turns a loop or take into the file being edited, with Undo.
- **First-Run Folder Setup & Live Background Indexing:** Add or remove library folders directly from the UI (with native Windows folder picker support); files are decoded and embedded in the background and search unlocks automatically as soon as the first batch commits.
- **MCP Server:** Exposes `search_sounds`, `batch_search`, `find_similar`, `get_sound`, and `library_stats` over `stdio` and `streamable-http`.

## Requirements

Three things to install. The launcher sets up everything else: Python, the Python and web
packages, and PyTorch with its own CUDA libraries.

| Install | What it is for | On Windows |
|---|---|---|
| [**uv**](https://docs.astral.sh/uv/getting-started/installation/) | Installs Python (3.12, pinned in `.python-version`) and the backend's packages | `winget install --id=astral-sh.uv -e` |
| [**Node.js**](https://nodejs.org/en/download) 20 or newer (LTS) | Builds the web UI; `npm` comes with it | The installer from the link |
| [**ffmpeg**](https://ffmpeg.org/download.html) | Decodes and encodes audio; `ffprobe` comes with it | `winget install --id Gyan.FFmpeg -e`, or a build from [gyan.dev](https://www.gyan.dev/ffmpeg/builds/) |

ffmpeg has to be on `PATH`, or set `[paths] ffmpeg` and `ffprobe` in `config.toml`. Open a new
terminal after installing, so the new commands are found.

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
uv run sfxsearch index "D:/SFX"

# 4. Search from the CLI
uv run sfxsearch search "slow wooden floor creak, large empty house" -k 20
uv run sfxsearch search "metallic clang dur:0.5-4 -voice" --mode hybrid
uv run sfxsearch similar <file_id-or-path>

# 5. View library statistics
uv run sfxsearch stats

# 6. Run evaluation harness
uv run sfxsearch eval eval/queries.example.yaml -v hybrid -v audio_only -v keyword_only --show-misses

# 7. Build frontend and serve Web UI + HTTP API on http://127.0.0.1:8765
cd web
npm install
npm run build
cd ..
uv run sfxsearch serve
```

### Using the UI from another machine on your LAN

Run the server on the machine that holds the library, bound to all interfaces, and allow the port
through its firewall:

```powershell
uv run sfxsearch serve --host 0.0.0.0
```

Open `http://<that-machine's-IP>:8765` (e.g. `http://192.168.1.10:8765`) from the other computer;
by machine name (`http://mypc.local:8765`) the app loads, but search, saving and favorites are
refused (DNS-rebinding protection). Set up library folders by using the app
on the host itself at `http://localhost:8765`; remote browsers can search, play, favorite, edit in
the Studio and save into existing library folders, but folder setup and "Reveal in Explorer" are
host-only and hidden there. There is no authentication, so use this on a trusted network only
([ADR 0008](docs/adr/0008-lan-access-from-other-machines.md)).

### Running the MCP Server

```powershell
# Stdio transport (for Claude Desktop / Windsurf / Devin / Cursor MCP clients)
uv run sfxsearch serve --mcp --mcp-transport stdio

# Streamable HTTP transport
uv run sfxsearch serve --mcp --mcp-transport streamable-http --host 127.0.0.1 --port 8766
```

## Verification & Testing

```powershell
# Python lint, format, type check, and test suite
uv run --extra dev ruff check backend tests
uv run --extra dev black --check backend tests
uv run --extra dev mypy backend tests
uv run --extra dev pytest -v -p no:cacheprovider

# Frontend TypeScript check and production bundle build
cd web
npm run build
```

## Troubleshooting

- **Model mismatch error on index/search:** `sfx-search` refuses to mix embeddings from different checkpoints in one database. Pass `--reindex` to `sfxsearch index` (or click **Rebuild all** in the Folders modal) to rebuild the tables with the new model, or point `paths.data_dir` in `config.toml` to a new directory.
- **Browser cannot play high-bit-depth WAV / multichannel / AIFF files:** The `/api/audio/{file_id}` endpoint automatically detects non-browser-native formats and transcodes them on the fly to a cached 48 kHz 16-bit PCM WAV stream with full HTTP `Range` support.

## Project Structure

```
.github/workflows/  GitHub Actions CI (Python lint/type/test + Web build on main & PRs)
backend/            Python package `sfxsearch`
  cli.py            Typer CLI: index, search, similar, serve, eval, stats
  config.py         Pydantic settings loaded from config.toml + persisted settings.json
  scan.py           Library walker, Windows long/unicode paths, manifest diffing
  decode.py         ffmpeg/ffprobe subprocess wrappers
  metadata.py       Container tags, BWF bext, iXML, and path/filename tokenizer
  features.py       Duration, integrated LUFS, peak dBFS, loop score, waveform peaks
  embed.py          Deterministic 10s/5s CLAP embedder + LRU query cache
  indexer.py        Multi-worker CPU decode + GPU batch indexer with progressive commits
  store.py          LanceDB tables (files, chunks, user_data), browse pagination, and FTS/KNN queries
  search.py         Hybrid retrieval, inline query parser, RRF fusion, sort modes, similarity
  api.py            FastAPI HTTP server, background index manager, HTTP Range streaming, transcode cache
  mcp_server.py     MCP server (search_sounds, batch_search, find_similar, get_sound, library_stats)
  eval/harness.py   Evaluation harness (Recall@10/50, MRR, nDCG@20, variant comparison)
web/                React + TypeScript + Vite + dyvoided.2 design system SPA
  src/components/   MiniWaveform, SpectrumMeter, DetailPanel, FolderTree, DsSelect/DsRange
  src/editor/       Studio: StudioView, EditorWaveform, SeamScope, in-browser DSP
                    (decode/dspChain/loopdsp/variations) + search Web Worker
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
