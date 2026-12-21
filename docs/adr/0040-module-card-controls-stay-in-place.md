# ADR 0040: A Card's Controls That Do Not Apply Stay in Place, Disabled

- **Status:** Accepted
- **Date:** 2026-12-21
- **Supersedes:** [ADR 0016](0016-ffmpeg-filter-modules.md) item 7, its first sentence on hiding
  (a control that does nothing in the current state is hidden rather than greyed out)

## Context

ADR 0016 item 7 hid a module card's control while it did nothing (`shown_when`), following
DESIGN.md's "Only what works now". Saturation's Tape-only Low lift and High roll-off and
De-noise's Floor (set by Auto floor) were built the other way: in view and disabled. On a
card, hiding a knob reflows its row: the knobs around it move under the pointer, the card can
change width, and a control the user just used appears or disappears as a choice next to it
changes. DESIGN.md already kept a disabled control in place inside a fixed group (a switch's
segments, a scrollbar) for that reason; a module card's knob rows are such a group.

## Decision

1. **Inside a fixed group of controls** (a card's knob rows, a segmented switch, a bar), a
   control that does not apply in the current state stays where it is, disabled (`DsKnob`
   `disabled`, through `ParamKnob`'s `disabled` in `web/src/editor/chain/cards/params.tsx`):
   it keeps its label, value and tooltip, takes no focus and no input, and the tooltip says
   when it applies. Nothing under the pointer moves when another control changes.
2. **Whole features that do not exist in a state stay hidden**, as DESIGN.md says: chrome
   "for later", a panel or button with nothing to act on, a page's tools on another page.
3. **New designed cards follow item 1.** A card decides which of its controls are disabled
   from the module's own parameters (`valueOf`), not from a new schema field.

## Consequences

- The rest of ADR 0016 item 7 (generated cards first, designed cards with live indicators)
  stands.
- `shown_when` and the generated cards still hide such a control, and so does the Compressor's
  designed card for Makeup under Auto makeup. Moving them to item 1 is a change of its own,
  with their e2e tests.
- A disabled control still takes its room, so a card fits its three knob rows with
  every control it can ever show ([ADR 0019](0019-three-knob-row-card-height.md)).
