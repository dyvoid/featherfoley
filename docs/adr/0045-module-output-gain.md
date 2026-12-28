# ADR 0045: Every Module With a Mix Has an Output Gain After It

- **Status:** Accepted
- **Date:** 2026-12-28
- **Extends:** [ADR 0031](0031-module-mix-stage.md) (the Mix stage and its strip)
- **Amends:** [ADR 0034](0034-delta-takes-out-gain-and-mix.md), decision 1 (the delta formula)

## Context

Matching a processed sound's level, or raising it after processing (clip, then boost), meant adding
a Gain module after each module that needed it. Some modules have a gain of their own (makeup,
drive, Saturation's Output), but those sit inside the module, before its Mix, and most have none.

## Decision

1. **The chain runner applies an output gain right after the Mix** (`chain.run_module`), declared
   once beside the Mix in `moduledef.MixParams` as `output_gain_db`, default 0 dB. So it is on
   every module with a Mix and goes through presets, undo, the stage cache key, chain files and
   the CLI/MCP like any parameter, and older chains sound as they did.
2. **The strip holds it**, under the Mix, labelled Gain.
3. **Gains inside a module stay where they are.** Makeup, drive and Saturation's Output shape the
   wet sound before the blend, which the output gain cannot do.
4. **It is a post effect: the module's indicators and limits do not include it.** Curves, meters,
   gain-reduction traces and the threshold and ceiling lines on the waveform show the module
   alone, as they do for the Mix. A boost after a Limiter or Clipper therefore takes the sound
   past the line, which is what the sound does. The level change in the strip does include it.
5. **The delta leaves it out.** With `out = T * ((1 - mix) * input + mix * wet)`, the browser
   undoes `T` first and then applies ADR 0034's formula. It takes `T` from the chain it sent for
   the render, as it takes the Mix.
