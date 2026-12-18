# Architecture Overview

## What this is

FeatherFoley indexes local sound-effects libraries (30-100 GB of mixed audio formats and inconsistent metadata) so they can be searched offline by natural-language description, metadata keywords, acoustic filters, or reference audio similarity. It exposes search through a CLI, a FastAPI HTTP backend + React web UI, and an MCP server.

## Shape

```
+-------------------+      +-----------------------+      +------------------------+
|  Audio Library    | ---> |  Ingestion Pipeline   | ---> |  LanceDB (`./data`)    |
|  (WAV, FLAC, etc) |      |  - scan (manifest)    |      |  - files (meta + vec)  |
+-------------------+      |  - decode (ffmpeg)    |      |  - chunks (window vec) |
                           |  - metadata (BWF/tags)|      |  - user_data (fav/tag) |
                           |  - features (LUFS)    |      +------------------------+
                           |  - embed (CLAP GPU)   |                  |
                           +-----------------------+                  v
                                                          +------------------------+
                                                          |  Hybrid Search Engine  |
                                                          |  - KNN over chunks     |
                                                          |  - BM25 over files     |
                                                          |  - RRF (k=60) + filter |
                                                          +------------------------+
                                                             /        |         \
                                                            v         v          v
                                                       +-------+  +-------+  +-------+
                                                       |  CLI  |  |FastAPI|  |  MCP  |
                                                       +-------+  +-------+  +-------+
                                                                      |
                                                                      v
                                                                 +---------+
                                                                 | Web UI  |
                                                                 +---------+
```

## Key components

- **Scanner (`backend/scan.py`):** Walks configured library roots for supported extensions, diffs `(normalized_path, size_bytes, mtime_ns)` against the LanceDB `files` table, skips unchanged files, and marks deleted files as `status = missing`.
- **Decoder (`backend/decode.py`):** Runs a CPU worker pool (`cpu_count - 2`) probing files in-process (soundfile + tinytag; ffprobe only as an override) and spawning `ffmpeg` (bundled via imageio-ffmpeg, [ADR 0012](../adr/0012-bundled-ffmpeg.md)) subprocesses streaming 48 kHz, mono, `float32` PCM into a bounded queue feeding the GPU stage.
- **Metadata & Features (`backend/metadata.py`, `backend/features.py`):** Extracts container tags via the probe, parses WAV BWF `bext` and iXML chunks (through `backend/riff.py`), tokenizes filenames and folder names into `search_text`, and computes integrated LUFS, sample/true peak dBFS, and an experimental boundary `loop_score`.
- **Embedder (`backend/embed.py`):** Slices decoded audio into 10 s windows with a 5 s hop (capped at 120 chunks per file by dynamically widening the hop on long files; repeat-padded for files under 10 s). Runs `laion/larger_clap_general` on GPU under `torch.inference_mode()` (`fp16` by default) to produce L2-normalized 512-d chunk vectors and a mean-pooled `file_vec`.
- **Model host (`backend/model_host.py`, `backend/model_worker.py`):** The one owner of the search model per process ([ADR 0024](../adr/0024-search-model-lifecycle.md)). Callers borrow it (`host.use()`, or `host.lazy(store)` for jobs that may embed nothing); it loads on first borrow, unloads `[model] keep_warm_minutes` after its last use (-1: never; in `config.toml`), and never while borrowed. The model itself runs in a child process (`python -m featherfoley.model_worker`), so an unload ends that process and returns all of its memory; the app process never imports torch. Windowing and the embedder protocol live in `embed_common.py`; only the model process imports `embed.py`. `GET /api/model` reports its state; the web app polls it only while a search is slow, to show that the model is loading.
- **Store (`backend/store.py`):** Manages three LanceDB tables:
  - `files`: file manifest, acoustic features, `search_text` (FTS-indexed), `file_vec`, `embedding_model`, and `status`.
  - `chunks`: `(file_id, chunk_idx, start_s, end_s, vec)` for temporal localization inside long files.
  - `user_data`: `(file_id, favorite, user_tags, note)`, isolated so re-indexing never clobbers user annotations.
