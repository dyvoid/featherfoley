# ADR 0038: The Hit Finder Is a Read-Only Command Beside Split, on the Envelope

- **Status:** Accepted
- **Date:** 2026-12-20
- **Builds on:** [ADR 0013](0013-cli-first-agent-interface.md) (one command layer for CLI and
  MCP) and [ADR 0029](0029-audio-logic-lives-on-the-backend.md) (one implementation, on the
  backend).

## Context

Agents work with takes that hold many hits: a run of footsteps, twenty knocks, a set of
impacts. To pick or cut one they need where each hit starts and ends. `analyze`'s onsets are
spectral-flux frames, about 20 ms coarse, with no end and no level: fine for counting, wrong for
cutting. Split ([ADR 0009](0009-split-page-and-zip-downloads.md)) cuts at pauses, with settings
made for dialogue (minimum pause, merging short pieces), and writes files.

Two shapes were weighed: a "by hits" mode on Split, or a command of its own. A mode on Split
would leave most of its settings without meaning for hits and tie a measurement to a writer.

## Decision

1. **`hits` is its own read-only command** (CLI `featherfoley hits`, MCP `hits`), in the
   analysis commands, taking several sounds per call with an error per sound, like `analyze`.
   It writes nothing; a hit is cut out with `fx render --start/--end`, which already exists.
2. **One detector, on the envelope `analyze` reports.** Hits are found on the same RMS level
   curve as `envelope` (`analysis.level_curve`): a hit is a peak that rises far enough above the
   quietest point since the previous one (the first: above the sound's floor), or that jumps
   sharply on a ring that is still falling, at least a minimum gap after the one before. Only
   the rise before a peak counts, so the next hit may land before this one has died away.
   Its end is where its level stays the tail drop below its own peak, or the next hit's start.
   The detector lives in `backend/hits.py`; its tunables are the constants at its top.
3. **Times are sample-accurate cut points.** The envelope gives a hit's place to the hop; the
   start is then found on the samples (the first one over the start level) and moved back to the
   zero crossing before it, never forward into the attack. The end moves to a nearby zero
   crossing, never past the next hit's start. Cutting at these times does not click and does not
   clip an attack.

## Consequences

- Split and `hits` are two planners of where to cut. They answer different questions (pauses in
  speech, hits in a take) and share no settings; a later "write each hit" or a Studio view of
  hits should call `backend/hits.py`, not grow a third.
- Tuning the envelope's window (`ENVELOPE_WINDOW_S` in `backend/analysis.py`) moves both
  `envelope` and `hits`: they are meant to agree.
- Hits closer together than the minimum gap read as one; very soft hits under the loudest by
  more than the range set in `backend/hits.py` are left out, so a take's bleed and room tone are
  not listed.
