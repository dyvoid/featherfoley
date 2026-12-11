# Review Decisions Log

Findings that were reviewed and deliberately **not** fixed, or behavior that was confirmed as
intended. Reviewers (human or AI) should read this before reporting, and should not re-report
an item here unless they have new evidence that changes the reasoning. Add an entry whenever a
finding is rejected or an intended behavior is confirmed.

Format: what, decision, why. Newest last within each section.

## Intended behavior

- **Saving does not switch the Studio to the saved file** (supersedes the earlier "Studio switches
  to the saved file"). The Studio keeps its work; turning output into the edited file is the
  explicit "Replace source" ([ADR 0007](adr/0007-library-studio-tabs-and-studio-pages.md)).
- **Overwrite with a custom name replaces whatever file has that name** in the source folder, not
  just the source. That is what "Replace file if it already exists" means.
- **Deleting every file in a root does not mark them missing.** Trade-off of the offline-root
  guard: an existing-but-empty root that still has indexed files is treated as offline
  (unmounted drive). Remove the root from the library to drop its files.
- **An unreadable subtree is protected from "missing"**, not its whole root (a drive root always
  errors on e.g. `System Volume Information`).
- **Escape on a focused `<button>` on the Loop or Variations page goes back to the edit page.**
  Only sliders/checkboxes blur first.
- **Changing tokenization requires a reindex.** Existing `search_text` is not migrated.
- **A `-term` exclusion matches at the start of a word**, in the search text and the path: `-rain`
  drops "rain" and "raining" but keeps "train". Quoted phrases still match anywhere.
- **Removing a library folder keeps the files another configured folder still covers** (nested
  folders). Their stored `root` keeps naming the removed folder until they are reindexed.

- **The module picker's help icons are Tab stops**, inside the rows, as every Tip in the app is.
  The search box's arrows reach every module without them; Tab reaching the descriptions is how a
  keyboard user reads them.
- **The module picker scrolls the highlighted row into view with the native
  `scrollIntoView({ block: "nearest" })`**, not the chain's smooth helper: arrow presses in
  quick succession must not lag behind an animation.

## Rejected or deferred findings

- **Theoretical races in `save-edited`** (two concurrent saves picking the same free name).
  Rejected: single-user local tool; the realistic trigger (double submit) is fixed client-side.
- **Error messages include temp paths / ffmpeg stderr.** Rejected: local tool, no exposure.
- **`name=foo.wav.` produces `foo.wav.wav`.** Rejected: cosmetic; the UI strips `.wav`.
- **Custom names are sanitized silently** (stripped characters not shown before saving).
  Rejected: the real filename is shown in the status line after saving.
- **Linux `NAME_MAX` (255 bytes) with long multi-byte names.** Rejected: the target platform is
  Windows (UTF-16 limits); stems are already capped at 120 characters.
- **`compute_file_id` lowercases paths, so `Take.wav` and `take.wav` collide on Linux.**
  Rejected: matches Windows case-insensitive semantics, which is the target.
- **Stale index after a valid overwrite whose re-index fails.** Accepted: a rescan fixes it; the
  file itself is valid.
- **Leftover peaks JSON when indexing fails for a new file.** Rejected: harmless.
- **`sf.info` header parse runs on the event loop.** Rejected: header-only read, cheap.
- **Overwriting an existing file that has no user data copies the source's user data onto it.**
  Accepted as reasonable; not clearly wrong.
- **Stray punctuation left in the semantic query after `dur:` stripping** (e.g. `rain ( )`).
  Rejected: cosmetic, no effect on ranking worth the code.
- **Waveform palette is resolved once and doesn't follow a theme switch.** Deferred: dark theme
  is the default; pre-existing.
- **After Enter in the search box, Up/Down don't navigate until Escape or `/`.** Deferred:
  pre-existing, possibly intended (keeps typing context).
- **MCP `batch_search` over-limit error text is hidden by FastMCP** ("Error executing tool
  batch_search"). Accepted: the call still fails loudly instead of truncating silently.
- **The manual "enter a path" field has no placeholder.** Rejected (user decision): a hint
  inside that field confused more than it helped; it has an accessible name ("Folder path"),
  autofocuses, and sits next to Add/Cancel right after "or enter a path" was clicked.
- **Compact density keeps the kit's smaller controls (22–26px).** Intended: compact is an
  explicit opt-in for power users; the 28px floor in DESIGN.md applies to the default density.
- **Folder-tree chevrons and checkboxes are 15px.** Accepted: the whole tree row is clickable
  and the tree is a dense secondary navigator.
- **The library footer is a full-width bar.** Superseded the earlier "footer inside the
  results panel" decision: bars frame every screen (DESIGN.md Readability Rule 1).
- **Footer key hints are hidden below 960px.** Intended: the status message takes the room.
- **No visible cue on the Studio rack when it scrolls internally** (short windows). Deferred:
  the scrollbar and cut-off card edge show it; revisit if users miss controls.
- **The first-run scan-error screen has no Add folder control.** Intended: the fix is "Try
  again"; its Manage folders button opens the Folders dialog for changing folders.
- **"Play from best match" switch and "or enter a path" link are under 28px.** Accepted: text
  toggles in a bar, with label-sized hit areas; both are keyboard reachable (L18, L20).
- **The waveform readout strip stays in modules without markers (Tone & EQ, Variations).**
  Intended: hiding it would make the waveform jump in height when switching modules.
- **The "unsaved work" guard counts edits, not saves.** The amber dot, the Undo toast and the
  prompt on closing the page fire while the Studio holds edits, a loop, takes or a derived file,
  even right after saving them. Accepted: simple and on the safe side.
- **No "Saves as" filename in the Loop and Variations headers** (the wireframe had one). The
  output dialog shows the editable filename; the header stays uncluttered.
- **No 1–6 keys to audition takes** (proposed in the wireframe). They would clash with 1–4, which
  switch modules and pages from every Studio page.
- **The take cards draw the take with its pitch and volume curves, not over a faint outline of the
  source** (wireframe). Deferred: takes differ in length, so a shared time scale needs more work
  than it is worth now.
- **Download of several takes is one browser download per file**, not a ZIP. Browsers ask once per
  site to allow multiple downloads. Revisit if it gets in the way.
- **No hint when Save or Download is disabled** (no takes selected, no folder chosen). Rejected
  (user preference: no clutter): the button state, the "0 of 6 selected" count and the "Choose a
  folder" placeholder already say why.
- **The "edit changed" notice stays after the edit is changed back.** Accepted: conservative; the
  takes were made from a different edit object, and Regenerate is one click.
- **A second open before the first session reports its status gets no Undo.** Rejected: not
  reachable by hand (status lands in the same frame).
- **Hidden sessions keep their decoded audio and transport while Undo is offered.** Accepted:
  bounded to one extra session for ~8 s; their playhead loop is stopped.
- **Unchanged files with status `error` are decoded again on every scan.** Accepted: a retry is
  what fixes a transient failure (ffmpeg missing, file still being copied); a library with many
  truly corrupt files pays for it on each rescan.
- **Removing a library folder while a scan is running can leave some of its files indexed.**
  Deferred: the running scan still holds the old folder list. Remove the folder again, or
  rescan, once the scan is done.
- **The API does not check the `Host` header** (DNS rebinding could let a website read the
  library through `GET` routes). Deferred to the owner: a check would break deliberate LAN use
  (`--host 0.0.0.0`). Mutating routes are guarded by the `Origin` check, which accepts a
  same-origin page only when it is addressed by IP, so a rebound domain cannot mutate
  ([ADR 0008](adr/0008-lan-access-from-other-machines.md)).
- **`head` crossfade placement only loops cleanly on self-similar audio.** Intended and
  documented in `backend/fx/loop.py`; it is the last fallback after `pre` and `post`.
- **`find similar` with more than 300 favorites or tagged files over-fetches a fixed 4x.**
  Deferred: unlike the chunk search it cannot come back empty-handed in practice, as files are
  ranked whole.
- **File detail is built twice** (`GET /api/files/{id}` and MCP `get_sound`), as is the search
  hit in the save endpoints. Deferred: merging them changes the MCP payload; cross-module.
- **`docs/git-strategy.md` lists `eslint` for the web checks, but the repo has no ESLint.**
  Deferred to the owner: adding it is a dependency change.
- **A Studio render reaches another machine as scaled int16**, so a 24-bit or float download made
  there carries 16-bit resolution (relative to the render's peak, undithered). Deferred: the
  transfer format is the open LAN-bandwidth question in
  [ADR 0011](adr/0011-backend-effects-chain.md); the fix is an f32 render for the download only.
- **Each save from the Studio rebuilds the full-text index.** Deferred: a rebuild per save is
  fast at personal-library sizes, and batching it needs a dirty flag the next search honours.
- **A browser on the host itself that opens the LAN address is treated as a LAN client**
  (read-only). Deferred to the owner: widening "local" to the machine's own addresses moves the
  [ADR 0023](adr/0023-lan-clients-are-read-only.md) trust boundary.
- **Transcode and waveform decodes are not single-flight**: two requests for the same uncached
  file each run ffmpeg. Deferred: the transcode cache publishes atomically, so the cost is time,
  not a wrong answer.
- **A long playback stream holds the library file open on Windows**, so overwriting that file
  while it streams fails with a clear error. Deferred: no data is lost; stop playback and retry.
