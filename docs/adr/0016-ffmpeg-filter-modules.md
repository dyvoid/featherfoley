# ADR 0016: Effects Modules on ffmpeg's Audio Filters

- **Status:** Accepted; item 7's hiding of controls that do not apply superseded by
  [ADR 0040](0040-module-card-controls-stay-in-place.md)
- **Date:** 2026-12-02
- **Amends:** [ADR 0011](0011-backend-effects-chain.md) item 10 (new effects), relates to
  [ADR 0012](0012-bundled-ffmpeg.md) (the bundled ffmpeg)

## Context

ADR 0011 item 10 decided that new effects are backend modules built on the bundled ffmpeg's
filters or on our own numpy/scipy DSP. The first set (Compressor, De-esser, Gate, De-noise,
Limiter, Bitcrusher) wraps ffmpeg filters, so the chain needs one way to run a filter and a rule
for what such a module may show the user. The chain also assumes that a module's output is as
long as its input (the trim view, the module view and the stage cache all line stages up
sample for sample), and some filters add delay or change the sample count at the end.

## Decision

1. **One runner.** `backend/fx/ffmpeg_filter.py` `run_filter(audio, sample_rate, graph)` pipes
   the planar audio as interleaved float32 through `ffmpeg -af <graph>` and reads float32 back,
   at the input's rate and channel count (mono, stereo, or N channels as an unordered layout).
   Stdin and stdout are fed and drained together, so a long render cannot deadlock on the pipe
   buffers. The executable is the one `[paths] ffmpeg` resolves to (ADR 0012), configured once
   when the API router is built.
2. **Length is a contract.** The runner trims or pads the result with silence to the input's
   length. A filter that delays the signal (lookahead, FFT frames) must compensate inside its
   graph; every module has a test that a click stays on its sample.
3. **Graphs are built from numbers.** A module's parameters are validated numbers and enum
   choices; its graph function formats them (clamped to the filter's own range, locale-free).
   Nothing a user typed reaches the command line.
4. **Failures are reported, never hidden.** A failed run raises `FilterError`; the chain turns
   it into `RenderError` with the module's label, and `/api/fx/render` answers 500 with that
   text. ffmpeg's own output goes to the log only.
5. **Wrappers speak audio, not ffmpeg.** Everything a user or a client sees (module and
   control names, units, tooltips, descriptions, error messages, the registry over the API)
   uses standard audio-engineering terms and units (dB, ms, ratios, Hz) and never names ffmpeg
   or a filter, nor follows a filter's option names or unitless scales. The modules convert
   (dB to linear, a knee width in dB to the filter's ratio). A pytest scans the registry text
   of every filter module for the tool's and filters' names.
6. **Layout.** Filter modules live in `backend/fx/ffmpeg_modules.py` (`FILTER_MODULES`) and
   register into `modules.MODULES`; the module contract (`ModuleDef`, `Params`, `num_field`)
   moved to `backend/fx/moduledef.py` so both module files import it without a cycle.
7. **Cards.** A filter module starts on a generated card. A parameter can carry `shown_when`
   (other parameters' values) so a control that does nothing in the current state is hidden
   rather than greyed out (DESIGN.md, Only what works now). Modules whose settings are hard to
   judge by ear alone get a designed card with live indicators (ADR 0017): the dynamics modules
   (Compressor, Gate, Limiter) each show their transfer curve with the sound's level on it, a
   gain-reduction meter and their gain reduction over the waveform, from a browser port of the
   filter checked against the backend render. The Compressor's card
   draws its transfer curve and its gain reduction from `web/src/editor/chain/compressor.ts`,
   a port of the filter's detector and gain computer (one-pole attack / release on the
   channel-averaged level, squared for RMS, the knee in the log domain). It matched the
   backend's applied gain within 0.003 dB on test material, so the indicators are what the
   render does, not an estimate; the port must change with the filter or its options.

### Compressor's Auto makeup

The filter has no automatic makeup, so the module computes it: a share (`AUTO_MAKEUP_SHARE`)
of the gain reduction the static curve (threshold, ratio, soft knee) gives a 0 dBFS level, sent
as the filter's makeup so it applies to the compressed part of the Mix only. Measured on two
synthetic test sounds (decaying noise hits, and modulated noise) at -18 dB 4:1, -30 dB 8:1 and
-12 dB 2:1: giving back the full reduction raised peaks by 5-19 dB and RMS by 5-13 dB; half
raised peaks of the hits by 3-6 dB and moved RMS by -2 to +2.5 dB. Heavier settings on
sustained sound end up quieter (a second check, on a sustained tone, measured -7.8 dB RMS at -30 dB 8:1). Not
auditioned: the share is a constant to be set by ear.

## Consequences

- Each filter module costs a process start and a pipe round trip per render of that stage:
  the Compressor measured about 40 ms on 5 s and 200 ms on 60 s of 48 kHz stereo (Linux
  container, 4 vCPU), in line with ADR 0011's figures. The stage cache keeps it to changes at or
  before the module.
- The filters were checked on the bundled build (9.0.2); a `[paths] ffmpeg` override pointing at
  an older build may lack a filter or an option, which shows as a render error naming the
  module.
- A designed card (for example a threshold line over the waveform) can replace a generated one
  later without touching the backend.
