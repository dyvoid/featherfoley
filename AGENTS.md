# AGENTS.md

This file is the primary context source for AI agents working in this repository. Read it before
doing anything else, and follow the instructions here. For deeper context on a specific topic,
follow the links in the index at the bottom.

This is the one place that governs how AI agents behave in this repo. The linked docs carry context
and decisions; they deliberately avoid AI-specific instructions so there's no second source of truth.

**Before doing any git work** (commits, branches, merges) **read [Git Strategy](docs/git-strategy.md)
in full.** Do not commit, branch, or merge based on assumption or partial recollection of the rules.

---

## Project Overview

`sfx-search` is a local, offline tool for searching a large personal sound-effects library (30-100 GB, mixed formats, mixed metadata quality) by natural-language text description and by audio similarity. It provides a CLI, a FastAPI backend, a React/Vite web UI for fast auditioning plus an in-browser sound-design studio in its own tab (an edit page with a free-order effects chain (module list, knob cards, Output fader, undo/redo), plus Loop, Variations round-robin and Split-at-pauses pages; the edit modules render on the backend, the pages work on the result in the browser, with bake/download (several files as one zip) and save-back-into-library), an MCP server for LLM clients, and an evaluation harness for measuring retrieval quality. It is currently an early prototype targeting a local Windows workstation with an 8 GB VRAM NVIDIA GPU (RTX 2080 Super class); ffmpeg comes with the Python environment.

---

## Architecture

The system runs locally in two main parts: a Python backend (`sfxsearch`) and a React/TypeScript web frontend (`web/`). The indexer walks configured audio roots, decodes files to 48 kHz mono float32 PCM via `ffmpeg` worker pools, extracts container/BWF/iXML tags and acoustic features (LUFS, peak, loop score), embeds 10s/5s overlapping audio windows with a CLAP model (`laion/larger_clap_general`), and stores records in LanceDB (`files`, `chunks`, and `user_data` tables). Search runs a hybrid pipeline combining KNN over chunk vectors and BM25 full-text search over normalized metadata via Reciprocal Rank Fusion (RRF), exposed through the CLI, FastAPI HTTP endpoints, and an MCP server. The web app's Studio (`web/src/editor/`) registers its source with the backend effects chain (`backend/fx/`, `/api/fx/*`: modules rendered over the trimmed region with a stage cache, [ADR 0011](docs/adr/0011-backend-effects-chain.md)) and renders every edit there; the browser keeps display, playback and the generators (loop crossfade, pitch/volume take variations, an auto loop-candidate finder in a Web Worker); Library and Studio are top-level tabs that keep their own state, and the Studio's edit page feeds separate Loop, Variations and Split pages; only the final bounce touches the backend via `POST /api/library/save`, or `POST /api/transcode` for a non-WAV download, both encoding with `ffmpeg`.

See [Architecture Overview](docs/architecture/overview.md) for the full picture, [the Build Spec](build_spec.md) for detailed component requirements, and [the ADR log](docs/adr/) for the reasoning behind specific decisions.

---

## AI Instructions

### You can do these freely
- Write, edit, and refactor code that follows the patterns already in the codebase
- Create new files consistent with existing conventions
- Update documentation to match code changes
- Add tests for new or existing functionality

### These need human review before they land
- `.gitignore` and `.gitattributes`
- Authentication, authorization, or anything touching secrets
- Dependency changes (lockfiles, package manifests)
- Refactors that cut across multiple modules
- CI/CD configuration

