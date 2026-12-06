# ADR 0028: The Backend Owns the Output Format List; Exports Choose a Sample Rate

- **Status:** Accepted
- **Date:** 2026-12-05

## Context

The Studio's Save / Download dialog kept its own tables of formats, bit depths and bitrates in
`web/src/editor/audio/outputFormat.ts`, a mirror of the tables `backend/transcode.py` validates
against. Two copies drift. The backend could already resample (`EncodeSpec.sample_rate`, used by
the CLI and MCP render), but the HTTP save and download endpoints offered no rate.

A loop resampled as a plain file gets a click at its seam: the resampler's filter sees silence past
both ends, so the first and last samples no longer join.

## Decision

1. **One list, in the backend.** The `output_formats` command (`backend/commands_fx.py`) describes
   every format: label, extension, lossless or not, bit depths, bitrates and sample rates, plus the
   default depth and bitrate. It is served as `GET /api/output-formats` (open to LAN clients), as
   `featherfoley fx formats`, and as an MCP tool, all from the shared command layer. The web UI
   fetches it once per page load and keeps no tables of its own.
2. **`sample_rate` on every export endpoint** (`/api/transcode`, `save-edited`, `/api/library/save`),
   validated against the format's list. Omitted keeps the source rate.
3. **Loops resample circularly.** When the export is a loop (`loop` on the endpoints) and the rate
   changes, `transcode_file` pads the audio with its own other end, resamples, and cuts the padding
   off, so the seam stays continuous. The pad length is `_LOOP_PAD_FRAMES` in `backend/transcode.py`.
   Split markers are scaled to the new rate. A loop whose rate the format cannot hold (Opus at
   44.1 kHz, MP3 above 48 kHz) moves to the format's nearest rate the same way, rather than
   leaving the change to the encoder.
4. **"Source" bit depth and sample rate.** The probe reads each file's bit depth (and whether it
   is float) from its header. When the Studio opens a sound, the backend answers with what it was
   stored as and, per format, what "Source" turns into (`source_outputs` in
   `backend/transcode.py`): the source's depth, else the nearest the format takes above it (float
   or over 24 bits: 32 float in WAV, 24 in FLAC; a lossy or unknown source: the default depth),
   and the source's rate, else the format's nearest. The web UI stores "Source" as null and sends
   the backend's resolved numbers. A loop or take that replaces the source keeps its file's values;
   audio with none known keeps its rate and takes the default depth. CLI and MCP renders default
   to the source's bit depth the same way.

## Consequences

- A format or rate added in `backend/transcode.py` reaches the CLI, MCP and the dialog with no web
  change.
- The dialog cannot open until the list has loaded. A failed load is reported; Save or Download
  loads it again and opens once it is in.
- A looped export at a new rate decodes the whole file into memory once for the circular pad.
