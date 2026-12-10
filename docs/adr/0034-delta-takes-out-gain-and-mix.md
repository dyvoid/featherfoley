# ADR 0034: The Delta Takes Out the Module's Own Gain and Follows Its Mix

- **Status:** Accepted
- **Date:** 2026-12-10
- **Amends:** [ADR 0020](0020-delta-listen.md), decision 1 (the delta is the input minus the
  output)

## Context

The delta was the module's input minus its stage output, and that stage is after the Mix
([ADR 0031](0031-module-mix-stage.md)) and includes any fixed gain the module adds. So a
Compressor's makeup or a Limiter's drive played as if it were something the module removed: a
sound under the threshold, which nothing touches, gave a loud delta. At a Mix under 100 % the
delta was the module's change scaled down only by accident of the formula, and a gain stage made
that worse.

The 4x oversampled Clipper also sent every sample of a clipped stretch through its up- and
down-filters, so those stretches lost the top of the band (the filters' transition just under
Nyquist) and their round-trip error. Both showed in its delta although the Clipper does not mean
to remove them.

## Decision

1. **The delta is what the module removes, scaled by its Mix.** With the stage output
   `out = (1 - mix) * input + mix * wet` and `wet` carrying a fixed gain `G`, the browser plays
   `mix * input - (out - (1 - mix) * input) / G` (`deltaOf` in `web/src/editor/audio/delta.ts`).
   A sound the module leaves alone gives silence at any Mix; Mix 0 gives silence; nothing is
   divided by the Mix. The Mix is the one sent with the render the stages came from, so a knob
   moving ahead of the render does not mismatch them.
2. **The backend owns the gain** ([ADR 0029](0029-audio-logic-lives-on-the-backend.md)): a
   module states it as `Processed.delta_gain_db`, and the chain reports it as `delta_gain_db` in
   the render's module info for every module with the registry's `delta` flag (0 when it has no
   gain stage). The Compressor's is its makeup (auto or set), the Limiter's its drive; the
   Limiter's ceiling is where its reduction starts, not a gain. A new delta module with a fixed
   gain stage reports it, and `tests/test_fx_delta.py` holds every delta module to a null test.
3. **The oversampled Clipper filters only its change**: it adds the band-limited difference
   between the clipped and unclipped oversampled sound to the input, so a sample no clip reaches
   comes out as it went in. This is a change of sound (bright material keeps its top band in
   clipped stretches), so the Clipper is version 2, with parameters unchanged.

ADR 0020's other decisions stand: the delta is monitoring only, has no Output fader and no
level matching beyond taking the module's own fixed gain back out.

## Consequences

- No module reports latency, so the formula uses the input as the dry sound unshifted. A module
  that reports `latency_frames` would need the browser's dry term delayed the same way as the
  Mix stage's.
- The legacy client fixtures for an oversampled clip (`tests/fixtures/fx/`) were re-recorded
  from the backend; the other cases are still the client's.
