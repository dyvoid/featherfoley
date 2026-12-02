# ADR 0011: Backend Effects Chain; Edit and Create Tabs in the Studio

- **Status:** Accepted
- **Date:** 2026-12-01
- **Amends:** [ADR 0004](0004-integrated-audio-editor-and-loop-module.md) (client-side DSP rack),
  [ADR 0007](0007-library-studio-tabs-and-studio-pages.md) (edit page modules, Create section),
  [ADR 0010](0010-soft-clipper-before-level.md) (fixed chain order, Normalize replaces Gain,
  client clip cache)

## Context

The Studio's edit page has two fixed modules, Trim & Gain and Tone & EQ, rendered in the browser by
`web/src/editor/audio/dspChain.ts` in a fixed order. We want an effects chain like a DAW device
chain: free order, modules that can be toggled, collapsed, dragged and selected, many more effects
(dynamics, reverb, modulation, ffmpeg filters), undo/redo, and chains saved and loaded as presets.
Applying a chain to a batch of files or a folder is a roadmap item, not part of this work, but the
design must not block it.

Batch, CLI and MCP use need the chain to run headlessly, so on the backend. Running it on both
sides (a client preview and a backend render) means two implementations of every effect that must
agree. Running it only in the browser leaves batch to a browser tab and keeps the effect library
small. The current client chain does not run live audio nodes: it re-renders buffers when a
parameter changes and plays the result, so a backend render is the same model plus a round trip.

Measured on a 4 vCPU 2.3 GHz Xeon container, 48 kHz stereo, median of several runs. Client:
current `applyDspChain` in Chromium. Backend: numpy/scipy (`sosfilt`) behind FastAPI, fetched
from Chromium over localhost into a `Float32Array`.

| Case | Client render | Backend round trip |
|---|---|---|
| 5 s, EQ 5 bands (48 dB cuts) + gain + fades + DC | 20 ms | 16 ms |
| 60 s, same | 218 ms | 149 ms |
| 600 s, same | 2388 ms | 2069 ms |
| 600 s, first 2 s window, EQ + clip | n/a | 25 ms |
| 5 s, + Pedalboard compressor and reverb | n/a | 80 ms (includes a naive clip) |

The backend EQ is 2-3x faster than the TS chain; for long files the cost is transfer (about
700 ms for 230 MB of float32 at 600 s), not DSP. Today EQ drags already apply on release only once
a render exceeds 50 ms (`EQ_LIVE_RENDER_MAX_MS`), which with a full EQ is anything past about 12 s,
so real-time feel exists only for short sounds now. LAN round trips were not measured.

## Decision

1. **The chain runs on the backend only.** The browser displays, plays, analyses (loop candidate
   search, spectra, level envelopes) and runs the Create generators (Loop, Variations, Split) on
   the rendered result. The client DSP chain is removed, not kept as a fallback. The browser keeps
   only display math it needs, such as EQ response curves for the graph.
2. **Module contract.** A module is `type`, `version`, a parameter schema (type, range, default,
   unit, scale) and a backend `process(channels, sample_rate, params)`, and declares whether it
   changes the length. The schema drives generated parameter UI; hand-built panels stay for
   modules that need them (the EQ graph).
3. **A chain is data:** `{version, region, modules: [{id, type, version, enabled, params}]}`. The
   same JSON is rendered by the Studio, saved as a preset, and later applied in batch. Old
   versions are migrated on load.
4. **Free order.** No fixed positions: the user decides where clipping, normalizing or fades sit.
   Gain, Normalize, Soft clip, Fades, Reverse, DC remove and EQ become separate modules, so
   "Normalize replaces Gain" (ADR 0010) goes away: they are two modules.
5. **Trim is not a module.** The crop markers define the source region the chain renders; the
   in/out times become editable fields, with Trim silence beside them.
6. **Stage cache.** Each module's output is cached by a hash of its upstream key, type, version
   and parameters, so changing module k renders k to the end only. Sources and stages share one
   byte budget (`[studio] fx_cache_mb`, default 1024) and one LRU order; a render touches its
   source, so abandoned sessions age out first, and the source being rendered is never evicted
   by its own request. Eviction only costs re-render time.
7. **Render API.** A source is registered once per Studio session (a library `file_id`, decoded
   on the backend at its own rate and channel count, or uploaded audio for local and derived
   sources); renders take the source and the chain and return planar float32, or int16 scaled to
   the render's peak (half the bytes, levels above full scale kept) for slow links; a newer render
   for the same source supersedes the older one.
