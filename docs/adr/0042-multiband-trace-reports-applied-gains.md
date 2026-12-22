# ADR 0042: The Multiband Compressor's Trace Reports the Gains It Applied

- **Status:** Accepted
- **Date:** 2026-12-22
- **Extends:** [ADR 0029](0029-audio-logic-lives-on-the-backend.md) decision 4 (gain-reduction traces
  are measured from a module's input and output stages)

## Context

The Multiband compressor turns each of three bands up or down on its own. Its card shows each
band's gain, so its trace needs three signed curves where other dynamics modules have one
curve of reduction. Splitting the output again and comparing it with the input's bands does not
give them back: the bands overlap around the splits, so a band's share of the output holds its
neighbours' gains as well. Measured on real recordings, that reading, and a least-squares fit of
the three bands to the output, were at times more than 10 dB off around hits.

## Decision

1. The module's trace takes the input stage and runs the function that sets the gains in the
   render itself (`multiband.band_gains_db`), not a second implementation. The render and the
   trace cannot differ, which is what decision 4 of ADR 0029 is for.
2. A trace may carry bands (`Trace.bands_db`, dB either way). Its overall reduction is then the
   most any band is turned down, so a reader of one curve still gets a true one. What the module does to
   all bands alike afterwards (its output gets the input's peak level) is not in the bands.
3. The other dynamics modules keep measuring from their two stages: their gain can be read back
   exactly, and their detectors live in the bundled filters.

## Consequences

- A trace costs a second band split and level measurement; no filter process.
- Another band-based module reports its bands the same way, and its gains must come from one
  function shared by the render and the trace.
- The browser draws the bands and never computes them.
