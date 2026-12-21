# ADR 0039: Mono Downmix Is a Setting of the Chain's Output

- **Status:** Accepted
- **Date:** 2026-12-21
- **Relates to:** [ADR 0011](0011-backend-effects-chain.md) (the chain and its Output),
  [ADR 0015](0015-output-fader-master-range.md) (the Output fader)

## Context

A stereo sound often has to end up mono: a game engine plays it as a positioned mono source, or
only one side of a recording is usable. Folding it to one channel touches everything that reads
the chain's result: playback, the waveform, saves, downloads, Loop, Variations, Split, and the
CLI and MCP renders. Every module so far keeps the channel count, and the module view, the stage
cache and the delta all assume a module's output has its input's channels.

## Decision

1. **The fold is a field of the chain, `mono`** (`off`, `mix`, `left`, `right`; default `off`),
   next to `output_gain_db`, not a module. It runs once in `chain.render` after the Output fader
   and only when the whole chain renders: a module view (`stop_after`) keeps the channels. No
   module ever sees the channel count change, so a module can still assume its output has its
   input's channels.
2. **Mix is the channels' average** (`(L + R) / 2`); Left and Right keep that channel whole. A
   one-channel sound is returned as it is.
3. **Cancellation is reported, not corrected.** A mix reports how much quieter it is than its
   channels (mean power, `mono_loss_db`) and flags it (`mono_cancels`) past
   `MONO_CANCEL_WARN_DB` in `backend/fx/chain.py`: unrelated channels lose 3 dB and identical
   ones none, so the flag starts where the channels work against each other. The Studio shows
   it on the Output strip (from the render's `X-Fx-Output` header); `fx render` and `fx apply`
   add it to their warnings.
4. **One implementation, on the backend** ([ADR 0029](0029-audio-logic-lives-on-the-backend.md)).
   Everything downstream of the render follows by itself. The Studio folds the source only to
   draw the dimmed part outside the trim next to a mono result. The modes' labels and help
   come from the registry (`mono_modes`).

## Consequences

- A chain file can say `"mono": "mix"`, so the CLI and MCP get the same switch with no new
  option, and batch apply folds every file.
- The result can have fewer channels than the source: the Studio's playback, meter and file
  header read the result's channel count, the module view the source's.
- Partial cancellation in one band (out-of-phase lows under a wide top) can stay under the
  flag, since it is measured on the whole signal.
