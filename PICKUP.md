# PICKUP

<!-- Advisory cap: 40 lines (scripts/check-pickup.sh enforces 60). Overwrite-only. What to do next
     and why; never status (review, merge or branch state, dates, things left to check) and never
     a done list. Features go to docs/ROADMAP.md, decisions to an ADR. Allowed sections: Next task,
     Open work, Open questions. A bullet that needs a paragraph belongs in an ADR or the overview. -->

What to do next and why.

## Next task

FX batch 1 on the shared filter runner ([ADR 0016](docs/adr/0016-ffmpeg-filter-modules.md)):
De-noise, Limiter (a module of its own, apart from the Clipper, with a live card on the shared
dynamics parts like the Compressor's and the Gate's, ADR 0016 item 7), Bitcrusher. Each declares
presets on its `ModuleDef` where they save real work ([ADR 0022](docs/adr/0022-module-presets.md)).

## Open work

- Move the browser's audio logic to the backend ([ADR 0029](docs/adr/0029-audio-logic-lives-on-the-backend.md)):
  Variations, Split, Loop bake and seam, Trim silence, then the dynamics traces measured from
  stages (this also takes their trace off the main thread). Browser copies remain only for the
  core live indicators that ADR names.
- Save / Download dialog: it outgrows short windows; a redesign is being proposed. The export
  sample rate is served per format by `output_formats` and taken by every export endpoint, but the
  dialog has no picker for it yet; it belongs in the redesign ([ADR
  0028](docs/adr/0028-backend-owns-the-output-format-list.md)).
- Effects chain transfer format: get LAN numbers from `web/scripts/fx-bench.js` to confirm float32
  locally and scaled int16 from other machines ([ADR 0011](docs/adr/0011-backend-effects-chain.md)).
- Browser memory: superseded renders are released, but the trim-view composites and the loop bake
  are still full copies.
- The 4x-oversampled clipper overshoots its threshold by up to ~2 dB on full-band material.
- e2e in the cloud container: L1 and S5 fail on `main` too; S15, L4, D4, P19, the P7 pills and
  the loop-candidate test are flaky under full-suite load.

## Open questions

- The search model runs in its own process and an idle unload ends it ([ADR
  0024](docs/adr/0024-search-model-lifecycle.md)), so each reload pays the torch import too. If
  that wait is too long on a Windows CPU machine, the fix is a faster model-process start, not
  keeping torch in the app process (that would bring back the GPU context that never frees).

- ADR 0012 (bundled ffmpeg) is implemented. A `config.toml` copied from the old example says
  `ffmpeg = "ffmpeg"`, which keeps a PATH install in use; set `"auto"` for the bundled build.
