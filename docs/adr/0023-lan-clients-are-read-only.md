# ADR 0023: LAN Clients Are Read-Only

- **Status:** Accepted
- **Date:** 2026-12-03
- **Supersedes:** [ADR 0008](0008-lan-access-from-other-machines.md) item 4 (the UI follows the
  server: which controls a remote client keeps) and the Consequences that let LAN clients write

## Context

ADR 0008 kept a LAN client's folder list read-only and let it save into existing library folders
and edit favorites, tags and notes. In practice a remote browser is for finding, auditioning and
shaping sounds. Anything that writes to the host's library, or opens setup that only the host can
do, is clutter there and invites edits by whoever is on the network. The server also accepted the
library writes from any client, so the UI hid less than the API allowed.

## Decision

1. **The host machine curates the library; a LAN client only reads it.** The host machine is the
   TCP peer on loopback, as in ADR 0008 item 3.
2. **The server refuses every library write from a LAN client** with 403, through `_require_local`:
   folder setup, rescan, picker, Reveal, `/api/library/save`, `/api/files/{id}/save-edited` and
   `PUT /api/files/{id}/user` (favorites, tags, notes). Search, streaming, similar search,
   waveform peaks, `/api/transcode` and `/api/fx/*` stay open: they write nothing to the library.
3. **The UI renders none of those controls remotely** (it does not show them disabled): the
   Folders button and every Manage folders, Scan and Try again control; Save to Library in all
   Studio pages and its Ctrl+S (which downloads instead); favorite, tag and note controls and
   their filters, and tag badges on rows. A LAN client's output path is Download.
4. **Favorites, tags and notes are not kept client-side.** A per-browser copy would need its own
   merge into search and filtering, and it is lost with the browser's site data. It would be a
   feature of its own, not part of this decision.
5. **Rule:** a new control that writes to the library or the host's disk is gated by `isLocal` in
   the UI and `_require_local` in the API, in the same change.

## Consequences

- To curate (favorites, tags, notes, saving edited audio into the library) use the app on the host
  at `http://localhost:<port>`. A browser on the host that opens the LAN address counts as
  remote, as before.
- A remote client cannot filter by favorites or tags, though the host's marks are unchanged.
- The Library modal is only reachable on the host, so it carries no read-only mode.
