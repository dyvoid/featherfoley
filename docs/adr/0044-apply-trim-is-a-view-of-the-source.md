# ADR 0044: Apply Trim Shows the Kept Part as Its Own Waveform

- **Status:** Accepted
- **Date:** 2026-12-27
- **Extends:** [ADR 0011](0011-backend-effects-chain.md) (trim is not a module; the trim view)

## Context

Often only a small part of a long file is wanted. The edit page always draws the whole source, so
after a trim the kept part can be a sliver at one edge: working on it means zooming in, Fit and
double-click go back to the whole file, and the ruler counts from the file's start while the
transport counts from the part's. Loop, Variations and Split already show only the edited sound.

The effects chain only ever processes the trimmed region, so this is about what the edit page
shows. It does not change the sound.

## Decision

1. **Apply trim is a view onto the source, not new audio.** The chain document gets an applied
   part, a `[start, end)` range in source frames, and the IN / OUT trim is measured inside it.
   Nothing is written, copied or uploaded, and the modules stay. The backend still gets one
   `region` in source frames, so it, the chain file, the CLI and MCP do not change. Like the trim,
   the applied part is not saved with a chain.
2. **The button sits inside the Length box**, after "Length x of y": a primary button labelled
   "Apply trim", visibly smaller than every other button in the bar (20 px high in the design). It
   shows whenever the box does, which is when something is trimmed off. This is a deliberate
   exception to DESIGN.md's 28 px control floor, so its clickable area fills the box's full height.
   Tooltip: "Make this part the whole waveform. The file on disk is not changed."
3. **Afterwards the page looks like a freshly opened file.** The part fills the waveform with
   nothing dimmed, the ruler starts at 0, Fit and double-click fit the part, IN is 0 and OUT is
   its length. The Length box and Full length are gone because nothing is trimmed.
4. **Trimming further works the same way.** Moving IN or OUT inwards brings the box back,
   measured against the part ("of" the part's length), with Apply trim in it. Full length then
   goes back to the whole part, not the whole file. Trim silence searches inside the part.
5. **The search match moves with the part.** Its band and Trim to match show only while the match
   lies at least partly inside the part, clipped to it, and not when it covers the whole part.
6. **Show whole file** is a ghost button in the Studio's top row, beside Show in Explorer, present
   only while a part is applied. It is the way back and the sign that there is more of the file.
   It brings back the whole source with IN / OUT around the part as currently trimmed, so the trim
   can be widened and applied again, and it keeps the modules. It works for every kind of source,
   and from other machines, since it writes nothing.
7. **Undo:** Apply trim and Show whole file are one step each.
8. **Keyboard:** the button is a normal Tab stop with the `--focus-ring`. It disappears when used,
   so focus must be moved on purpose, to a place where Space still plays and Tab goes on from the
   bar. Neither button gets a shortcut.

## Alternatives

- **A "zoom to selection" button** gives nearly the same picture for much less work, and IN / OUT
  can still be dragged outwards. Rejected: Fit returns to the whole file, the ruler keeps the
  file's times, and the rest of the file stays in the way.
- **Rendering the part to a new Studio source**, as Edit does for a loop or take. Rejected: it
  clears the chain, loses Show in Explorer and the place in the source that exports carry
  ([ADR 0027](0027-carry-source-metadata-into-exports.md)), and can only be undone while its toast
  shows.
- **Applying when a marker is released.** Rejected: the waveform would jump while the trim is still
  being adjusted.
- **Undo as the only way back.** Rejected: it would also undo every edit made after applying.

## Consequences

- Two frames of reference now exist: the source's and the part's. Everything the edit page draws,
  seeks or types is in the part's; the chain's `region`, the rendered region and an export's place
  in the source stay in the source's. Convert in one place (`web/src/editor/chain/model.ts`), not
  at each use.
- The part is held in frames. The trim is held in milliseconds, so converting it on apply must
  resolve to the same region, or the sound shifts by a few samples and renders again.
- Loop points must survive applying and going back. `applyRender` in `StudioView.tsx` resets them
  when the trim's milliseconds differ from the last render's, which they will although the region
  is the same: compare the region instead. Otherwise the loop is lost at the next module edit.
- The silence search (`POST /api/fx/sources/{id}/silence`) covers the whole source today and needs
  a range. `resolve_region` in `backend/fx/region.py` already searches inside a window; reuse it.
- Other places that assume the source's frames: the overlays placed at a module view's region
  (ghost, gain reduction, delta), the playhead of the live EQ and dynamics displays, seeking and
  the output dialog's trim summary.
- The bar's left group gets wider, so its view and zoom controls wrap to a second row in a wider
  window than before. Check the common window sizes.
- The waveform's composites only need to cover the part, which saves memory on long files.
- Needs Keyboard Contract rows with tests (the button, where focus goes, both undo steps, S21's
  times inside a part) and a line in DESIGN.md for the small button.