8. **Studio layout.** Edit | Create tabs sit at the left of the row above the panel (see Layout
   shell below for why not a vertical rail); the rest of that row is the tab's toolbar. The panel
   under the waveform has a fixed height. Edit holds the module list on the left and the
   horizontally scrolling chain; Create holds three large buttons that open the Loop, Variations
   and Split overlays.
9. **Undo/redo** covers chain operations (add, remove, reorder, enable) and parameter changes, a
   slider drag being one step.
10. **New effects** are backend modules with curated parameters, built on the bundled ffmpeg's
    filters ([ADR 0012](0012-bundled-ffmpeg.md)) or written in numpy/scipy. Pedalboard was
    considered and rejected on 2026-12-02: ffmpeg stays required for decoding and encoding
    anyway, and without VST3 hosting (not wanted) Pedalboard's gain over ffmpeg filters plus our
    own DSP is small (similar speed on short files; its reverb is a basic Freeverb-style one).
    ffmpeg filter modules cost a subprocess and pipe per render, measured at 55-70 ms on 5 s
    stereo (`acompressor`, `aecho`, `chorus`, `afftdn`) and 250-550 ms on 60 s, Linux container.

## Consequences

- Every Studio edit needs the backend, which the app already needs for everything else. Over LAN
  ([ADR 0008](0008-lan-access-from-other-machines.md)) each render pays network latency and
  transfer; a smaller transfer format may be needed there.
- The existing modules are ported to Python and must sound as they do now: their tests compare
  against the current TS output before the TS chain is removed.
- Normalize and soft clip depend on the whole rendered sound's peak, so a playhead-first partial
  render cannot be exact for them. Not built; the stage cache keeps late-module tweaks fast even
  on long files.
- Work lands in milestones FX1-FX4 (see [Roadmap](../ROADMAP.md)), each evaluated before the next. Saving and loading chains, new effects and batch apply are roadmap items outside the milestones.

## Engine swap (FX2)

Decided when the Studio moved onto the backend chain:

1. **Sources.** Library files and dropped local files are decoded by the backend with ffmpeg, at
   their own rate and channel count (`/api/fx/sources/library`, `/api/fx/sources/file`), and the
   browser takes its copy of the source from a render with no modules. The browser no longer
   decodes, so a 44.1 kHz file stays 44.1 kHz in the Studio and in saves instead of taking the
   sound card's rate, and formats the browser cannot decode (AIFF) open. Rendered audio (Replace
   source) is uploaded as float32.
2. **Renders coalesce.** One render is in flight per session and only the latest settings wait
   behind it, so a slider or EQ-node drag follows at round-trip speed; the old pacing (apply on
   release above 50 ms) is gone. Settings that do nothing (untouched modules, a trim alone) are
   not sent: the browser slices the source itself. While a render is pending the stage is
   `aria-busy`, and after 0.3 s it shows "Rendering…".
3. **Transfer format by host:** float32 when the page is opened on the backend's machine, int16
   scaled to the peak from other machines. To be confirmed with LAN measurements
   (`web/scripts/fx-bench.js`).
4. **Trim view.** The Trim & Gain waveform shows the edited sound between IN and OUT and the
   source, dimmed, outside them (fades are already in the edit). The earlier view, the whole file
   processed with clip and normalize levels taken from the trimmed part, does not carry over to
   a free-order chain.
5. **Soft clip display.** The threshold lines stay (the clip module reports its threshold, gain
   and normalize report their scale). The faint unclipped ghost is dropped until selected-module
   overlays (FX4), since it needs the audio before the clip stage as a second transfer.
6. **Variations keeps a client filter.** Its per-take tone EQ runs in the browser after pitch and
   time-stretch (`audio/eq.ts` `applyEq`, the same biquads the EQ graph draws), so takes need no
   uploads. The client chain itself (`dspChain.ts`, `clipper.ts`) is removed.

## Layout shell (FX3)

1. **Horizontal Edit | Create tabs, not a vertical rail.** The row above the panel (today's
   module switch, Reset, and the Create buttons) stays anyway, so tabs at its left cost no extra
   height, while a rail would take width beside the chain's module list. The rest of the row is
   the tab's toolbar: the module switch and Reset now, chain actions (add module, save / load)
   later. `C` switches tabs (Keyboard Contract S20).
