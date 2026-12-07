# ADR 0009: Split Page and Zip Downloads

- **Status:** Accepted
- **Date:** 2026-11-30
- **Amends:** [ADR 0007](0007-library-studio-tabs-and-studio-pages.md) (Studio pages),
  [ADR 0006](0006-studio-output-encoding-via-backend-ffmpeg.md) (Download)

## Context

Dialogue often arrives as one long recording that has to be cut into one file per line. The cut
points are the pauses between lines, but lines also contain short pauses (breaths, commas), so a
naive silence split cuts inside lines. Any split must be reviewable before it is written.

Variations already outputs several files, and downloading them one by one triggers the browser's
"allow multiple downloads" prompt and scatters files. A Split produces many more.

## Decision

1. **A Split page**, a sheet over the edit page like Loop and Variations (key `5`). Its input is
   the edited sound, so trim, gain and EQ apply to every piece.
2. **Detection in the browser** (`web/src/editor/audio/split.ts`): a 10 ms RMS level envelope
   (loudest channel), computed once while the page is open; Threshold and Min Pause find the
   pauses, Min Piece merges short pieces (clicks, coughs) into the neighbour across the shorter
   pause, and Padding keeps room tone at the edges, never past the pause midpoint. Moving a
   slider only re-thresholds the envelope, so it stays live on long files.
3. **Internal pauses are handled by Min Pause plus review:** the waveform shows every cut;
   clicking one joins the pieces (and again to cut), as does Join next / `J`. Pieces can be
   auditioned alone (`P`). No speech model or VAD: it would be a new dependency, and pause length
   is what separates lines in practice.
4. **Several files download as one zip by default**, for Variations and Split alike. The zip is
   built in the browser (`audio/zip.ts`, stored, no compression, no ZIP64) from the files as each
   is already encoded (WAV in the browser, other formats through `/api/transcode`). A zip built
   in the backend was considered: it would need every file uploaded in one request, which runs
   into the 256 MB upload limit on exactly the long recordings Split is for, while audio gains
   almost nothing from deflate. The zip option is remembered per browser; Save to Library still
   writes one file each.

## Consequences

- No new dependencies and no backend changes.
- The whole recording is decoded into browser memory, as for every Studio page; very long
  sessions (hours) are bounded by that, not by the split.
- A zip over 4 GB is refused with a message; such downloads can be made without the zip.
- Keyboard contract: S2 and S12 extended, S18/S19 and P9/P10 added.

## Amendment (2026-12-02): cuts by hand

Pause detection is not always where a cut belongs (a line with no pause before the next, a
breath mid-word). Cuts can now be placed and moved by hand: double-click the waveform or Add cut
(at the playhead) adds one, dragging a cut line moves it, and a click on one removes it.
Dragging an automatic cut joins it and leaves a cut by hand where it lands. Cuts by hand split
the pieces exactly where they are, after the pause-based plan (`applyManualCuts` in
`web/src/editor/audio/split.ts`), so Min Piece never merges them away, and they get no padding.
They snap to the nearest zero crossing (within 5 ms) to avoid clicks at a cut inside sound; a
crossfade or a short fade at such cuts is not done. Drawn in `--primary` (user intent), the
automatic cuts stay in `--accent-3` (machine-proposed).

## Amendment (2026-12-07): planned by the backend

Under [ADR 0029](0029-audio-logic-lives-on-the-backend.md) decision 1, decision 2 above and the
`split.ts` named in the first amendment moved to `backend/fx/split.py`: the level envelope (cached
per sound and chain while the page is open), the pauses, the plan, cuts by hand with their zero
crossing snap, the piece names and the one-file layout, reached through `POST /api/fx/split` and
the `split_plan` and `split_write` commands. Moving a slider or dragging a cut asks the backend
again (one request in flight, only the latest waits behind it); a dragged cut line is drawn at
the pointer at once and the pieces follow when the answer arrives.
