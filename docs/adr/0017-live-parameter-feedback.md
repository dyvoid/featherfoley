# ADR 0017: Indicators Are Instant, Processing Is Deferred

- **Status:** Accepted
- **Date:** 2026-12-02
- **Relates to:** [ADR 0011](0011-backend-effects-chain.md) (backend chain renders; point 5, the clip module reports its threshold)

## Context

A parameter change started a backend render at once, and the on-screen indicators of that
parameter (the Clipper's threshold lines) were drawn from the values the render reported. A drag
therefore showed the indicator only after a render round trip, skipping every render a newer one
overtook, while still sending a render for every step of the drag.

## Decision

1. **Indicators of a parameter are drawn from the parameter, at once.** Threshold lines, transfer
   curves and estimates are pure functions of the parameter values and of the audio reaching the
   module (for example its peak), computed in the browser (`web/src/editor/liveParams.ts`).
2. **Processing waits for the value to settle.** A change of values (any parameter, the trim
   markers, the Output fader) is rendered after it has held still for `PARAM_SETTLE_MS`. A change
   of structure (a module added, removed, moved, bypassed, or another source) is rendered at
   once. One hook, `useSettled`, makes that split; the Studio's render effects read its output.
3. **The backend stays the source of truth.** A browser estimate is shown only while values are
   pending or a render is running; when the render of the settled values is showing, the module's
   reported value replaces it. The estimate must follow the backend's rule (the Clipper's in
   `clip_threshold`, `backend/fx/dsp.py`); a drift shows as a small jump when the render lands.

## Consequences

- The sound, the waveform and the meters follow a change `PARAM_SETTLE_MS` after the last step,
  not continuously during a drag.
- A new module with an indicator adds a pure function beside `clipThreshold` and draws from the
  parameters; it does not wait for `info` from a render.
- Undo is untouched: a drag is still one history step.
