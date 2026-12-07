# ADR 0033: Limiter Wrapper

- **Status:** Accepted
- **Date:** 2026-12-07
- **Relates to:** [ADR 0016](0016-ffmpeg-filter-modules.md) (filter modules, dynamics cards),
  [ADR 0029](0029-audio-logic-lives-on-the-backend.md) (decision 2, the browser's live formulas),
  [ADR 0031](0031-module-mix-stage.md) (the Mix stage)

## Context

ADR 0016 lists a Limiter among the filter modules, apart from the Clipper, with a designed
dynamics card. The Limiter sets the chain's ceiling, so the Clipper's overshoot of its own
threshold gets no separate fix. The lookahead limiter filter on the bundled build (9.0.2) needs
three choices that its defaults get wrong for a chain module:

- Its auto level is on by default and re-normalizes the output after limiting, so the ceiling
  would not be what comes out.
- Without its latency compensation, the output lags the input by the lookahead (the attack).
- It refuses a lookahead shorter than one sample, which the shortest attack (0.1 ms) is below
  10 kHz.

## Decision

1. **Controls:** Drive (gain before limiting, 0 dB up to `LIMIT_MAX_DRIVE_DB`), Ceiling (the
   highest output peak, down to `LIMIT_MIN_CEILING_DB`), Attack (the lookahead, which is also
   how long the gain takes to come down) and Release, in `backend/fx/ffmpeg_modules.py`.
   `limiter_graph` turns auto level off, compensates the latency, and gives the attack at least
   one sample. The filter's adaptive release and output level are left out.
2. **The ceiling holds on every sample** of the module's own output: tests render transients
   over full scale and hot input at several rates, drives and ceilings.
3. **Its static curve is a live browser formula** (ADR 0029 decision 2), the same case as the
   Compressor's and the Gate's: the card's transfer curve follows Drive and Ceiling while they
   move. `limiter_static_gain_db` and `web/src/editor/chain/limiter.ts` are pinned by
   `tests/fixtures/live_parity.json`.
4. **Its trace leaves the drive out.** `limiter_trace` divides the measured gain by the drive,
   so the meter shows only what the limiter took off; the level is the input's peak over the
   channels (what its linked detector reads), before the drive, so it sits on the curve.
5. **It has a Mix** (ADR 0031): a blend after the module, like the other dynamics modules. Below
   100 % the dry sound is blended back in, so peaks can pass the ceiling.

## Consequences

- A chain that needs a guaranteed peak level ends in a Limiter at 100 % Mix; the Output fader
  after it can still raise the level.
- A `[paths] ffmpeg` override pointing at a build whose limiter lacks the latency option fails
  as a render error naming the module (ADR 0016).
