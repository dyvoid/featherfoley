# PICKUP

Where the last session left off. Update this when you stop, so the next session starts with context
instead of archaeology.

## Current focus

**Studio effects chain** (`claude/studio-edit-create-tabs-alnps2`, [ADR 0011](docs/adr/0011-backend-effects-chain.md)): the edit page becomes a backend-rendered, free-order effects chain with Edit/Create tabs, in milestones FX1-FX5 ([Roadmap](docs/ROADMAP.md)), each evaluated before the next. FX1 (backend engine) is done. FX2 (engine swap) is done and evaluated: the Studio renders through `/api/fx` (`web/src/editor/audio/fxClient.ts`, `fxChain.ts`), the client chain is gone (what the browser still needs is in `audio/eq.ts`, `shaper.ts`, `levels.ts`), and the e2e mock renders in `web/e2e/fxMock.ts`. Still open: LAN numbers from `web/scripts/fx-bench.js` to confirm the transfer format (float32 locally, scaled int16 from other machines for now). Known, pre-existing: the 4x-oversampled soft clip overshoots its threshold by up to ~2 dB on full-band material; in this cloud container L1 and S5 fail on the commit before FX2 as well and still do (T4/T5 failed too: the old trim number field kept focus after `fill`; fixed with the IN/OUT fields), and S15, L4, P7 pills and the loop-candidate test are flaky under full-suite load. FX3 (layout shell) is done. FX4 is split: FX4a (chain model and UI), FX4c (designed module cards: `web/src/editor/chain/cards/`) and FX4b (module view: `stop_after` stage renders, the selected module's output with its input drawn faintly behind it, exact overlays) are in review. Next: FX5 (new effects; any new dependency needs sign-off first). Save / load chains is a roadmap item, outside the FX milestones. Research for bundling ffmpeg is done: [ADR 0012](docs/adr/0012-bundled-ffmpeg.md) (Proposed) recommends imageio-ffmpeg + tinytag; waiting for the user's sign-off before any dependency change.

**Split page + zip downloads** (`claude/festive-volta-1ifn9z`, [ADR 0009](docs/adr/0009-split-page-and-zip-downloads.md)): Studio page `5` cuts a long recording into pieces at pauses; multi-file downloads (Split, Variations) default to one zip. Then the **soft clipper** in Trim & Gain ([ADR 0010](docs/adr/0010-soft-clipper-before-level.md)). Open: a Limiter mode behind the same control; moving the clip render to a Worker (sustained clipping of long files is slow).

**Review pass** (`fix/review-pass`, merged into `main`): backend fixes with
regression tests (full-scale peaks shown as -120 dB, filtered semantic search coming back empty on
big libraries, `-term` exclusions hitting substrings, nested library folders losing files on
removal, BM25 scores relying on a deprecated Lance projection), plus cleanup in `indexer.py` and
`store.py`. Findings left alone are in `docs/review-decisions.md`.

The **Library/Studio redesign** (tabs, edit / Loop / Variations pages, Save to Library into a
chosen folder, Replace source with Undo; [ADR 0007](docs/adr/0007-library-studio-tabs-and-studio-pages.md))
is on `main`.

Earlier: All milestones (**M1, M2, M3, M4**), the integrated **Edit Mode / Audio Studio & Seamless Loop Workstation** (`task/audio-editor-loop-module`), UI/UX refinements, large-library infinite scroll + sorting, launcher scripts (`start.bat`, `start.sh`), and GitHub Actions CI (`.github/workflows/ci.yml`) are implemented, tested, and verified.

## State

- **Done:**
  - **M1 (Indexer + CLI):** Implemented `config.py` (with persistent `data/settings.json` roots), `scan.py`, `decode.py`, `metadata.py` (container tags + WAV BWF `bext` + `iXML` + path/camelCase tokenizer), `features.py` (duration, LUFS via `pyloudnorm`, peak dBFS, spectral/boundary `loop_score`, waveform peaks), `embed.py` (deterministic 10s/5s `laion/larger_clap_general` windowing + LRU query cache), `indexer.py` (threaded ffmpeg decode pool + GPU batching + progressive first-file commit), `store.py` (LanceDB `files`, `chunks`, `user_data` + native BM25 FTS + `browse_file_ids` pagination), `search.py` (hybrid RRF, inline filter syntax, `search_page` offset/limit pagination, sort modes, file/chunk/upload similarity), and `cli.py`.
  - **Section 12 Verifications:**
    - `laion/larger_clap_general` preprocessor verified at 48 kHz, 10 s (`480,000` samples), `repeatpad`. Slicing windows to <=10 s guarantees zero random cropping and bit-exact determinism.
    - `fp16` vs `fp32` cosine similarity verified at `> 0.999` for both audio windows and text queries.
    - Indexed 72 local sample audio files in 8.51s (**508 files/min**, **22.4 audio-hours/hour**, **478 MB peak GPU VRAM**).
  - **M2 (Evaluation Harness):** Implemented `backend/eval/harness.py` and `eval/queries.example.yaml` (24 queries). Benchmarked `hybrid` (`Recall@10 = 0.9097`, `Recall@50 = 1.0000`, `MRR = 0.8705`), `audio_only`, `keyword_only`, `vec_heavy`, and `kw_heavy`.
  - **M3 (FastAPI + Studio Web UI):** Implemented `backend/api.py` (all search/similarity/library/streaming endpoints, background indexing manager, native Windows folder picker, HTTP `Range` 206 streaming, automatic `ffmpeg` WAV transcoding cache) and `web/` using the `dyvoided.2` design system:
    - Two-tier studio header with a full-width hero search command bar, inline syntax operator pills, search mode selector, sort selector (`Relevance`, `Name A–Z`, `Name Z–A`, `Shortest first`, `Longest first`, `Loudest first`, `Quietest first`), and live 16-band Web Audio FFT spectrum meter.
    - Decluttered result rows with continuous mirror-envelope `MiniWaveform` (viewport-lazy peak loading + pointer-drag scrubbing), per-row Reveal in Explorer (`R`), Find Similar, and Favorite (`F`) actions, and `IntersectionObserver` infinite scroll across large libraries.
  - **M4 (MCP Server):** Implemented `backend/mcp_server.py` (`search_sounds`, `batch_search`, `find_similar`, `get_sound`, `library_stats`) supporting `stdio` and `streamable-http`.
  - **Audio Studio & Seamless Loop Editor (`web/src/editor/`, `POST /api/files/{file_id}/save-edited`):**
    - Dedicated **Edit Studio** mode (`E` shortcut, row action, Inspector action, or top bar button) with modular non-destructive DSP rack (`Seamless Loop`, `Trim & Gain`, `Tone & EQ`, `Variations`).
    - Incorporates two-stage Web Worker automatic loop-point detection (`findLoopPairs` and `findLoopPoints`), sample-accurate crossfade baking (`auto`, `pre`, `post`, `head` with `equal-power`, `cosine`, `linear` curves), zero-crossing snapping, a real-time **Seam Continuity Scope**, a 3-band parametric EQ + HPF/LPF with live frequency response curve, a Telescope-style **Variations & Round-Robin Generator** (Foley/Melodic mode, multi-point Catmull-Rom pitch/volume modulation splines, formant preservation, random 3-band EQ, motion fades, time-stretch, humanize, take liking, and batch library save) and one-click **Save to Library** with instant single-file CLAP indexing.
  - **CI & Launchers:** Added `start.bat`, `start.sh`, and `.github/workflows/ci.yml` running backend (`ruff`, `black --check`, `mypy`, `pytest`), frontend (`npm run build`) and web e2e (Playwright) checks on pushes and PRs to `main`.

## Next

1. Run `.\start.bat` (or `./start.sh`) to launch the app on `http://127.0.0.1:8765`.
2. Add your sound library folders via the UI **Folders** dialog and audition/search as files index in the background.

## Open questions

- None.

---
*Last updated: 2026-11-30*
