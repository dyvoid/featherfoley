# PICKUP

<!-- Advisory cap: 40 lines (scripts/check-pickup.sh enforces 60). Overwrite-only. What to do next
     and why; never status (review, merge or branch state, dates, things left to check) and never
     a done list. Features go to docs/ROADMAP.md, decisions to an ADR. Allowed sections: Next task,
     Open work, Open questions. A bullet that needs a paragraph belongs in an ADR or the overview. -->

What to do next and why.

## Next task

Agents CLI2, server-backed execution ([ADR 0013](docs/adr/0013-cli-first-agent-interface.md),
[Roadmap](docs/ROADMAP.md)): the CLI uses a running local `featherfoley serve` and falls back to
in-process. Every command already goes through `run_command` in `backend/commands.py`, so the
server side can be one generic endpoint that runs a command by name. Each in-process call pays the
torch import and, for text queries, the CLAP load; measure cold vs warm per command on the Windows
machine. Then CLI3 to CLI6 in order.

## Open work

- FX batch 1 on the shared filter runner ([ADR 0016](docs/adr/0016-ffmpeg-filter-modules.md)):
  De-noise, Limiter (a module of its own, apart from the Clipper, with a live card on the shared
  dynamics parts like the Compressor's and the Gate's, ADR 0016 item 7), Bitcrusher. Each declares
  presets on its `ModuleDef` where they save real work ([ADR 0022](docs/adr/0022-module-presets.md)).
- Dynamics cards on long files: their gain-reduction trace runs on the main thread once the
  settings settle (about 1 s per 10 min of stereo); move it to a Web Worker.
- Effects chain transfer format: get LAN numbers from `web/scripts/fx-bench.js` to confirm float32
  locally and scaled int16 from other machines ([ADR 0011](docs/adr/0011-backend-effects-chain.md)).
- Browser memory: superseded renders are released, but the trim-view composites and the loop bake
  are still full copies.
- The 4x-oversampled clipper overshoots its threshold by up to ~2 dB on full-band material.
- e2e in the cloud container: L1 and S5 fail on `main` too; S15, L4, D4, the P7 pills and the
  loop-candidate test are flaky under full-suite load.

## Open questions

- ADR 0012 (bundled ffmpeg) is implemented. A `config.toml` copied from the old example says
  `ffmpeg = "ffmpeg"`, which keeps a PATH install in use; set `"auto"` for the bundled build.
