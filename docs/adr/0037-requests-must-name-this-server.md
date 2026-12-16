# ADR 0037: Requests Must Name This Server (DNS-Rebinding Guard)

- **Status:** Accepted
- **Date:** 2026-12-16
- **Amends:** [ADR 0008](0008-lan-access-from-other-machines.md) (which requests the server answers)

## Context

ADR 0008 kept websites from changing anything through the user's browser: a mutating request is
accepted only from this server's own page, and only an IP-addressed page counts, because a
DNS-rebound page always has a domain-name origin. Reads were left open. A website that rebinds its
own domain to 127.0.0.1 (or the LAN address) could still read every `GET` route under its own
origin: library roots and paths, sound details with the user's notes and tags, and the audio
itself. The MCP HTTP transport on a LAN bind had the same gap, since the MCP SDK checks `Host`
only on a loopback bind.

## Decision

1. **Every request must name this server in `Host`** (`backend/host_guard.py`, `HostGuard`): a
   loopback name, an IP address, or this machine's own name (`machine_names`: the host name, its
   `.local` form, the FQDN). Anything else gets 421 before any route runs. A rebound page names
   the attacker's domain, so it reads nothing.
2. **The MCP HTTP transport uses the same guard on every bind address** and also refuses any
   request that carries an `Origin`: only browsers send one, and no web page has a reason to call
   MCP.
3. **ADR 0008's Origin rule stays for mutating requests**, narrowed on loopback: a loopback
   `Origin` counts only on this server's own port, so another web app on some localhost port
   cannot drive host-only actions. The Vite dev server's proxy (`web/vite.config.ts`) presents
   its page's Origin as the backend's, since its default port is every Vite project's. Cross-origin reads by
   other localhost pages (dropped audio URLs) stay allowed by CORS, for `GET`/`HEAD` only.

## Consequences

- Opening the app by IP address or `localhost` works as before. By this machine's own name the
  app loads and reads work; mutating requests are still refused (ADR 0008). Any other name, such
  as a DNS alias or a reverse proxy's name, is refused outright; supporting one would need a
  configured allow-list.
- Test clients must address the app by a real name (the test suite's `TestClient` default is
  `127.0.0.1:8765`).
