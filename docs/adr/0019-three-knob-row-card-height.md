# ADR 0019: Module Cards Stack At Most Three Rows Of Knobs

- **Status:** Accepted
- **Date:** 2026-12-03
- **Supersedes:** [ADR 0011](0011-backend-effects-chain.md), Layout shell point 2 (fixed panel height)

## Context

ADR 0011 fixed the Studio's Edit / Create panel at 384 px, the height of the old Tone & EQ graph.
The chain replaced those panels with module cards side by side, and the EQ card's band settings
moved into a popover by the node, so its graph fills whatever height the card gets. The panel's
height is now set by the tallest card, and every pixel it does not need belongs to the waveform.

## Decision

1. **Three rows of knobs is the most any card stacks.** A card that needs more controls adds
   columns, not rows: generated cards already fill knob columns of up to three
   (`.sfx-module-knob-grid`), and hand-built cards follow the same rule.
2. **The panel is as tall as a card with three rows of knobs.** The Compressor's card (three knob
   columns of three, beside its curve and meter) is the reference. The basis is
   `--sfx-rack-height` on `.sfx-editor-rack.sfx-studio-panel` in `web/src/index.css`; the
   waveform takes the rest of the window.
3. **The height stays fixed across modules**, as before, so the waveform does not jump when the
   front card changes. On a short window the panel still shrinks to `--sfx-rack-min` and its
   cards scroll inside themselves.

## Consequences

- A new card that needs a fourth row is a design question, not a taller panel: regroup the
  controls into another column or a popover.
- `web/e2e/studio-layout.spec.ts` checks that no card scrolls at the full panel height; a card
  that outgrows it fails there.
- Changing the knob component's size, the card header or the card body padding moves the
  reference height; re-measure the Compressor and update `--sfx-rack-height`.
