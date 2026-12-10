# Machine Tooling

The project is worked on from several machines and from cloud sessions, so none of this can be
assumed present. A tool listed here means the project uses it, not that this machine has it.
AGENTS.md says when to probe; each entry gives the probe and the fallback.

## uv and Python

Backend runtime, dependencies and every Python check (`ruff`, `black`, `mypy`, `pytest`) run through
`uv`.
- Probe: `uv --version`.
- Fallback: none that keeps the lockfile honest. Report that backend checks could not run.

## ffmpeg

Decoding for the indexer, the effects chain's source decode, streaming transcodes and output encoding
([ADR 0006](adr/0006-studio-output-encoding-via-backend-ffmpeg.md)). Bundled with the Python
environment by `imageio-ffmpeg` ([ADR 0012](adr/0012-bundled-ffmpeg.md)); `[paths] ffmpeg` in
`config.toml` overrides it. Probing runs in-process (soundfile + tinytag); ffprobe is used only
when `[paths] ffprobe` names one.
- Probe: `uv run python -c "from featherfoley.ffmpeg import resolve_ffmpeg; print(resolve_ffmpeg())"`.
- Fallback: none needed once `uv sync` ran; without the Python environment, see `uv` above.

## CUDA GPU

CLAP embedding in `fp16` on the GPU ([ADR 0005](adr/0005-pytorch-cuda13-with-cpu-fallback.md)).
- Probe: `uv run python -c "import torch; print(torch.cuda.is_available())"`.
- Fallback: the code falls back to CPU `fp32` by itself. Throughput, VRAM and fp16 numbers measured
  there are not comparable to the baseline in the overview's Hardware budget; say so.

## Node.js, npm and Playwright

The web build and the e2e suite in `web/` (Playwright against a mocked API, no server needed). The
mock's `/api/fx/split` runs the real Python planner (`web/e2e/split_backend.py`) through
`uv export` and `uv run --no-project` (the backend's locked dependencies, minus the ML packages), so the
Split specs also need `uv` (it fetches those into its cache on first use).
- Probe: `node --version`, then `npx playwright --version` inside `web/`.
- If the installed Chromium does not match the pinned `@playwright/test`, set `PW_CHROMIUM_PATH` to a
  Chromium binary (read by `web/playwright.config.ts`). Installing a browser is an install: ask first.
- Fallback: `npm run build` alone, and say the e2e suite did not run.