2. **Fixed panel height: 384 px**, the tallest panel (Tone & EQ's graph) measured at 1280-1920 px
   wide; Trim & Gain needs 222-243 px (436 px where its cards wrap, at 1280 px). The waveform
   takes the remaining height. The existing 50vh cap still applies, and the panel scrolls beyond
   it, so short windows keep a usable waveform.
3. **Trim is the waveform's.** The IN / OUT markers show on the edit page whichever module or
   tab is in front; their times are editable fields in the stage bar (S21), with Trim silence and
   Full length beside them. The Trim & Gain card loses its trim sliders, and its Reset leaves the
   trim alone. The module keeps its name until the chain replaces it (FX4).
4. **Pages over the tab they opened from.** Loop, Variations and Split open as before, over the
   Studio; Back (formerly "Back to edit") and Escape close them, and the tab behind is the one
   that was in front. The Create tab's three buttons open them (the 3 / 4 / 5 keys were dropped: the Studio was too keyboard-centric).

## Chain model and UI (FX4a)

1. **The chain document** is the trim, an ordered list of modules (type, version, enabled,
   parameters in the backend's names) and the Output fader (`output_gain_db`, applied after
   every module and not cached as a stage). Undo/redo covers all of it; edits of one control
   within 600 ms are one step. Which module is selected and which cards are collapsed are view
   state, not undone. A new chain is empty.
2. **Generated cards.** The registry's parameter schema decides the control: numbers are knobs
   (`DsKnob`, built from kit tokens since the kit has none; scales linear, log, or "quad" for fine
   control near zero, used by fade times, now capped at 60 s), booleans switches, choices
   segmented groups (with display labels, e.g. fade curves S-curve / Fast attack / Linear). A
   parameter can offer presets (Normalize: -0.1 / -1 / -3 / -6 dBFS). Cards are as wide as their
   controls: knobs fill columns of three, switches and choices stack in columns of their own;
   collapsing uses the library's panel button and edge tab. The EQ keeps its graph card; its global switch is the module's on/off. The
   e2e mock serves a committed snapshot of the registry (`web/e2e/fxModules.json`), and a pytest
   fails when it drifts.
3. **Modules.** Trim & Gain is split into Gain, Normalize, Clipper (soft or hard by its knee,
   hence not "Soft clip"), Fades and Reverse. DC remove
   moves into a **Utility** module with polarity per channel, swap and stereo width (0% is mono).
   A new EQ has only its Mid band on.
4. **Output.** The list ends in a pinned Output row; the Output strip stays at the right end of
   the chain row: the fader, and a live meter of what the Studio plays (per channel, from a
   splitter tap in the transport after its analyser, so takes and pieces are metered too), with
   the rendered output's peak as a tick and readout while stopped. Without a module view (FX4b), the waveform always
   shows the chain's result, and the clip threshold lines and fade curves are not drawn.
5. **Edit / Create** are the kit's underline tabs, a level below the Library / Studio folder
   tabs, in the same primary accent (selection is user intent); a click or C switches them (1 / 2 were dropped).
6. **Reset** is double-click or Ctrl/Cmd+click on knobs, faders, EQ nodes and band sliders.

## Module cards (FX4c)

1. **Designed cards for the built-in modules**, generated ones only as the fallback (modules
   wrapped later). The registry stays the one source of ranges, defaults, units and now help
   texts (each parameter's `description`); a card decides the layout and adds what a schema
   cannot: the Clipper's curve, fade-curve previews and the envelope over the sound, the
   correlation meter. Cards are registered by type (`web/src/editor/chain/cards/`).
2. **Every module reports its level** going in and out (`in_peak`, `out_peak`) with each render,
   cached with its stage; Utility adds stereo correlation and the side / mid ratio, in and out.
3. **Tooltips** are drawn in the page body at a fixed position (`components/Tip.tsx`), so the
   chain's scrolling cards cannot clip them; a pytest requires a description on every
   parameter of the generated-card modules.

## Module view (FX4b)

1. **Stage renders.** `ChainSpec.stop_after` renders through one module (its output; a bypassed
   module's output is its input) without the output fader. The stages come from the cache the
   full render filled, so a module view costs transfers, not processing.
2. **One request at a time per session**: the chain's output first, then the selected module's
   output and its input (the stage before it, or the trimmed source for the first module). A
   newer edit or selection drops the remaining view requests, so the server never supersedes
   one of the Studio's own.
3. **The waveform shows the selected module's output** with its input drawn faintly behind it
   where it reaches further (filled columns, like trimmed-away audio), and the overlays that are only exact there: the Clipper's threshold (at its
   own scale) and the Fades module's curves. A Module / Final output switch in the waveform's
   bar ("Showing <module> output | Final output") flips the waveform to the final output while
   the module stays selected, and sticks across selections (view and selection are separate:
   a button that deselected the module to show the result got in the way of tweaking it).
   Output selected (the default) shows the chain's result. Playback is always the
   result.
4. **The EQ's input spectrum** is its real input while it is selected, and the playhead maps
   through the Reverse modules between it and the output.


## Memory of renders in the browser

Every render's audio is a full-length copy, and the module view adds two renders and their
waveform composites. React keeps memoized callbacks from older renders alive, and V8 gives each
closure its whole render's scope, so those old renders' copies stayed reachable: a 2-minute file
held ~1.1 GB of audio after a handful of edits, and long files ran out of memory ("Array buffer
allocation failed"). The Studio now empties superseded channel lists (the list, not the channels)
after each commit, once nothing shows them; an owner that needs a list beyond its render (Replace
source) copies the list. Steady state is the current copies only (source, output, module view
output / input, the waveform composites, the loop bake), and an e2e test guards against growth.
Renders decode as views over the response body, not copies. Still full copies: the waveform
composites of the trim view (the edit placed in the source) and the loop bake, which runs on the
edit page too; worth trimming if long files stay tight.

## EQ at low sample rates

The chain runs at the source's own sample rate (saves keep it), unlike a DAW, which resamples a
file to the project rate first. On a low-rate file (8 kHz: Nyquist at 4 kHz) the EQ only has the
band below Nyquist. Decided (2026-12-02): keep the native rate and make the UI honest, rather
than processing at a fixed 48 kHz (which would change every output's rate for an edge case).
The graph's curves stop at Nyquist and the area above is dimmed (a digital filter's response
repeats there, so drawing it showed images of a bell). Band frequencies are limited to where the
filters act, the same limits the backend applies: 45% of the sample rate for the tone bands,
48% / 49% for the high- / low-pass (`eqMaxHz` in `web/src/editor/audio/eq.ts`, mirroring
`backend/fx/dsp.py`). Nodes, pills and readouts show that frequency, and edits stop at it. Not
addressed: the RBJ designs cramp near Nyquist (a bell narrows and skews close to it).

## Pitch module

Added 2026-12-02: `pitch` (Semitones ±24, Fine ±100 cents) shifts the pitch **without changing
the length**. A varispeed (tape) mode was considered and rejected for now: it would be the first
module to change the length, and the trim view and module view assume a module's output is as
long as its input.

**Engine: WSOLA** (`backend/fx/pitch.py`): resample by the pitch ratio (scipy `resample_poly`),
then stretch back to the original length with waveform-similarity overlap-add. The stretch is the
Variations generator's (40 ms Hann frames, ±10 ms phase search, offsets shared by all channels),
with every offset searched and frame centres mapped instead of frame starts.

**Rubber Band was evaluated and not used.** Measured in the cloud container through ffmpeg 6.1's
`rubberband` filter (librubberband as Ubuntu ships it), on synthetic signals, against WSOLA:

| Test | WSOLA | Rubber Band (filter defaults) |
|---|---|---|
| Energy on the expected harmonics, harmonic tone, +12 / -12 / +7 / -5 st | 1.00 / 1.00 / 1.00 / 1.00 | 1.00 / 0.59 / 0.96 / 0.41 |
| Same, a four-note chord, +12 / -12 / +7 / -5 st | 1.00 on all | 0.94 / 0.45 / 0.94 / 0.54 |
| Clicks (11 ms bursts): time above 10% of peak, ±12 st | 7-15 ms | 20-42 ms |
| Clicks: onset shift | within 0-10 ms | 9-29 ms early or late |
| 60 s stereo render | 0.7 s | 3.8 s (with `pitchq=quality`) |

`pitchq=quality` was worse on tones than the defaults. These are test signals, not listening
tests, and one ffmpeg build; Rubber Band would also have added an ffmpeg capability check per
machine and a subprocess per render. Worth a re-test with listening on real material and a newer
build (its R3 engine) before reconsidering. WSOLA's known weak spot remains: dense, noisy or
polyphonic material can sound grainy or doubled at large shifts. Formant preservation is not
offered (WSOLA cannot do it).
