# PICKUP

<!-- Advisory cap: 40 lines (scripts/check-pickup.sh enforces 60). Overwrite-only. What to do next
     and why; never status (review, merge or branch state, dates, things left to check) and never
     a done list. Features go to docs/ROADMAP.md, decisions to an ADR. Allowed sections: Next task,
     Open work, Open questions. A bullet that needs a paragraph belongs in an ADR or the overview. -->

What to do next and why.

## Next task

Release v1.0.0: finish the open work below, then the release pass. v1 adds nothing beyond this
list; every other [Roadmap](docs/ROADMAP.md) row waits until after it.

Once the list is feature complete, the release gates in
[Git Strategy](docs/git-strategy.md#merging) come first: a UI audit, then a code review and
tech-debt analysis, each with all its fixes.

Release pass: CI green on all four jobs; the full Python and e2e suites pass on the Windows
machine; a real-machine run of install, indexing, search with a cold model, every Studio page,
every export format (dither, bext/iXML, smpl loops in a sampler), CLI and MCP driven by an agent,
and a LAN client; an index and `config.toml` from 0.2.0 open without loss or say what to do; the
README, overview, Third-Party Notices and CLI reference are true (Linux is "should work": CI
only); version 1.0.0 in `pyproject.toml` and `web/package.json`.

## Open work

v1, in this order:
- Clipper card live preview, like the other cards.
- Search routes through the command layer ([Roadmap](docs/ROADMAP.md)), the last web routes with
  their own copy of a command's logic.

After v1:
- Effects chain transfer format: get LAN numbers from `web/scripts/fx-bench.js` to confirm float32
  locally and scaled int16 from other machines ([ADR 0011](docs/adr/0011-backend-effects-chain.md)).

## Open questions

- Loop search ([ADR 0030](docs/adr/0030-loop-search-on-the-backend.md)) still gives one-shots
  with a long decaying tail (low-scoring) suggestions.

- The search model runs in its own process and an idle unload ends it ([ADR
  0024](docs/adr/0024-search-model-lifecycle.md)), so each reload pays the torch import too. If
  that wait is too long on a Windows CPU machine, the fix is a faster model-process start, not
  keeping torch in the app process (that would bring back the GPU context that never frees).

- ADR 0012 (bundled ffmpeg) is implemented. A `config.toml` copied from the old example says
  `ffmpeg = "ffmpeg"`, which keeps a PATH install in use; set `"auto"` for the bundled build.
