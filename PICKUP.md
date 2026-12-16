# PICKUP

<!-- Advisory cap: 40 lines (scripts/check-pickup.sh enforces 60). Overwrite-only. What to do next
     and why; never status (review, merge or branch state, dates, things left to check) and never
     a done list. Features go to docs/ROADMAP.md, decisions to an ADR. Allowed sections: Next task,
     Open work, Open questions. A bullet that needs a paragraph belongs in an ADR or the overview. -->

What to do next and why.

## Next task

Release v1.2.0, the security hardening ([ADR
0036](docs/adr/0036-the-working-folder-never-configures-the-app.md), [ADR
0037](docs/adr/0037-requests-must-name-this-server.md)): fast-forward `main` to the release commit
on `develop`, tag it and publish the release notes. Then remove the older GitHub releases and their
tags, which ship the issues this release fixes. After that, take the [Roadmap](docs/ROADMAP.md)
row the user picks.

## Open work

After v1:
- Effects chain transfer format: get LAN numbers from `web/scripts/fx-bench.js` to confirm float32
  locally and scaled int16 from other machines ([ADR 0011](docs/adr/0011-backend-effects-chain.md)).

## Open questions

- Variations ([ADR 0035](docs/adr/0035-variations-hit-and-tail-generator.md)): the defaults in
  `backend/fx/variation_spec.py` come from published thresholds and practice, not listening.
  Try them on impacts, footsteps and a ringing sound; Timing and Tail are the likeliest to need
  smaller defaults.

- Loop search ([ADR 0030](docs/adr/0030-loop-search-on-the-backend.md)) still gives one-shots
  with a long decaying tail (low-scoring) suggestions.

- The search model runs in its own process and an idle unload ends it ([ADR
  0024](docs/adr/0024-search-model-lifecycle.md)), so each reload pays the torch import too. If
  that wait is too long on a Windows CPU machine, the fix is a faster model-process start, not
  keeping torch in the app process (that would bring back the GPU context that never frees).

- ADR 0012 (bundled ffmpeg) is implemented. A `config.toml` copied from the old example says
  `ffmpeg = "ffmpeg"`, which keeps a PATH install in use; set `"auto"` for the bundled build.

- The search model downloads from Hugging Face at whatever revision is current
  (`backend/embed.py`, `_from_pretrained`). Pin `revision=` to a commit sha (and
  `use_safetensors=True` if the repo serves safetensors) from a machine that can reach the Hub;
  the cached sha is in the Hugging Face cache's `refs/main` for the model.