- **Search (`backend/search.py`):** Parses inline filters (`dur:`, `loop:`, `fmt:`, `tag:`, `fav:`, exclusions, phrases), embeds query text (with an LRU cache), runs KNN over `chunks` (grouped by `file_id` retaining max similarity and best `start_s`) and BM25 over `files.search_text` with pushed-down scalar filters, and merges results via Reciprocal Rank Fusion (`k = 60`). Each audio-scored hit also carries `match_level` (0 to 4) and `close_match`, graded from `clap_score` by the cutoffs in `[search]` (`text_match_steps`, `similar_match_steps`: text-to-audio and audio-to-audio similarity sit on different scales, so each has its own); the UI only draws them. Supports empty-query library browsing (`SfxStore.browse_file_ids`), `offset`/`limit` pagination with total counts (`search_page`), sort modes (`relevance`, `name_asc`, `name_desc`, `duration_asc`, `duration_desc`, `lufs_desc`, `lufs_asc`), `audio_only`, `keyword_only`, and file/chunk/upload similarity search.
- **HTTP API (`backend/api.py`) & Web UI (`web/`):** FastAPI app bound to `127.0.0.1:8765` by default (`--host 0.0.0.0` serves other LAN machines; everything that writes to the library or the host stays host-only and is hidden remotely, [ADR 0008](../adr/0008-lan-access-from-other-machines.md), [ADR 0023](../adr/0023-lan-clients-are-read-only.md); every request must name the server in `Host`, `backend/host_guard.py`, [ADR 0037](../adr/0037-requests-must-name-this-server.md)) serving search, similarity, metadata, waveform peaks, user annotations, single-file edited asset saving/indexing into a chosen library folder (`/api/library/save`) and output encoding to WAV/FLAC/MP3/Ogg/Opus via ffmpeg for every save and download (`/api/library/save`, `/api/transcode`; [ADR 0006](../adr/0006-studio-output-encoding-via-backend-ffmpeg.md)), the one place 16-bit outputs are dithered (`[output] dither`; [ADR 0026](../adr/0026-dither-every-16-bit-export-in-the-backend.md)), and where the source's bext/iXML metadata and a loop's `smpl` points are written into the output (`backend/export_metadata.py` on the shared chunk walker `backend/riff.py`; [ADR 0027](../adr/0027-carry-source-metadata-into-exports.md)), the Studio effects chain (`backend/fx/`, `/api/fx/*`: sources registered per Studio session and decoded by ffmpeg, chain renders with a stage cache, the module registry, and the region a render covers: `fx/region.py` resolves IN/OUT times and silence trimming for the Trim silence button and `fx render`/`fx apply --trim-silence`; [ADR 0011](../adr/0011-backend-effects-chain.md)), background library root indexing, native Windows folder picking, Windows Explorer reveal, and HTTP Range audio streaming (with on-the-fly ffmpeg transcoding + disk cache for browser-incompatible formats). The React + TypeScript + Vite SPA uses the `dyvoided.2` token/component system (`web/src/design-system/`), peak-bar `MiniWaveform` canvases (lazy-loaded via `IntersectionObserver`), a Web Audio 16-band FFT spectrum analyzer, infinite scroll, and Library and Studio as top-level tabs that keep their own state. The **Studio (`web/src/editor/`)** renders its edits through `/api/fx/render` (`audio/fxClient.ts`; the chain model is `chain/model.ts`) and has an edit page (trim markers with editable IN / OUT times on the waveform; under it a fixed-height panel with Edit and Create tabs; Edit: the effects chain (`web/src/editor/chain/`): a module list (add, reorder, bypass one module or the whole chain ([ADR 0021](../adr/0021-chain-bypass.md)), remove), cards built from the backend registry with `DsKnob` knobs and, for modules that declare presets, a Presets menu in the header (`chain/ModulePresets.tsx`, [ADR 0022](../adr/0022-module-presets.md)) (designed per module in `chain/cards/`, generated for the rest; the EQ's graph card and the dynamics modules' cards (Compressor, Gate, De-esser, Limiter, and the Clipper's, whose trace is the reduction of each hop's peak; shared parts in `chain/dynamics.ts` and `chain/cards/DynamicsParts.tsx`) are given the sound and playhead by the Studio, and the selected module's gain-reduction trace, which the backend measures from that module's input and output stages (`backend/fx/traces.py`, `/api/fx/trace`, the `fx_trace` command; [ADR 0029](../adr/0029-audio-logic-lives-on-the-backend.md)); the few formulas the browser keeps for live drag indicators each mirror a backend function, pinned by `web/e2e/live-parity.spec.ts` against `tests/fixtures/live_parity.json`, which `tests/test_live_parity.py` checks against the backend), on every card whose module has a Mix an edge strip with the Mix (one dry/wet stage the chain runner applies after the module) and the level change it makes (`chain/cards/MixStrip.tsx`, [ADR 0031](../adr/0031-module-mix-stage.md)), an Output strip with fader and meter, and undo/redo over the whole chain including the trim; the modules come from the backend registry (`backend/fx/modules.py`; the Clipper per [ADR 0010](../adr/0010-soft-clipper-before-level.md)), and those built on ffmpeg's audio filters from `backend/fx/ffmpeg_modules.py` through one runner, `ffmpeg_filter.py` ([ADR 0016](../adr/0016-ffmpeg-filter-modules.md))) and, made from its output, a Loop page (loop suggestions from the backend, `backend/loop_search.py` through `/api/fx/loop-candidates`, searched on the chain's output, [ADR 0030](../adr/0030-loop-search-on-the-backend.md); the loop itself baked by the backend, `backend/fx/loop.py` through `/api/fx/loop` and the `loop_find`/`loop_write` commands: marker and crossfade changes ask it for the layout, seam view, metrics and an overview of the baked crossfade (coalesced like Split), and the baked loop to play comes once the markers settle; [ADR 0029](../adr/0029-audio-logic-lives-on-the-backend.md)), a Variations page (round-robin takes, made by the backend generator `backend/fx/variations.py` through `/api/fx/variations` and the `variations_generate` command; [ADR 0029](../adr/0029-audio-logic-lives-on-the-backend.md); the take model, a hit and a body varied apart and spread evenly within the spec's ranges, is [ADR 0035](../adr/0035-variations-hit-and-tail-generator.md)) and a Split page (cut a long recording such as a dialogue session into pieces at its pauses, planned by the backend, `backend/fx/split.py` through `/api/fx/split` and the `split_plan`/`split_write` commands; a piece can be named by hand (the `names` setting, `PieceName` in `split.py`; a name stays on the piece holding its frame, is made a safe, unique filename by `piece_names` on `backend/filenames.py`, and is the file name and the one-file marker label); slider and cut drags ask it again, one request in flight and only the latest waiting (`audio/coalesce.ts`), and the e2e mock runs this same planner; [ADR 0029](../adr/0029-audio-logic-lives-on-the-backend.md)); each page saves or downloads its own output ([ADR 0007](../adr/0007-library-studio-tabs-and-studio-pages.md)), and several files download as one zip built in the browser ([ADR 0009](../adr/0009-split-page-and-zip-downloads.md)).
- **Command layer (`backend/commands.py`):** Each agent- and script-facing capability defined once: a pydantic params model, a result model, and a function run against a `CommandContext` (config, store, search engine, optional embedder; the model is borrowed from the engine's model host only when a command needs it). `run_command` turns every failure into a `CommandError` with a stable code, mapped to exit codes by `EXIT_CODES`. The CLI (`backend/cli.py`) is a thin renderer over it with the output contract of [ADR 0013](../adr/0013-cli-first-agent-interface.md); the MCP server already shares its compact hit and sound detail. A new capability is a new `@command` there, never logic in a front end. Commands registered with `server=True` can run on a running server: the CLI (and the MCP adapter, both through `backend/dispatch.py`) probes the loopback address of the configured host and port (`[::1]` for an IPv6 host) through `backend/server_client.py` (standard library only), checks via `/api/health` that the server holds the same database and model, and posts to `/api/commands/{name}` (local clients only); otherwise it runs them in-process. The web app changes the library (roots, rescan, favorites, tags, notes) through that same endpoint, so LAN clients cannot (ADR 0023), and its read routes for search, sound detail, library roots and similar search call the commands too (the search route pages through `search_page`, the same call the `search` command makes per query, with one blank-allowed query instead of a list): an `api.py` route never carries its own copy of a command's logic, only transport (uploads, streaming, the web's hit shape). Commands with `writes=True` change the library and follow a one-writer rule: through the server serving the library when one runs (its `SfxStore` write lock orders them with the background indexer and UI saves), in-process only when none does; the server passes them its `BackgroundIndexManager` as `ctx.indexer` (see ADR 0013, Resolved in CLI3). Only commands with `uses_model=True` need the server to run the CLI's model. The audio commands (`backend/commands_fx.py`, registered from `commands.py`) render effects chains in the calling process and leave indexing their outputs to the `index_files` write. The analysis commands (`backend/commands_analysis.py`, also registered from `commands.py`) measure a sound or a chain's output in the calling process and write nothing, so a read-only (remote) client may run them on library sounds; the measurements themselves are `backend/analysis.py`, the one implementation a Studio meter or spectral view would also read. `text_match` is the exception to the calling process: it needs the search model, so it is `server=True` and runs where search does, chain render included; a library sound scored whole reuses its indexed window vectors instead of embedding again. `picture` returns its PNG in the result (base64); the CLI writes it to a file and MCP sends it as image content (`IMAGE_RESULTS` in `mcp_server.py`), so it stays read-only for remote clients. `duplicates` (`backend/commands_library.py`) reads only the stored whole-file vectors through `SfxStore.file_vectors` and compares each sound with those of a similar length, so it decodes nothing and its cost follows how many sounds share a length rather than the library size squared. `tag`, `export` and `fx_apply` take a `select` (a `Selection`: a search or filters with a hard `limit`) in place of `sounds`; `select_sounds` in `commands.py` is the one place it is resolved, and `dispatch.run` resolves it first through the `select` command, on the server when one runs, so a search uses the server's model even for a command that runs in-process. `problems` lists the `error` and `missing` rows of the files table (`SfxStore.problem_files`) with their error text. Each Typer command declares the commands it runs with `_runs`; the agent skill (`backend/skill.py`) generates its reference from that, `COMMANDS` and the effects registry at install time, so a new command or option reaches agents without a doc edit; `docs/cli-reference.md` is the repository's copy, regenerated with `python -m featherfoley.skill docs/cli-reference.md`, and a test fails when it is stale. Keep the CLI's import path free of torch and LanceDB (heavy imports go inside command functions; shared vocabulary lives in `backend/search_types.py`), or the server path loses its point. With no `--config`, front ends that open the user's library find it with `config.find_config` (`FEATHERFOLEY_CONFIG`, then the checkout's own `config.toml`, `config.INSTALL_DIR`; never the working folder, [ADR 0036](../adr/0036-the-working-folder-never-configures-the-app.md)) and load it with `required=True`, so no config is a `not_found` error rather than an empty library in the working folder; `start.bat` keeps the checkout's `.venv\Scripts` on the user PATH through `scripts/ensure-path.ps1` ([ADR 0025](../adr/0025-cli-finds-the-app-it-belongs-to.md)).
- **MCP adapter (`backend/mcp_server.py`, `featherfoley mcp`):** Generated from `COMMANDS`, one tool per command (except the ones in `NOT_TOOLS`): the params model is the input schema, the result model the structured output, the docstring the description. Tools run through `backend/dispatch.py` exactly like the CLI (server first, the one-writer rule, indexing fx outputs), so a new `@command` is a new tool with no MCP code. A `CommandError` comes back as the CLI's error object with `isError` set; it is returned, not raised, because the SDK prefixes raised tool errors. Over HTTP the app's Host guard applies on every bind and browser requests are refused (`mcp_http_app`, ADR 0037); on a non-loopback host only tools that change nothing are served, and they read only the library (ADR 0023): the context's `library_only` refuses a sound that is not indexed and a chain given as a file path, and travels to the server with the command (`server_client.LIBRARY_ONLY_HEADER`). What the CLI does around a command becomes a tool option in `TOOL_OPTIONS` (`rescan`'s `wait`); resources and prompts are hand-written next to the generated tools.
- **Evaluation Harness (`backend/eval/`):** Runs benchmark query sets (`eval/queries.yaml`) with path/glob relevance judgments across config variants, outputting Recall@10, Recall@50, MRR, and nDCG@20 to `eval/runs/`.

## Data / control flow

1. **Indexing:** `featherfoley index` scans roots -> diffs manifest -> queues changed files -> CPU workers decode PCM + extract tags/features -> GPU batches 32 audio windows through CLAP -> commits to LanceDB every `[indexing] commit_every_files` files.
2. **Text Search:** Query string -> parse inline filters -> `embed_text` (LRU cached) -> parallel LanceDB chunk vector search + `files` BM25 FTS search with pre-filtering -> group chunks by `file_id` (keep max score + `start_s`) -> RRF merge -> join `user_data` -> return ranked hits.
3. **Auditioning:** UI renders results list -> user presses Space or clicks row -> browser requests `/api/audio/{file_id}` with HTTP `Range` starting at `best_offset_s` -> API streams native file or cached ffmpeg transcode.
4. **Editing a chain parameter:** the knob's value updates the document and every indicator drawn from it at once (threshold lines, curves); the backend render of the chain is requested only after the values have held still (`web/src/editor/liveParams.ts`, ADR 0017). Structural edits render immediately.

## Stack structure

```
featherfoley/
  backend/            Python package `featherfoley` (managed via uv, pyproject.toml)
    cli.py            Typer CLI: renders command results, output contract
    commands.py       Shared command layer (params, results, errors, registry)
    commands_fx.py    The audio commands (fx, variations, split, loop), registered from commands.py
    commands_analysis.py  The analysis commands (analyze, text_match, picture), registered from commands.py
    commands_library.py   Library hygiene commands (duplicates, problems), registered from commands.py
    analysis.py       Measurements of a sound: levels, loudness, spectrum, onsets, pitch
    picture.py        A sound drawn as a PNG (waveform over spectrogram) for agents
    server_client.py  CLI side of running a command on a local server
    dispatch.py       Where a command runs: the running server or this process
    skill.py          Agent skill install and its generated command reference
    agent_skill/      SKILL.md, the hand-written half of the agent skill
    search_types.py   Search vocabulary without heavy imports (modes, MAX_K)
    config.py         Config models loaded from config.toml; the library roots live in settings.json
    scan.py           Recursive walker + manifest diffing
    ffmpeg.py         Bundled ffmpeg / override resolver
    decode.py         ffmpeg decoding, in-process probe
    transcode.py      Output encoding for saves and downloads, with dither
    riff.py           RIFF/RF64 chunk reader and writer
    export_metadata.py Source metadata and loop points written into exports
    filenames.py      Safe file names for names a user types
    metadata.py       Container tags, BWF bext, iXML, path tokenizer
    features.py       LUFS, peak dBFS, loop score
    embed_common.py   Embedder protocol, deterministic windowing, vector helpers (no torch)
    embed.py          CLAP model wrapper (audio windows + text); loaded in the model process
    model_host.py     The model's owner: borrow, load, idle unload, settings
    model_worker.py   The model process and the app-side client for it
    store.py          LanceDB schema, batch upserts, FTS/vector queries
    search.py         Hybrid retrieval, RRF fusion, similarity search
    loop_search.py    Loop suggestions for the Studio's Loop page
    api.py            FastAPI endpoints, Range streaming, transcode cache
    host_guard.py     DNS-rebinding guard: which Host a request may name (API and MCP)
    mcp_server.py     MCP adapter: the commands as MCP tools
    fx/               Studio effects chain: modules (numpy and ffmpeg-filter), chain render + stage cache, /api/fx routes
    eval/             Evaluation runner and metrics
  web/                React + TypeScript + Vite + dyvoided.2 design system frontend
  .github/workflows/  GitHub Actions CI (backend + web checks on main, develop & PRs)
  start.bat           Windows one-step install, build, and launch script
  start.sh            Shell one-step install, build, and launch script
  eval/               queries.example.yaml and eval/runs/ outputs
  config.example.toml Reference configuration
```

## Constraints

- **100% local and offline:** No cloud APIs or external network calls after Hugging Face model weights are cached locally.
- **Hardware budget:** Must run comfortably on an 8 GB VRAM NVIDIA GPU (RTX 2080 Super class) without OOMs; decode queue and GPU batch size (default 32 in `fp16`) must remain bounded.
- **Deterministic window embeddings:** CLAP preprocessing must never randomly crop windows. Embedding the exact same 10 s window twice must yield identical vectors.
- **Model consistency:** Mixing embeddings from different checkpoints or dimensions in one LanceDB database is forbidden; `store.py` must verify `embedding_model` and `embedding_dim` on startup.
- **Windows filesystem realities:** Must handle Unicode paths, paths exceeding `MAX_PATH` (260 chars), and case-insensitive forward-slash path normalization.
- **Fault isolation during indexing:** Corrupt or undecodable audio files are recorded in `files` with `status = error` and the error message; they must never abort a multi-hour indexing run.

## Decisions

The reasoning behind specific choices lives in the [ADR log](../adr/). Start there before changing
anything structural.
