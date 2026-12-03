# ADR 0018: De-esser and Gate Wrappers

- **Status:** Accepted
- **Date:** 2026-12-03
- **Relates to:** [ADR 0016](0016-ffmpeg-filter-modules.md) (filter modules speak audio terms;
  dynamics modules get live cards), [ADR 0017](0017-live-parameter-feedback.md)

## Context

ADR 0016 wraps ffmpeg's audio filters in modules whose controls use audio units. Two filters in
batch 1 do not map onto such units directly:

- The de-esser's three options (intensity, maximum reduction, frequency) are unitless 0..1
  values. Reading the filter's source and sweeping it on the bundled build (9.0.2) showed that
  its frequency is the coefficient of a one-pole split (the part above it is what gets turned
  down) applied on alternate samples, that its effect depends on the sample rate (at 96 kHz the
  highest setting reaches about 4.7 kHz; below 44.1 kHz its rate scaling is inverted, so at
  22.05 kHz it reaches about 1.2 kHz), and that its detector reads sample-to-sample differences,
  so the same sound triggers it far less at higher rates (at 96 kHz an intensity that took
  13 dB off test sibilance at 44.1 kHz took 0-3 dB).
- The gate's RMS detection squares the level and applies its ratio and knee to the squared
  value, so in that mode a ratio of 2 expands like 3:1 and the knee is half as wide in dB.

## Decision

1. **The de-esser runs at a fixed reference rate.** Its graph relabels the samples as
   `DEESS_REF_RATE` (44.1 kHz) around the filter and back (a relabel, not a resample: samples
   and length are untouched), so one measured table serves every rate. Frequency is a control
   in Hz: `DEESS_FREQ_TABLE` holds the -3 dB crossover of the split at the reference rate for
   the filter's option, measured with noise through the split at full de-essing (FFT transfer
   function, 32768-point segments); for a crossover of X Hz at rate sr the module looks up
   X * 44100 / sr in it, interpolated in log frequency. The table ends where the split stops
   behaving like a crossover (option 0.91, about 8.4 kHz), so at low sample rates the highest
   settings are out of reach: the module uses the highest it can and reports it (`frequency_hz`
   in its info).
   Tones through the module at 1 and 4 kHz came out 3 dB down within 0.75 dB at 44.1, 48 and
   96 kHz (a pytest).
2. **De-esser Intensity is a percentage of the detector's sensitivity in dB**, spread over
   `DEESS_INTENSITY_SPAN_DB`, plus `DEESS_RATE_COMP_DB` per decade of rate above the reference
   (the differences shrink with the rate). On test sibilance (5-9 kHz noise bursts at -24 dB RMS
   over a 150 Hz buzz) the reduction at a given Intensity then agreed within about 1.5 dB at
   44.1, 48 and 96 kHz (before: 13 dB against 0-3 dB). 0% is off. Max reduction is the filter's
   own scale in dB (0..48). Listen to removed is the filter's output of what it takes out.
3. **The Gate detects peaks.** Its ratio and knee then act on the level in dB as labelled, the
   gate opens on every peak, and the knee reaches 18 dB (in RMS mode the filter's knee limit
   would allow 9). Ratio, Range and Knee are converted to the filter's linear values; makeup,
   link (average of the channels) and mode (downward) stay at the filter's defaults.
4. **The Gate's card is a port**, as the Compressor's is (ADR 0016 item 7):
   `web/src/editor/chain/gate.ts` runs the filter's detector and gain computer with the
   module's options. Against backend renders of decaying stereo noise hits over a -60 dB floor,
   per sample at four settings (knee 0 to 18 dB, ratio 2 to 20, range 30 to 80 dB, attack 0.1 to
   50 ms), it matched the applied gain within 0.00001 dB. The dynamics cards share the trace
   machinery (`chain/dynamics.ts`) and the curve, meter and marked moment
   (`chain/cards/DynamicsParts.tsx`); each module brings its settings and trace function.

5. **The De-esser gets a live card too.** Its settings are hard to judge by ear alone, like the
   dynamics modules'. `web/src/editor/chain/deesser.ts` runs the filter's per-sample arithmetic
   at the module's options (and copies its Hz and Intensity mapping; a pytest checks the copy);
   against backend renders at 22.05, 44.1, 48 and 96 kHz, three settings each, its output matched
   to float32 precision. The card shows the spectrum of the sound reaching it with the band above
   the split, and what comes out at the moment shown, drawing the split as a one-pole crossover at
   its measured -3 dB point (an approximation of the filter's alternating-sample split; the
   reduction amounts are exact). Listen to removed stays a parameter of the module but has no
   control on the card: auditioning what a module takes out belongs to a control every card can
   share.

## Consequences

- The de-esser's time constants are per sample at the reference rate, so at 96 kHz it reacts
  about twice as fast in milliseconds as at 48 kHz. Its controls have no times, so nothing
  shown is wrong, but it may sound different by rate.
- Above 96 kHz the rate compensation reaches the filter's own limit before 100% (at 192 kHz
  from about 70%), so the top of the Intensity control does no more there.
- The split's coefficient also shrinks with the sample's level (the filter scales it by
  1 - |sample|), so on loud material the effective crossover moves down on peaks.
- Nothing was auditioned: defaults (Intensity, Max reduction, Frequency; the Gate's threshold,
  ratio, range and times) and `DEESS_INTENSITY_SPAN_DB` are to be set by ear.
- A filter update that changes either filter's arithmetic invalidates the table or the port;
  the sweep and the port check must be rerun.
