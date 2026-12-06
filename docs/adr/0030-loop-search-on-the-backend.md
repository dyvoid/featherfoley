# ADR 0030: Loop Search on the Backend, With the Length Taken From the Source

- **Status:** Accepted
- **Date:** 2026-12-06
- **Supersedes in part:** [ADR 0004](0004-integrated-audio-editor-and-loop-module.md) (decision 2:
  the Web Worker loop-point search). Follows [ADR 0029](0029-audio-logic-lives-on-the-backend.md).

## Context

The Studio's loop finder ran in a Web Worker (`search.ts`) and only judged the seam: it scored the
run-up before a start against the run-up before an end with an uncentred correlation of level
envelopes. Measured on the shared test audio, every candidate in a file scored within a few points
of the others (about 0.78-0.89), so the ranking was close to random, and the loop length came out
wherever a slightly better seam happened to fall above "Min loop length". On sources made of exact
copies, the old search did find the period; on real ambiences it offered short loops (2-30 s) out
of 300 s recordings without a reason for that length.

## Decision

1. **One implementation, in Python** (`backend/loop_search.py`), reached by the Studio through
   `POST /api/fx/loop-candidates` with its source and the chain it is showing. The backend renders
   that chain (normally a stage-cache hit) and searches its output, so suggestions refer to exactly
   the audio on screen; the response carries its frame count so the Studio can drop a result for
   audio that changed meanwhile. The browser copy is removed. Zero-crossing snapping is not part
   of the search: the Studio applies its own snap setting when a suggestion is chosen.
2. **Features:** band levels in dB (log-spaced bands) per hop, from overlapping blocks so the same
   audio a fraction of a hop apart still measures the same. Frames well below the file's level are
   floored and do not count as sounding. The hop grows with file length times the longest allowed
   loop, which bounds the scan's cost.
3. **Join cost** of a loop: the mean band-level difference between the audio around its start and
   the audio around its end, on both sides of the wrap (one side at the file's edges), over the
   page's "Search window" each way; only joins in sounding audio count.
4. **Repetition first.** Per lag, the mean-centred levels are correlated over one whole period, so
   a period is only claimed where the source holds two full copies. A lag that correlates strongly
   and clearly above the lags around it means the source repeats; the first suggestion is its
   fundamental (a whole fraction of the strongest lag that repeats nearly as strongly), not a
   multiple.
5. **Otherwise the length is a preference, not a measurement.** The suggestions are the longest
   loop that still joins cleanly (within a margin of the cleanest join), then the cleanest join in
   each of several log-spaced length ranges, so short, medium and long loops are all on offer.
   Suggestions of nearly the same length are dropped.
6. **Maximum length** is `[studio] loop_max_length_s` in `config.toml`; -1 lifts it, and a loop can
   then span the whole sound. No UI sets it. The page's "Min loop length" stays the lower bound.
7. **Score** (the chip's percentage) compares a join with the sound's own change from one frame
   to the next: a join no worse than that scores 100%, and the score falls off with the excess.
   It is comparable across files of the same kind, unlike the old correlation.
8. **Fine stage:** the movable end of each suggestion is aligned by waveform correlation on a
   low-passed, decimated signal over the coarse hop, then sample by sample. Fixed-end mode moves
   the start; pair mode moves the end, or the start when the end sits at the file's end.
9. **One-shots:** when nothing repeats and less than a set share of the sound is audible (a short
   sound padded with silence), there are no suggestions and the response says why.

## Consequences

- Loop search needs the backend, like every Studio edit since ADR 0011. It has no streaming
  progress; the Studio shows an indeterminate bar while it runs.
- On the shared test audio the tiled files' periods come out sample-exact in both modes; long
  ambiences get a spread of lengths up to the cap. A one-shot with a long decaying tail can still
  get low-scoring suggestions; the score shows it.
- A loop that is exactly the whole file (start 0, end at the end) is not judged: with no audio
  before the start or after the end there is nothing to compare. The longest suggestion is the
  whole sound minus one search window at one end.
- ADR 0029 asks for capabilities to be commands for the CLI and MCP; loop search is an HTTP route
  for the Studio only until a command for it is wanted.
- Tunables are constants at the top of `backend/loop_search.py`; the only setting is the maximum
  length.
