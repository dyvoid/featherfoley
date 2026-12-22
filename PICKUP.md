# PICKUP

<!-- Advisory cap: 40 lines (scripts/check-pickup.sh enforces 60). Overwrite-only. What to do next
     and why; never status (review, merge or branch state, dates, things left to check) and never
     a done list. Features go to docs/ROADMAP.md, decisions to an ADR. Allowed sections: Next task,
     Open work, Open questions. A bullet that needs a paragraph belongs in an ADR or the overview. -->

What to do next and why.

## Next task

Design system: Contribute components back ([Roadmap's priority order](docs/ROADMAP.md#priority-order)):
the module cards and dialogs built after it take the knob and the folded-row disclosure from the
kit instead of re-vendoring changed copies.

## Open work

After v1:
- Effects chain transfer format: get LAN numbers from `web/scripts/fx-bench.js` to confirm float32
  locally and scaled int16 from other machines ([ADR 0011](docs/adr/0011-backend-effects-chain.md)).

## Open questions

- Long WAVs (about 140 MB and up) can fail indexing with "Decoding took longer than 120 s";
  `featherfoley problems` lists them. Rescan on an idle machine first; if they still fail, the
  decode timeout or a streaming decode is the fix, not skipping the files.

- Variations ([ADR 0035](docs/adr/0035-variations-hit-and-tail-generator.md)): the defaults in
  `backend/fx/variation_spec.py` come from published thresholds and practice, not listening.
  Try them on impacts, footsteps and a ringing sound; Timing and Tail are the likeliest to need
  smaller defaults.

- Hits ([ADR 0038](docs/adr/0038-hit-finder-is-a-read-only-command.md)) and `analyze`'s
  envelope were tuned on synthetic takes, not recordings: run `featherfoley hits` on real
  knocks, footsteps and ringing metal and check the cuts; the constants top `backend/hits.py`.

- Multiband compressor: its pull, limits and thresholds top `backend/fx/multiband.py` and were set
  on measurements, not listening. Footsteps move by up to about 7 dB and a steady machine not at
  all, so it may need to act sooner or further.

- The fixed loop crossfade curves ([ADR 0041](docs/adr/0041-loop-crossfade-adapts-per-frequency.md))
  exist only to compare against the adaptive one: remove `LoopSpec.curve` and the hidden
  `loop write --curve` once it works well on real sounds.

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
