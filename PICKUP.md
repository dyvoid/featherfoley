# PICKUP

<!-- Advisory cap: 40 lines (scripts/check-pickup.sh enforces 60). Overwrite-only. What to do next
     and why; never status (review, merge or branch state, dates, things left to check) and never
     a done list. Features go to docs/ROADMAP.md, decisions to an ADR. Allowed sections: Next task,
     Open work, Open questions. A bullet that needs a paragraph belongs in an ADR or the overview. -->

What to do next and why.

## Next task

Agents CLI5, agent skill and docs ([ADR 0013](docs/adr/0013-cli-first-agent-interface.md),
[Roadmap](docs/ROADMAP.md)): `SKILL.md` with task-first recipes, `featherfoley skill install
<agent>`, and a command reference generated from `COMMANDS` and `describe_registry()`. The CLI
names do not all match the command names (`roots add` runs `roots_add`, `roots list` runs
`status`), so the generator needs the mapping from the Typer app, not a guess. Then CLI6.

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

- The search model runs in its own process and an idle unload ends it ([ADR
  0024](docs/adr/0024-search-model-lifecycle.md)), so each reload pays the torch import too. If
  that wait is too long on a Windows CPU machine, the fix is a faster model-process start, not
  keeping torch in the app process (that would bring back the GPU context that never frees).

- ADR 0012 (bundled ffmpeg) is implemented. A `config.toml` copied from the old example says
  `ffmpeg = "ffmpeg"`, which keeps a PATH install in use; set `"auto"` for the bundled build.
