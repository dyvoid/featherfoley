# FeatherFoley

[![CI](https://github.com/dyvoid/featherfoley/actions/workflows/ci.yml/badge.svg)](https://github.com/dyvoid/featherfoley/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white)
![TypeScript](https://img.shields.io/badge/TypeScript-5.6-3178C6?logo=typescript&logoColor=white)
![CUDA](https://img.shields.io/badge/CUDA-fp16%20CLAP-76B900?logo=nvidia&logoColor=white)
![LanceDB](https://img.shields.io/badge/LanceDB-Hybrid%20RRF-6E56CF)
![MCP](https://img.shields.io/badge/MCP-stdio%20%7C%20HTTP-000000)

FeatherFoley is a search engine and sound editor for large audio collections. Point it at your
folders, type what you're looking for in plain words ("slow wooden floor creak in a big empty
house") and it lists the sounds that match, even when the files have no useful names or tags. You can
then trim a sound, run it through a fully featured effects chain, make it loop, or make several
variations of it, and save the result back into your library.

<p align="center">
  <img src="docs/images/studio-demo.gif" alt="Searching for 'water dripping in a cave', opening a result in the Studio and shaping it with an EQ and a limiter while it plays" width="800">
</p>

You can use it yourself in the browser, and so can your AI agent: coding agents and AI assistants
get the same search and the same effects through a command-line tool and an MCP server, so they can
find and prepare sounds for you.

It is free and runs on your own computer. It works offline, needs no account and sends nothing
anywhere.

<table>
  <tr>
    <td><a href="docs/images/library-search.png"><img src="docs/images/library-search.png" alt="Library search with waveforms and the matching part of each sound highlighted"></a><br><sub>Search by description</sub></td>
    <td><a href="docs/images/studio-eq.png"><img src="docs/images/studio-eq.png" alt="Studio effects chain with an EQ, its live spectrum and draggable bands"></a><br><sub>Fully featured FX chain</sub></td>
    <td><a href="docs/images/studio-loop.png"><img src="docs/images/studio-loop.png" alt="Loop page with a long crossfade over the loop seam"></a><br><sub>Seamless loops</sub></td>
  </tr>
  <tr>
    <td><a href="docs/images/studio-variations.png"><img src="docs/images/studio-variations.png" alt="Variations page with six round-robin takes"></a><br><sub>Round-robin variations</sub></td>
    <td><a href="docs/images/studio-split.png"><img src="docs/images/studio-split.png" alt="Split page cutting a long recording into pieces at its pauses"></a><br><sub>Split at pauses</sub></td>
    <td><a href="docs/images/studio-save.png"><img src="docs/images/studio-save.png" alt="Download dialog on the Split page with output format, sample rate, file list and contents expanded"></a><br><sub>Full control over the output</sub></td>
  </tr>
</table>

## What it does

- **Search by description.** Describe a sound in words. File names, folders and the metadata in
  your files are searched too.
- **Find similar sounds.** Pick a sound, or drop in any audio file, and get the closest matches
  from your library.
- **Listen from the keyboard.** Step through results and play them without touching the mouse.
- **Edit in the Studio.** Trim, then add effects for level, tone, dynamics and pitch. Edits don't
  change your original file.
- **Loops, variations, splitting.** Make a seamless loop, generate a set of variations of one
  sound, or cut a long recording into pieces at its pauses.
- **Favorites, tags and notes** for the sounds you keep coming back to.
- **For AI agents too.** Agents can search your library, find similar sounds, run effects chains
  and save results, the same things you do in the app. See [Use it with an AI agent](#use-it-with-an-ai-agent).
- **Other computers.** Open it in a browser from another machine on your home network.

For anyone with a large collection of sound files: game audio developers, sound designers and
video editors, for example.

## Getting started

You need a Windows 10/11 or Linux computer and two free tools:

1. [**uv**](https://docs.astral.sh/uv/getting-started/installation/) (on Windows:
   `winget install --id=astral-sh.uv -e`)
2. [**Node.js**](https://nodejs.org/en/download) 20 or newer

Then download this repository and double-click `start.bat` (Windows) or run `./start.sh` (Linux).
The first start sets up everything else and opens at `http://127.0.0.1:8765`. Add your sound
folders there; you can search as soon as the first sounds are in. Every later start checks the
folders for new, changed and removed files in the background; the sounds of a folder that is
offline stay in the library.

An NVIDIA graphics card makes the first scan of a big library much faster, but it is not required.

## Use it with an AI agent

FeatherFoley comes with a command-line tool and an MCP server, so an agent can search your
library, find similar sounds and run sounds through an effects chain for you.

- **Coding agents** (Claude Code, Codex, Cursor, Gemini): run
  `uv run featherfoley skill install claude` (or `codex`, `cursor`, `gemini`) once, and the agent
  knows how to use it.
- **MCP clients**: point the client at `uv run featherfoley mcp`.

Details are in [For developers](#for-developers) below.

## Use it from another computer

Start it with `uv run featherfoley serve --host 0.0.0.0` on the computer that holds your sounds,
then open `http://<that computer's IP>:8765` on the other one. Other computers can search, play,
edit and download; changes to the library itself stay on the host. There is no login, so only do
this on a network you trust.

---

## For developers

### How it works

- **Search** combines two rankings with Reciprocal Rank Fusion: audio-text embeddings from LAION's
  CLAP model (`laion/larger_clap_general`, 512-d, over 10 s windows with a 5 s hop) and BM25
  full-text search over file names, folder paths, container tags, BWF `bext` and iXML. Both live in
  LanceDB. "Find similar" is a nearest-neighbour search over the same audio vectors.
- **Indexing** runs in the background: multi-worker CPU decoding, batched GPU embedding (fp16 on
  CUDA, CPU fallback) and progressive commits, so search unlocks after the first batch.
- **The Studio** is a React + TypeScript web app on the dyvoided.2 design system. Edits are
  rendered by an effects chain on the Python backend ([ADR 0011](docs/adr/0011-backend-effects-chain.md));
  the browser plays, displays and sends parameters. Audio decoding and several effect modules use a
  bundled FFmpeg build.
- **CLI and MCP** share one command layer ([ADR 0013](docs/adr/0013-cli-first-agent-interface.md)),
  so every command has the same parameters, results and errors in both.

The [Architecture Overview](docs/architecture/overview.md) has the full picture.

### Requirements in detail

The launcher installs Python (3.12, pinned in `.python-version`), all Python and web dependencies,
PyTorch with its own CUDA libraries, and FFmpeg (a build ships with the Python packages). To use
your own ffmpeg instead, set `[paths] ffmpeg` (and optionally `ffprobe`) in `config.toml`; `"auto"`
(the default) uses the bundled build.

A GPU needs only a current [NVIDIA driver](https://www.nvidia.com/en-us/drivers/) (the 580 series
or newer for the CUDA 13 build of PyTorch used here), no separate CUDA install. Baseline hardware is
8 GB VRAM; without a GPU everything runs on the CPU, slower.

Indexed formats: WAV, FLAC, AIFF, MP3, Ogg Vorbis, Opus, M4A/AAC and WMA (`[library] extensions`
in `config.toml`). Output formats: WAV, FLAC, MP3, Ogg Vorbis and Opus.

### Manual setup and CLI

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
uv run featherfoley fx save chain.json "Radio voice"  # the Studio's Load chain lists it
uv run featherfoley fx chains                     # saved chains; a name works wherever chain.json does
# Outputs written inside a library folder are indexed right away (--no-index to skip).
# While `serve` runs, library changes go through it (it is the library's one writer), and
# `index` is refused there: use `rescan`.

# 5. View library statistics
uv run featherfoley stats

# 6. Run evaluation harness
uv run featherfoley eval eval/queries.example.yaml -v hybrid -v audio_only -v keyword_only --show-misses

# 7. Build frontend and serve Web UI + HTTP API on http://127.0.0.1:8765
cd web
npm ci
npm run build
cd ..
uv run featherfoley serve
```

The search box takes inline filters (`dur:0-2`, `loop:true`, `fmt:wav`, `tag:impact`, `fav:true`,
`"exact phrase"`, `-exclude`); the full command reference is in
[docs/cli-reference.md](docs/cli-reference.md).

### When the search model is in memory

Text searches and "find similar" use a search model that takes memory (VRAM on a GPU, RAM
otherwise) and a few seconds to load. `[model]` in `config.toml` decides when it is loaded:
`start_warm` loads it when the server starts, and `keep_warm_minutes` is how long it stays loaded
after its last use (-1, the default: until the server quits; 0: unload right after each search).
An unload gives its memory back to the system; the next search loads it again and the Library
shows that it is loading ([ADR 0024](docs/adr/0024-search-model-lifecycle.md)).

### LAN access in detail

Bind to all interfaces with `serve --host 0.0.0.0` and allow the port through the host's firewall.
Open the app by IP address: by the machine's own name (`http://mypc.local:8765`) the app loads,
but search and every other `POST` are refused, and any other name is refused outright
(DNS-rebinding protection, [ADR 0037](docs/adr/0037-requests-must-name-this-server.md)). Everything that writes to the
library (folder setup, saving into it, favorites, tags, notes, "Show in Explorer") is done on
the host at `http://localhost:8765`; those controls are hidden in remote browsers. There is no
authentication ([ADR 0008](docs/adr/0008-lan-access-from-other-machines.md),
[ADR 0023](docs/adr/0023-lan-clients-are-read-only.md)).

### Agent skill and PATH

On Windows, `start.bat` puts `featherfoley` on your user PATH (and moves the entry along when the
folder moves), so an agent can run it from any folder; open a new terminal or agent after the first
start. With no `--config` and no `FEATHERFOLEY_CONFIG`, the command uses the FeatherFoley folder's `config.toml`
(never one in the folder it runs from, [ADR 0036](docs/adr/0036-the-working-folder-never-configures-the-app.md)),
so it reaches the same library and the running server ([ADR 0025](docs/adr/0025-cli-finds-the-app-it-belongs-to.md)).
`featherfoley --help` points an agent at the skill.

The skill holds task recipes plus a command reference generated from your installed version.
Install it again after updating FeatherFoley.

```powershell
uv run featherfoley skill install claude   # or codex, cursor, gemini; --project, or --dir DIR
uv run featherfoley skill show             # print SKILL.md (--reference for the reference)
uv run featherfoley skill uninstall claude # remove it again (files you added there stay)
```

### MCP server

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
sounds).

### Verification and testing

The checks CI runs, with its own commands: lint, format and type checks for Python and the web UI,
the production build, and with `-Full` the pytest and e2e suites. `scripts/check.sh` is the same
for sh.

```powershell
powershell -File scripts\check.ps1
powershell -File scripts\check.ps1 -Full
```

### Troubleshooting

- **Model mismatch error on index/search:** FeatherFoley refuses to mix embeddings from different checkpoints in one database. Pass `--reindex` to `featherfoley index` (or click **Rebuild all** in the Folders modal) to rebuild the tables with the new model, or point `paths.data_dir` in `config.toml` to a new directory.
- **Browser cannot play high-bit-depth WAV / multichannel / AIFF files:** The `/api/audio/{file_id}` endpoint automatically detects non-browser-native formats and transcodes them on the fly to a cached 48 kHz 16-bit PCM WAV stream with full HTTP `Range` support.

### Project structure

```
.github/workflows/  GitHub Actions CI (Python lint/type/test, web build and e2e on main, develop & PRs)
backend/            Python package `featherfoley`
  fx/               Studio effects chain: modules, chain executor, stage cache, /api/fx routes
  cli.py            Typer CLI: renders the commands' results, plus serve and mcp
  commands.py       Shared command layer behind the CLI (and MCP): params, results, errors
  commands_fx.py    The audio commands: fx, variations, split and loop
  commands_analysis.py  The analysis commands: analyze, hits, text_match and picture
  commands_library.py   Library hygiene commands: duplicates and problems
  analysis.py       Measurements of a sound (levels, loudness, spectrum, onsets, envelope, pitch)
  hits.py           The hit finder: where each hit in a take starts and ends
  picture.py        A sound drawn as a PNG for agents (waveform over spectrogram)
  dispatch.py       Runs a command on the running server, or in this process
  server_client.py  The CLI's side of running a command on a local server
  skill.py          Agent skill install and its generated command reference
  agent_skill/      SKILL.md, the hand-written half of the agent skill
  search_types.py   Search vocabulary without heavy imports
  config.py         Config models loaded from config.toml; the library roots live in settings.json
  scan.py           Library walker, Windows long/unicode paths, manifest diffing
  ffmpeg.py         Which ffmpeg runs (bundled, or a configured override)
  decode.py         ffmpeg decoding, in-process probe (ffprobe optional)
  transcode.py      Output encoding for saves and downloads, with dither
  riff.py           RIFF/RF64 chunk reader and writer
  export_metadata.py  Source metadata and loop points written into exports
  filenames.py      Safe file names for names a user types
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
  host_guard.py     Which Host names a request may use (DNS-rebinding guard, API and MCP)
  version.py        The installed package's version
  mcp_server.py     MCP adapter: the commands as MCP tools (`featherfoley mcp`)
  eval/harness.py   Evaluation harness (Recall@10/50, MRR, nDCG@20, variant comparison)
web/                React + TypeScript + Vite + dyvoided.2 design system SPA
  src/components/   MiniWaveform, SpectrumMeter, DetailPanel, FolderTree, DsSelect, DsRange, DsKnob
  src/editor/       Studio: StudioView, EditorWaveform, SeamScope, the chain UI (chain/),
                    the backend client (audio/fxClient)
  e2e/              Playwright tests against a mocked API (the Keyboard Contract)
tests/              Unit and integration test suite
docs/               Architecture, ADRs, roadmap, and git workflow
start.bat           Windows one-step install, build, and launch script
start.sh            Shell one-step install, build, and launch script
AGENTS.md           Context and instructions for AI agents
PICKUP.md           Session handoff state
```

### Documentation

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
