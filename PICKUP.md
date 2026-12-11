# PICKUP

<!-- Advisory cap: 40 lines (scripts/check-pickup.sh enforces 60). Overwrite-only. What to do next
     and why; never status (review, merge or branch state, dates, things left to check) and never
     a done list. Features go to docs/ROADMAP.md, decisions to an ADR. Allowed sections: Next task,
     Open work, Open questions. A bullet that needs a paragraph belongs in an ADR or the overview. -->

What to do next and why.

## Next task

Release v1.0.0. v1 is feature complete and adds nothing more; every other
[Roadmap](docs/ROADMAP.md) row waits until after it.

The release pass: CI green on all four jobs; the full Python and e2e suites pass on the Windows
machine; a real-machine run of install, indexing, search with a cold model, every Studio page,
every export format (dither, bext/iXML, smpl loops in a sampler), CLI and MCP driven by an agent,
and a LAN client; an index and `config.toml` from 0.2.0 open without loss or say what to do; the
README, overview, Third-Party Notices and CLI reference are true (Linux is "should work": CI
only); version 1.0.0 in `pyproject.toml` and `web/package.json`.

## Open work

After v1:
- Effects chain transfer format: get LAN numbers from `web/scripts/fx-bench.js` to confirm float32
  locally and scaled int16 from other machines ([ADR 0011](docs/adr/0011-backend-effects-chain.md)).
- Tech debt the v1 review left for later: browse and blank searches read and sort the whole
  `files` table per page; the split pipeline is built twice (`fx/split.py`, `commands_fx.py`);
  search sorting is built twice (`store.browse_file_ids`, `search.py`); the query chips in the
  web repeat the backend's query parser; `mcp_server.py`'s write lists belong on `@command`;
  dead code (`store.has_index`, `decode.decode_audio_planar`, `fx` `changes_length`,
  `FxStore.next_generation`); list waveforms can flash blank on a fast scroll (`MiniWaveform`'s
  observer should use the list as its root).

## Open questions

- Owner calls from the v1 review: remove the unused `POST /api/files/{id}/save-edited` route (no
  web caller); whether the tokenizer should keep digits (needs a reindex).

- Loop search ([ADR 0030](docs/adr/0030-loop-search-on-the-backend.md)) still gives one-shots
  with a long decaying tail (low-scoring) suggestions.

- The search model runs in its own process and an idle unload ends it ([ADR
  0024](docs/adr/0024-search-model-lifecycle.md)), so each reload pays the torch import too. If
  that wait is too long on a Windows CPU machine, the fix is a faster model-process start, not
  keeping torch in the app process (that would bring back the GPU context that never frees).

- ADR 0012 (bundled ffmpeg) is implemented. A `config.toml` copied from the old example says
  `ffmpeg = "ffmpeg"`, which keeps a PATH install in use; set `"auto"` for the bundled build.
