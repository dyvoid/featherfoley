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

## Amendment (2026-12-23): joined pieces stay listed

A join used to turn two pieces into one, which hid what had been joined and could only be undone
on the waveform. The plan now has two levels, in `backend/fx/split.py` for every interface:
**rows** (the ranges listed) grouped into **pieces** (the output files). The Studio calls a row a
piece and an output a file; in the CLI and MCP a piece stays one output file, so numbers and names
keep their meaning, and it lists its `ranges`.

- Joining only groups rows. A file runs from its first row to its last with the pauses between
  them, so what is exported did not change.
- Files are worked out first (joins, then Min Piece merges), then the rows inside them. A merge
  for length is not a join and stays one row.
- A cut by hand can be joined and is then kept as the edge between two rows. A cut by hand in a
  joined pause takes over from that join. This replaces "a click on one removes it" as the only
  way to join there; the click still removes it.
- An automatic cut that is dragged is `moved`, not `joined`, so it makes no group. This replaces
  "dragging an automatic cut joins it" in the 2026-12-02 amendment.
- A file's name and left-out mark sit on its first row, so unjoining does not move them.

## Amendment (2026-12-23): short pieces merge before joins

Min Piece merges now come before joins, not after them as the amendment above says. With joins
first, joining a piece that held a merged short sound could move that sound to the other side
and leave two files. Now joins and moved cuts act on the pieces the list shows: joining two
always gives one file with both whole. Exports differ only where a short sound sits beside a
join or a moved cut. A join at a cut that a merge already covers does nothing until that cut is back.
