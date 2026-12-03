# ADR 0020: Delta Listen, One Shared Toggle

- **Status:** Accepted
- **Date:** 2026-12-03
- **Amends:** [ADR 0011](0011-backend-effects-chain.md), Module view item 3 ("Playback is always
  the result")
- **Supersedes:** [ADR 0018](0018-de-esser-and-gate-wrappers.md) item 5, its last sentence (Listen
  to removed stays a parameter of the De-esser)

## Context

Judging a dynamics, EQ or cleanup module by its result alone is hard: what it removes is small
next to what it leaves. Hearing the difference (the input minus the output) makes over-processing
obvious. One module had its own "listen to what is removed" parameter; giving every module one
would mean a control per card, in headers that have no room, and a parameter that is saved with
the chain although it is only for listening.

## Decision

1. **A module's delta can play instead of the result**: its input minus its output, which is what
   it removes (or, with the polarity flipped, adds). It is computed in the browser from the
   module view's two stages, so it needs no backend work and no extra transfer; the same-length
   rule and each module's own latency compensation keep the stages aligned sample for sample.
2. **One shared view switch, not a per-card control or parameter.** The waveform's bar holds
   "<module> Output | Delta", then Final output: the delta belongs to the selected module, so it
   sits with that module's output, apart from the chain's. A status pill in the transport says
   when the delta is playing. A module opts in with the registry's `delta` flag
   (`ModuleDef.delta`): only modules whose difference means something on its own (dynamics, EQ,
   cleanup, the Clipper), not level, length, order or pitch changes, whose difference is
   essentially the whole sound. A module needs no listen parameter of its own once it has the
   flag; the De-esser's was removed. The buttons never hide or move: Delta is disabled on a
   module without the flag, Output and Delta with no module selected (DESIGN.md, UX rule 1).
3. **Monitoring only.** The delta is never saved, exported, baked into the loop or put in undo,
   and plays at its raw level: no Output fader (the stages are rendered without it) and no level
   matching. Switching between the result and the delta crossfades at the same position; a new
   render of the same audio still swaps in place. With an odd number of Reverse modules after the
   module, the delta is reversed into the result's time order, so the playhead means the same
   moment in both.
4. **The pick is a preference.** Output, Delta or Final output stays as the user chose it
   across selections; where it does not apply (Delta on a module without the flag, any module
   view on the Output row) the view falls back without changing it, so the next module with a
   delta plays its delta again. Opening Loop, Variations or Split turns Delta back to Output (a
   page plays its own result); a new file starts on Output. Rules and keys: Keyboard Contract
   P17 and S26.

## Consequences

- A new module decides its `delta` flag when it is registered; the e2e registry snapshot carries
  it, and a pytest requires flagged modules to keep the length.
- The crossfade length is `SWAP_CROSSFADE_S` in `web/src/editor/audio/transport.ts`.
- The delta is a full-length copy in the browser while it is on, alongside the module view's two
  stages (see ADR 0011, Memory of renders in the browser); it is released with them.
