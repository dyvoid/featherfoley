# ADR 0032: User Data Follows the Same Length Rule as Content Fields

- **Status:** Accepted
- **Date:** 2026-12-07
- **Supersedes:** item 9 of [ADR 0027](0027-carry-source-metadata-into-exports.md)

## Context

ADR 0027 item 9 left user data (favorite, tags, note) copied from the source on every library
save. A trimmed or looped export is a different sound, so a favorite or note written about the
source misleads: the same reason content fields are dropped at a changed length.

## Decision

1. **A library save carries the source's favorite, tags and note only when the output is the
   whole source at its full length**, judged by `export_metadata.keeps_full_length`, the same
   check that keeps the content fields. A trim, split piece, loop or a source whose start is
   unknown carries none of it.
2. **The automatic "loop" tag is not user data from the source** and stays on loops.
3. **A target file that did not exist before starts with empty user data**, so a record left
   under its id by an earlier file does not come back.
4. Downloads write no library record, so nothing else changes; CLI and MCP renders never copied
   user data.

## Consequences

- A save-edited call that does not name `source_start_s` cannot prove it covers the source and
  drops user data; callers that save a whole, unprocessed length pass `0`.
- Overwriting the source file in place keeps that file's own record (it is the same file).
