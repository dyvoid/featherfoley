# PICKUP

<!-- Advisory cap: 40 lines (scripts/check-pickup.sh enforces 60). Overwrite-only. What to do next
     and why; never status (review, merge or branch state, dates, things left to check) and never
     a done list. Features go to docs/ROADMAP.md, decisions to an ADR. Allowed sections: Next task,
     Open work, Open questions. A bullet that needs a paragraph belongs in an ADR or the overview. -->

What to do next and why.

## Next task

Release v1.0.0: finish the open work below, then the release pass. v1 adds nothing beyond this
list; every other [Roadmap](docs/ROADMAP.md) row waits until after it.

Once the list is feature complete, two gates come first, in order, each with all its fixes done:
a full UI audit (the impeccable skill, checked against [DESIGN](DESIGN.md)); then a full code
review and tech-debt analysis.

Release pass: CI green on all four jobs; the full Python and e2e suites pass on the Windows
machine; a real-machine run of install, indexing, search with a cold model, every Studio page,
every export format (dither, bext/iXML, smpl loops in a sampler), CLI and MCP driven by an agent,
and a LAN client; an index and `config.toml` from 0.2.0 open without loss or say what to do; the
README, overview, Third-Party Notices and CLI reference are true (Linux is "should work": CI
only); version 1.0.0 in `pyproject.toml` and `web/package.json`.

## Open work

v1, in this order:
- CI: mypy in `tests/test_mcp.py`, the inspector waveform test in `declutter.spec.ts`, and the
  cloud failures (L1, S5, P19) and flaky tests (S15, L4, D4, the P7 pills, loop candidates).
- [ADR 0029](docs/adr/0029-audio-logic-lives-on-the-backend.md) steps 2 to 4: gain-reduction
  traces measured on the backend (this also takes the trace off the main thread), static tables
  and parity tests; Split; Loop bake and seam view, which fixes the seam scope on end-point drags
  and adds loop search as a command for agents.
- Limiter: a module of its own, apart from the Clipper, with a live card on the shared dynamics
  parts ([ADR 0016](docs/adr/0016-ffmpeg-filter-modules.md) item 7). It sets the ceiling, so the
  Clipper's overshoot of its threshold gets no separate fix.
- Clipper card live preview, like the other cards.
- Library match score: a strength indicator and a "no close matches" line in place of the raw
  score, calibrated on test audio.
- Exports: user tags, favorite and note follow the content-field rule (kept only when the length
  is unchanged); check the code does this.

After v1:
- Effects chain transfer format: get LAN numbers from `web/scripts/fx-bench.js` to confirm float32
  locally and scaled int16 from other machines ([ADR 0011](docs/adr/0011-backend-effects-chain.md)).
- Browser memory: the trim-view composites are still full copies.

## Open questions

- The search model runs in its own process and an idle unload ends it ([ADR
  0024](docs/adr/0024-search-model-lifecycle.md)), so each reload pays the torch import too. If
  that wait is too long on a Windows CPU machine, the fix is a faster model-process start, not
  keeping torch in the app process (that would bring back the GPU context that never frees).

- ADR 0012 (bundled ffmpeg) is implemented. A `config.toml` copied from the old example says
  `ffmpeg = "ffmpeg"`, which keeps a PATH install in use; set `"auto"` for the bundled build.