### Do not do these
- Commit directly to `main`, except the two cases in [Git Strategy](docs/git-strategy.md#branch-protection)
  (non-functional changes, or explicit user sign-off for this change)
- Delete or rename files without being asked
- Change architecture without recording an ADR in `docs/adr/`
- Add third-party dependencies outside the build spec without explicit instruction

---

## Conventions

### Branching
Short-lived branches only: `task/`, `fix/`, `experiment/`. Details in [Git Strategy](docs/git-strategy.md).

### Commits
One commit per task or prompt session. [Conventional Commits](https://www.conventionalcommits.org).
Put AI context in the body, not the subject:

```
feat(scope): short imperative summary

ai-assisted: <model>
```

### Python (`backend/`) specifics
- **Runtime & dependency manager:** Python managed with `uv`: 3.12 pinned in `.python-version` (what CI tests; uv installs it), `requires-python >= 3.11` (`tomllib`). Commit `uv.lock`; never commit `.venv/`. Agents must not switch package managers or Python versions without being asked.
- **Core stack:** FastAPI, Uvicorn, PyTorch (CUDA build), `transformers`, LanceDB, `numpy`, `soundfile` / `ffmpeg` pipes (ffmpeg bundled via `imageio-ffmpeg`, probing via `tinytag`; [ADR 0012](docs/adr/0012-bundled-ffmpeg.md)), `pydantic`, `typer`, `pyyaml`, official Python MCP SDK.
- **Lint/format/type-check:** `ruff` + `black` + `mypy`. Run these before considering Python changes done.
- **Type hints:** Required on every function, public and private.
- **Hardware & VRAM:** The baseline target in `build_spec.md` is Windows with an 8 GB VRAM GPU (RTX 2080 Super class), batch size 32, and `fp16` inference under `torch.inference_mode()`. The user's machines vary; ask before changing VRAM budgets, batch sizes, or model checkpoints.
- **Windows paths:** Always handle Unicode paths, extended-length paths (>260 chars), and case-insensitive forward-slash path normalization when computing `file_id` or manifest keys.

### Web (`web/`) specifics
- **Package manager:** `npm` only. Commit `package-lock.json`; do not mix package managers.
- **Core stack:** TypeScript (strict), React, Vite, `dyvoided.2` CSS token/component design system (`web/src/design-system/`), `lucide-react`. Waveforms/scopes are custom canvas renderers (`EditorWaveform`, `MiniWaveform`, `SeamScope`, `SpectrumMeter`). Do not introduce another UI framework or styling system unprompted.
- **Controls:** Prefer the kit's compound structures (`ds-*` classes) over re-skinning native inputs — e.g. sliders render `ds-slider-track/fill/knob` + transparent `<input type="range">` via `web/src/components/DsRange.tsx`, selects go through `DsSelect.tsx`, and option groups are the kit's `ds-segmented` / `ds-segmented-item` (not app-made pills). The kit (`web/src/design-system/`) is vendored from `dyvoid/dyvoided-design-system`; `tokens/` carries app-specific overrides (bundled fonts, seeds), so re-vendor `components.css` alone unless the tokens are reconciled.
- **Accent semantics (app-wide convention):** `--primary` = user intent (actions, selection, focus); `--accent-2` = live audio signal (waveforms, meters, playing state); `--accent-1` = processing (fades, pitch, EQ); `--accent-3` = machine-proposed (match regions, loop candidates, generated takes, analysis progress); `--success/--danger/--warning` = status & level only. Accents are assigned by category, never per-element or per-channel.
- **Build & verification:** `npm run build` (`tsc -b && vite build`) inside `web/`. For any change to keyboard, focus or dialog behavior, also run `npm run test:e2e` (Playwright against a mocked API, no backend needed) and `npm run typecheck:e2e`.
- **E2E harness:** `web/e2e/fixtures.ts` provides a typed mock of every `/api/*` route, a decodeable WAV, and helpers (`app`, `api`, `openStudio`, `keydownPrevented`, ...). Reuse and extend it for ad-hoc browser checks instead of writing new mocks; throwaway scripts can import it. If the preinstalled Playwright browser doesn't match the pinned `@playwright/test`, set `PW_CHROMIUM_PATH` or run `npx playwright install chromium`.
- **UX & accessibility constraints:** Keyboard-first auditioning (`Up`/`Down` arrows navigate results, `Space` plays/pauses, `R` reveals file in Explorer, `F` toggles favorite, `Enter` toggles inspector panel, `/` focuses search, `E` sends the selection to the Studio, `Alt+1`/`Alt+2` switch tabs), single active audio stream at a time, dark theme by default, instant playback at best-chunk offset via HTTP Range requests, infinite scroll with viewport-lazy `MiniWaveform` rendering. The full rule set is [Keyboard Contract](docs/testing/keyboard-contract.md); each rule has an e2e test referencing its ID.

---

## Review & Fix Workflow (multi-agent)

The cost/quality split that worked for review-and-fix loops in this repo:

- **Finding and verifying** (bug hunts, Playwright exploration, measurements) goes to cheaper
  subagents (e.g. Sonnet). They are good at this: reproduce, mark each finding VERIFIED or
  SUSPECTED, propose a fix plan, and **change nothing** until a fix is approved.
- **The orchestrator approves, rejects or amends** each fix plan, then reviews every diff and
  runs the checks before committing.
- **Who writes the fix:** mechanical, local fixes (labels, regex anchors, config bounds, tests)
  go back to the finding agent. Fixes in shared, interaction-heavy code (the Studio and library
  keyboard handlers, the indexer's missing/offline logic, the library save endpoints) are written by the
  orchestrator: subagent fixes there were locally correct but repeatedly broke neighboring
  behavior, costing extra review rounds.
- **Before every round,** point agents at [Review Decisions](docs/review-decisions.md) (do not
  re-report) and the [Keyboard Contract](docs/testing/keyboard-contract.md) (test against it),
  and tell them to reuse `web/e2e/fixtures.ts`.
- **Stop condition:** a round that reports no major issues. Then switch to a bounded
  low-hanging-fruit pass (small, local, no new deps).
- **Record outcomes:** every rejected finding or confirmed intended behavior goes into
  `docs/review-decisions.md`; every new keyboard/focus rule goes into the contract with a test.
- **Hygiene:** agents start dev servers on distinct ports and must stop the real `node .../vite`
  process (not just the npm wrapper, and not with `pkill -f`, which can match the caller's shell).

---

## Document Index

| Document | What it covers |
|---|---|
| [Build Spec](build_spec.md) | Full functional specification, schemas, CLI, API, MCP, and milestones |
| [Architecture Overview](docs/architecture/overview.md) | System structure, key components, data flow, and constraints |
| [ADR Log](docs/adr/) | Architecture decisions and their rationale |
| [Roadmap](docs/ROADMAP.md) | Milestones M1-M4, verification items, and status |
| [Git Strategy](docs/git-strategy.md) | Branching, merging, commit rules, and CI expectations |
| [PICKUP](PICKUP.md) | Where the last session left off (active work only, not the backlog) |
| [Keyboard Contract](docs/testing/keyboard-contract.md) | Expected keyboard/focus behavior, rule IDs mirrored by `web/e2e/` tests |
| [Review Decisions](docs/review-decisions.md) | Findings deliberately not fixed and confirmed intended behavior; read before reporting |
