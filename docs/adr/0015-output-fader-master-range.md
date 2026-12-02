# ADR 0015: The Output Fader Is a Master Fader

- **Status:** Accepted
- **Date:** 2026-12-02
- **Relates to:** [ADR 0011](0011-backend-effects-chain.md) (the chain's Output fader, `output_gain_db`)

## Context

The Output fader was a ±24 dB trim: it could not reach silence, and a +24 dB ceiling is no use
as a master level. The meter beside it had its own -60..0 range and no labels, so nothing on the
strip could be read against anything else.

## Decision

1. **Range:** +6 dB at the top down to silence ("-inf") at the bottom, the range every DAW master
   fader has. Silence is the floor value -90 dB, since JSON cannot carry an infinity: at or below
   it the backend applies a factor of exactly 0 (`OUTPUT_GAIN_SILENT_DB`, `OUTPUT_GAIN_MAX_DB` in
   `backend/fx/chain.py`, mirrored in `web/src/editor/chain/outputScale.ts`).
2. **Taper:** the fader's position is not linear in dB. Corners (position, dB): 0.8 is 0 dB, 0.6
   is -6, 0.4 is -12, 0.2 is -30, 1.0 is +6; below -60 the last stretch runs to the floor. Unity
   and the range just under it get most of the travel. The taper lives in `outputScale.ts`
   only: the document and the API hold dB.
3. **One scale:** the fader's labels and the meter use that same taper, so a label reads right on
   both; the meter's 0 dBFS lines up with the fader's 0 dB, and the 6 dB above it is over-range.
4. **Clip indication:** the box above the fader shows the highest live peak and turns red above
   0 dBFS; it holds until clicked and clears when playback starts. Until something plays it shows
   the rendered output's peak.

## Consequences

- Chains saved with a gain between -90 and +6 load as before; anything outside is clamped by the
  model. The CLI and MCP read the same `ChainSpec`, so they take the new range too.
- The fader input is a position (steps), not dB: the slider's `aria-valuetext` carries the dB.
