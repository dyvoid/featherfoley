# ADR 0031: One Mix Stage After Each Eligible Module, Run by the Chain

- **Status:** Accepted
- **Date:** 2026-12-06

## Context

A dry/wet blend is useful on most processing modules (parallel compression, a partial EQ, a
softer gate), but only the Compressor had one, inside its own filter. Adding a blend to each
module separately would give each its own control, its own name and its own idea of alignment,
and the Studio, the CLI and MCP would each need to know which modules have one.

Each card also showed the peak going in and coming out. A peak barely moves on a gate, a
de-esser or a compressor with makeup, while the sound clearly gets quieter or louder.

## Decision

1. **Mix is one stage in the chain runner** (`chain.run_module`, `dsp.mix_dry_wet`), applied
   right after a module and before the next one sees the sound: `wet * mix + dry * (1 - mix)`.
   No module blends by itself.
2. **The setting is a module parameter, `mix_pct` (0 to 100 %, default 100), declared once** in
   `moduledef.MixParams`. A module opts in with `ModuleDef(mix=True)` and a parameter model
   that subclasses `MixParams`; the registry refuses one without the other. Because it is an
   ordinary parameter it goes through presets, undo, the stage cache key, chain files, the
   registry schema and the CLI/MCP reference with no special case.
3. **Eligible modules** blend into a different sound: Compressor, De-esser, Gate, Clipper, EQ
   (and future processors of that kind). Not modules where a blend is only less of the same
   change (Gain, Normalize, Fades, Utility), means nothing (Reverse) or makes a different effect
   than the module's (Pitch, which blended becomes a doubling).
4. **The dry sound lines up with the processed one.** A module reports how many frames its
   output lags its input (`Processed.latency_frames`, 0 when aligned); the Mix stage delays the
   dry sound by that much. The length never changes.
5. **The Compressor's own Mix became this stage** under the same parameter name, with the
   filter's blend switched off. The filter's blend was the same linear formula, so saved chains
   and presets (Parallel is Mix 40 %) keep their sound with no version bump or migration; a
   test holds the two equal.
6. **Every module that can change the level reports the change** (`level_change_db` in the
   render's module info, next to `in_peak`/`out_peak`): the RMS of the output against the RMS
   of the input, both over the blocks where the input is not silent (`dsp.level_change_db`,
   block length and gates in `dsp.LEVEL_*`). Silence and the stretches far under the loudest
   part are left out so they do not water the number down. `ModuleDef(changes_level=False)`
   opts a module out (Reverse). It is measured after the Mix, so it is what the next module
   receives.

## Consequences

- The Studio shows the Mix and the level change in one place on every card that has them
  (`chain/cards/MixStrip.tsx`), driven by the registry's `mix` and `changes_level` flags; no
  card declares its own Mix knob.
- A module's live indicators (the dynamics cards' curves and reduction traces) show the
  processed part only, except the Compressor's, which already folded its Mix into the curve.
- A module with internal latency only has to report it; it must still return a sound of the
  input's length.
- Blending an EQ or a clipper with its dry sound is a parallel blend, not a gentler setting:
  phase differences between the two can colour it. That is the expected sound of a blend.
