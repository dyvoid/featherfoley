# ADR 0029: Audio Logic Lives on the Backend; the Browser Keeps Only Core Live Indicators

- **Status:** Accepted
- **Date:** 2026-12-06
- **Supersedes in part:** [ADR 0004](0004-integrated-audio-editor-and-loop-module.md) (decision 1's
  client DSP pipeline, and decisions 2 and 3 where they say the work runs in the browser),
  [ADR 0011](0011-backend-effects-chain.md) (decision 1's "runs the Create generators", and Engine
  swap item 6, the client tone filter for Variations),
  [ADR 0017](0017-live-parameter-feedback.md) (point 1, narrowed by decision 2 below)

## Context

ADR 0004 put all DSP in the browser. ADR 0011 moved the effects chain to the backend but left the
Create generators (Loop, Variations, Split), Trim silence and the dynamics cards' indicators in
the browser. Two problems followed:

- **Agents cannot reach them.** ADR 0013 makes every capability a command; logic that exists only
  in the browser has no command.
- **Logic is written twice.** The same algorithm exists in TypeScript and in Python: the WSOLA
  stretch (`timeStretch.ts`, `fx/pitch.py`), the EQ filter design (`audio/eq.ts`, `fx/dsp.py`),
  the fade curves, the dynamics modules' static curves and makeup, the clipper threshold, and the
  dynamics gain traces (TS ports of the filters the backend runs). Two copies drift.

A browser round trip to the backend for a small indicator (an EQ curve of 256 points, a 50 ms seam
window), measured 2026-12-06 with the backend rendering at the same time, 500 requests each:

| | median | p95 | p99 |
|---|---|---|---|
| Same machine (Windows desktop, i5-9600K) | 3-4 ms | 4-8 ms | 6-10 ms |
| Another machine over Wi-Fi | 13-17 ms | 31-87 ms | 88-161 ms |

Locally that is within one 60 Hz frame. Over Wi-Fi it is about a frame behind with occasional
hitches of several frames. Opening a new connection to the backend can stall about 2 s, so a
client must keep its connection open rather than open one mid-edit.

## Decision

1. **One implementation, on the backend.** Anything that produces or measures audio, or a result
   an agent could want, is written once in Python and reached through the command layer
   ([ADR 0013](0013-cli-first-agent-interface.md)). The Studio, the CLI and MCP all call it. A port
   that keeps a browser copy is not allowed.
2. **The one exception: core live indicators.** A browser may compute an indicator itself only
   when continuous dragging is the module's core interaction and the module is unusable without
   instant feedback (the EQ graph's nodes, the Clipper's threshold lines). Such code is a small
   pure function of the parameters and, at most, summary values of the audio reaching the module
   (its peak). It mirrors a named backend function and has a test that checks the two agree. It
   never touches audio samples. The cases that meet this: the EQ filter design and response
   curve, the Clipper's threshold, the Compressor's and Gate's static curves and Auto makeup, the
   De-esser's split and intensity mapping, and the fade curves drawn over the waveform.
3. **Everything else that is interactive goes through the backend.** An interaction that is
   occasional (moving Split cuts, Loop markers) or a view that is not driven by a drag (the seam
   view, the gain-reduction trace) asks the backend. Requests are coalesced: one in flight, only
   the latest waits behind it. Actions the user expects to wait for (Generate, Find, Trim silence)
   are backend commands.
4. **Gain-reduction traces are measured, not ported.** The backend derives a dynamics module's
   trace from its own cached input and output stages, so it is exact by construction and arrives
   with the settled render. The static curves stay live under decision 2.
5. **Static tables are data from the backend.** Ranges, option tables and format lists the browser
   needs are served once by the backend, not copied as constants.
6. **What stays in the browser** has no backend twin and is not a capability: playback and the
   live meter, the EQ graph's input spectrum, delta listening's subtraction, and drawing.

New features follow these rules; a feature that wants a browser-side computation names which
case of decision 2 it meets.

## Consequences

- The Loop, Variations and Split pages become clients of backend commands, and agents get those
  commands. Variations' output is no longer bit-identical to the browser version (different
  random source and float precision), so its check is golden tests plus listening, not a byte
  compare.
- The browser copies listed under decision 2 remain, each pinned by a parity test. Adding one is a
  decision to justify, not a default.
- Over LAN, backend-driven interactions lag about a frame and hitch occasionally; on the machine
  running the backend they do not.
- The e2e mock (`web/e2e/fixtures.ts`) gains the new routes.
