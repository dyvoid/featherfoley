# ADR 0010: Soft Clipper Before the Level; Normalize Replaces Gain

- **Status:** Accepted
- **Date:** 2026-11-30
- **Amended by:** [ADR 0011](0011-backend-effects-chain.md): the clipper runs on the backend as its own module in a free-order chain, so the fixed order (1), Normalize replacing Gain (5), the unclipped ghost (6, until FX4), and the client clip cache and apply-on-release (8) no longer hold.

## Context

Peak Normalize scales by the single highest sample, so a few stray transients set the level of the
whole sound: normalizing to -6 dB leaves the body quiet. Taming those peaks has to happen before
normalizing. Gain and Normalize were also folded into one factor, so with Normalize on, Gain
silently shifted the target.

## Decision

1. **Chain order:** trim, DC, reverse, EQ, **soft clip**, gain or normalize, fades
   (`web/src/editor/audio/dspChain.ts`).
2. **Threshold relative to the sound's own peak** ("Soft Clip (dB)", 0-12 dB of peak reduction),
   measured over the trimmed part. An absolute dBFS ceiling would do nothing on a quiet file and
   need Gain to drive it; relative, the control means the same on every input.
3. **Curve:** linear up to the knee, then tanh towards the threshold, never past it. Knee 0 is a
   hard clip; the softest starts 8 dB under the threshold (softer is saturation, not clipping).
4. **4x oversampling** (`audio/clipper.ts`, Kaiser-windowed sinc, 129 taps, polyphase), only on
   stretches that reach the knee plus the filter's margin; the rest is copied unchanged, so a
   transient-only clip costs little on long files. The filter is flat to 0.42 of the base rate and
   down 84 dB from 0.58; clip harmonics between 0.5 and 0.58 fold back above 0.42 (above 20 kHz
   at 48 kHz) in exchange for half the taps.
5. **Normalize replaces Gain:** with a normalize target, Gain is disabled and not applied.
6. **Display:** in Trim & Gain the waveform shows the clipped sound, the unclipped one faintly
   where it sticks out, and the threshold as dashed lines (processing accent).
7. **Oversampling is a switch** (Off (draft) / 4x, default 4x). Off runs the curve per sample at
   the base rate: about 20x faster in the worst case (0.4 s instead of 8.6 s for 5 minutes clipped
   throughout), for quick edits on long files, but its harmonics alias. Rendering 4x only at save
   time was considered; it would make the saved sound differ from what was auditioned, and Loop,
   Variations and Split all work from the previewed render. Instead the output dialog's Included
   list says "NOT oversampled: draft, may alias" while it is off.
8. **Cost control:** the clip stage is cached by its inputs (last two), so gain, normalize and
   fade changes, and the untrimmed Trim & Gain view, do not clip again. When a render is slow
   (over 50 ms, as for EQ drags) the clip sliders apply on release.

A lookahead limiter was considered and deferred: cleaner for large reductions on sustained sound,
but more work (gain smoothing, attack/release, latency). It can come later as a mode behind the
same control.

## Consequences

- Sustained material that sits above the knee almost everywhere is slow on long files (about 12 s
  for 5 minutes in the browser), since all of it is oversampled. Moving the render to a Worker
  would fix that; not done yet.
- More than a few dB of reduction on sustained sound distorts audibly; the tooltip says so.
