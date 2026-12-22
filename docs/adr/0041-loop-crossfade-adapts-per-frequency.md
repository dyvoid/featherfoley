# ADR 0041: The Loop Crossfade Adapts to the Sound, per Frequency

- **Status:** Accepted
- **Date:** 2026-12-22
- **Supersedes in part:** [ADR 0004](0004-integrated-audio-editor-and-loop-module.md) (decision 2's
  choice of crossfade curves: `equal-power`, `cosine`, `linear`)
- **Relates to:** [ADR 0029](0029-audio-logic-lives-on-the-backend.md) (the bake is one backend
  implementation; the browser keeps no copy), [ADR 0030](0030-loop-search-on-the-backend.md)
  (loop suggestions)

## Context

A crossfade with one gain curve is right for one kind of sound. Sides that are in phase add up in
amplitude and need gains that sum to one; unrelated sides add up in power and need equal power;
sides out of phase cancel whatever the curve. A real sound is all of these at once, at different
frequencies.

The case that showed it: a steady engine loop whose length is not a whole number of its periods.
Its two sides met out of phase (correlation -0.66 over a one second crossfade) and the level
dipped by about 4.7 dB, while the seam score stayed around 0.95, because it only judged the wrap.
Choosing another curve could not fix it. A prototype that aligned the sides and then blended per
frequency held the level at 0.0 dB and was approved by ear.

## Decision

1. **Align first.** With a crossfade, the point that sets one of its sides (the start for pre and
   head, the end for post) moves a little, to where the two sides correlate best over the
   crossfade. It moves only when that correlation is good and clearly better than where the point
   is; of equally good places the nearest is taken, since a periodic sound has one per period. The
   move keeps the placement and stays inside the sound. It runs after zero-crossing snapping and
   may leave the crossing: with a crossfade the wrap continues the source in every placement.
2. **Then blend per frequency.** Both sides go through a short-time Fourier transform. In each
   band the gains are a linear crossfade times a make-up gain that brings the result to the level
   the place in the crossfade calls for, from the bands' powers and how alike the sides are there.
   In-phase bands so get linear gains, unrelated ones equal-power. The make-up is capped. All
   channels share one gain set, so the stereo image stays. The transform runs past both ends over
   the audio around the crossfade, which it meets without a step. A crossfade too short for the
   smallest window uses one likeness for all bands.
3. **The seam score knows about level.** `level_deviation` measures how far the baked crossfade
   strays at worst from the level its two sides call for; the seam score is multiplied by the
   continuity that follows from it. The Studio's Level readout and the `loop_write` result show it.
4. **No curve to choose.** The Studio has no curve setting and sends none. `LoopSpec.curve` keeps
   the fixed curves, which bake as they did and never align, as a testing override: a hidden CLI
   option and a field MCP inherits. It can go once the adaptive blend has proven itself.
5. **Aligning is asked for, like snapping.** A request's `align` flag says whether the points may
   move; the Studio adopts the answer's points and asks from then on without it. A new crossfade
   starts again from the points as the user set them, not from the aligned ones, so the marker
   never wanders. A marker nudged by key stays exactly where it is put until the crossfade
   changes. There is no switch for aligning.
6. **The waveform shows the zone, not gain lines.** The gains differ per frequency, so no single
   curve describes them; the crossfade keeps its fill, its label and the baked audio drawn in it.
   The loop's gain curves leave the browser; those of the Fades module stay (ADR 0029 decision 2).

## Consequences

- A loop point can end up as much as `SEAM_ALIGN_MS` from where it was set, the whole sound's own
  start included; a loop of the whole sound still counts as unedited.
- Seam scores drop for loops that dip. Loop search has its own score, so suggestions keep their
  order.
- A bake costs one transform of the crossfade, and a correlation when it aligns. The crossfade is
  computed whole even for a view, in blocks so a long one does not need memory in proportion.
- The tunables are constants at the top of `backend/fx/loop.py`: `SEAM_ALIGN_MS`, `ALIGN_*`,
  `BLEND_*`, `RHO_FLOOR` and `LEVEL_*`.
