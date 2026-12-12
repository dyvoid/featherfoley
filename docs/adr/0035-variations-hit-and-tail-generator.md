# ADR 0035: Variations Vary the Hit and the Tail Apart, Spread Evenly Within Bounds

- **Status:** Accepted
- **Date:** 2026-12-12
- **Supersedes in part:** [ADR 0004](0004-integrated-audio-editor-and-loop-module.md), decision 3
  (the take model: stratified pitch slots, drift and volume curves through control points, protect
  start/end, tone and attack percentages, Foley and Melodic modes). The generator stays on the
  backend under [ADR 0029](0029-audio-logic-lives-on-the-backend.md).

## Context

The first Variations generator followed an existing commercial tool's control set too closely:
the same mode switch, the same percentage amounts, random curves through a set number of control
points, a link between pitch and volume movement, a formant option and fades at both ends. It
should be built from how round-robin takes work, not from another tool's dialog.

What we used, from published sources and practice:

- **Pitch and volume alone don't sound natural.** Randomizing a single recording's pitch and
  volume is the usual runtime trick, and it is known not to be convincing on its own.
- **Pitching smears the attack.** A test of recycled footstep samples found heavy pitch shifting
  made steps less snappy. The hit has to be treated apart from what follows it.
- **Decorrelating a tail works if the transient is kept.** Allpass-style decorrelation is used
  where transients are handled apart; on a tail it gives a take a tail that is never the
  same twice without touching the hit.
- **Layer offsets and per-take EQ** are standard practice (start times a few ms apart, a slightly
  different curve per version).
- **One odd take ruins the set.** Practitioners warn that a pool is judged by its worst member:
  spreading takes "as far apart as possible" makes outliers.
- **Below the hearing threshold is wasted.** Pitch differences under roughly 5-10 cents and level
  differences under roughly 1 dB are hard to hear, so controls are in cents, dB and ms.

## Decision

1. **A take is a hit and a body.** The generator finds the onset (the first point near the
   sound's peak level) and treats a short window after it as the hit. Everything after is the
   body; the tail is the later part of the body.
2. **Pitch has a style.** *Natural* resamples, so pitch and length move together as with a
   lighter or heavier object; takes then differ in length, which the generator may do (the
   length rule of [ADR 0011](0011-backend-effects-chain.md), "Pitch module", is for chain
   modules). *Fixed length* resamples the hit only and stretches the body back with the WSOLA
   stretch, so the attack is never stretched and every take keeps the source's length.
3. **Per-take settings, in real units:** pitch (± cents), movement (slow pitch drift over the
   body, ± cents, zero mean), level (± dB), tone (± dB of a bright/dark tilt, leaning with the
   level, as a harder hit is louder and brighter), attack (± dB on the hit relative to the body),
   timing (the body moved up to a few ms against the hit) and tail (how much of each take's own
   decorrelation filter the tail gets).
4. **The batch is spread evenly within bounds.** Each varied setting gets evenly spaced slots
   across its range, shuffled per setting (a Latin hypercube); of several shuffles drawn from
   the seed the one whose closest pair of takes is farthest apart is used. Every take stays
   inside the ranges and none clumps with another.
5. **Determinism is unchanged:** the sound, spec, batch seed and take index give the same take,
   and a re-roll is the same index under a new batch seed.
6. **Snap to notes** keeps a tonal sound on notes: every take's pitch is a whole semitone from
   the source, and the batch's takes take distinct semitones, evenly spread, while the range has
   enough of them (more takes than notes share notes). It works from the source's own pitch, so
   an out-of-tune source stays out of tune by the same amount.
7. **Not carried over:** the Foley and Melodic modes (scale steps jump further than a round robin
   wants), control points, the pitch/volume link, protect start/end, formant compensation and
   length spread.

## Consequences

- The spec's fields, the CLI options and the Studio's cards change together; the old field names
  are refused, as the spec forbids unknown fields.
- Takes made with an old seed and spec cannot be reproduced.
- The timing offset sums two copies of the sound across a short crossfade, which can colour that
  moment; its range is kept to a few ms.
- Tunables live in `backend/fx/variations.py` (window lengths, filter length, design draws) and
  `backend/fx/variation_spec.py` (ranges and defaults).
