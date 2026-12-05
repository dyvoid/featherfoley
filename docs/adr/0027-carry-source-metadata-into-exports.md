# ADR 0027: Carry Source Metadata Into Exports; Loop Points and Split Markers in WAVs

- **Status:** Accepted
- **Date:** 2026-12-05

## Context

Every export dropped the source's metadata (the encoder runs with all metadata stripped), so a
saved edit lost its description, originator and recording details, and the re-index found nothing
of it. Loop exports carried no loop points, so a sampler or game engine played them as one-shots.
ffmpeg's WAV writer cannot help: it writes a few bext text fields but no iXML or `smpl`.

Metadata describes the source. After a trim the description can name sounds that are no longer
in the file (a recording tagged "frogs, trucks" cut down to the frogs), while who recorded it,
when and for which project stay true.

## Decision

1. **One RIFF/RF64 chunk walker and writer**, `backend/riff.py`. The metadata reader
   (`metadata.py`) and the export path both use it; the writer inserts chunks before `data` in the
   file the encoder wrote and replaces chunks of the same id.
2. **The export names its source.** `POST /api/transcode` and `/api/library/save` take
   `source_file_id`, `source_start_s` (where the output's first sample sits in the source) and
   `loop`; `save-edited` takes `source_start_s` (its `loop` keeps adding the "loop" tag when left
   out, but writes loop points only when given); CLI and MCP render pass the source path and the
   chain's region. A loop with no library source still gets its loop points. `transcode_file` takes a `SourceLink` and does the rest
   (`backend/export_metadata.py`), so every caller gets the same result.
3. **Provenance is always carried; content only at full length.** Content is the bext
   description, the iXML elements listed in `IXML_CONTENT_TAGS` (description, keywords, category,
   notes, user text and the like) and the description text tag. It is carried only when the
   output starts at the source's first frame and lasts as long; a trim at either end, a split
   piece or a loop drops it. Everything else (originator, dates, coding history, UMID, project,
   scene, take, library) is carried as is.
4. **bext time reference** moves by the output's start in the source and is scaled to the output
   rate, so it points at the same moment. An output whose place in the source is unknown (`start`
   omitted: a reversed edit, or audio that replaced the Studio's source) gets 0. The rest of iXML
   is copied as it is, including its own timestamp and rate fields.
5. **bext version 2 loudness values** describe the source's level, which effects change: the
   chunk is written as version 1 with those bytes zeroed (reserved in version 1).
6. **Loop exports** (`loop`) to WAV get an `smpl` chunk: one forward loop over every frame of the
   encoded file, read after encoding, so a rate change is covered.
7. **FLAC, MP3, Ogg and Opus** get `description` (by the same full-length rule) and `originator`
   as text tags, from the source's bext. Only a WAV source carries anything.
8. **Split points as markers.** The Split page can output its pieces as one WAV instead of
   separate files, with a cue point (`cue ` plus a `LIST`/`adtl` label named like the piece) at
   the start of each. Each piece runs to the next piece's start, so a left-out piece is cut out
   together with the pause after it (`joinPieces` in `web/src/editor/audio/split.ts`); such a
   file is not one stretch of the source, so its time reference is 0 and content is dropped. Markers travel as a `markers` form field on
   `/api/transcode` and `/api/library/save`, in frames of the upload, and are scaled with a rate
   change; they need WAV, so choosing one file switches the format to WAV.
9. **User data** (favorite, tags, note) is copied from the source as before; this ADR does not
   change it.

## Consequences

- A save keeps the source's searchable provenance; an effects-only save keeps its description
  and keywords too.
- A trimmed export can lose words that were still true of it; it is still found by sound.
- iXML fields outside the content list stay even when they describe the old length or rate.
- To carry another chunk or field, extend `plan` in `export_metadata.py`; to treat another iXML
  element as content, add it to `IXML_CONTENT_TAGS`.
