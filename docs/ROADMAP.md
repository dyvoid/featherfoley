# Roadmap

<!-- Open work only, one line per row. Update a row's status as it moves; delete it when the feature
     is finished or dropped (git keeps the history). Detail that needs a paragraph goes in an ADR. -->

| Feature | Status | Description | ADR |
|---------|--------|-------------|-----|
| **Bug: Seam scope ignores end-point drag** | Open | On the Loop page, dragging the loop end point should redraw the Seam Continuity Scope, as the other loop edits do | — |
| **Library: Multi-select download** | Open | Select several results (Ctrl/Shift+click plus a keyboard equivalent) and download the originals in one go, for remote sessions where Reveal in Explorer does not help | — |
| **Studio: Simple and advanced modes** | Open | Switch between a Studio with the controls most edits need and the full rack | — |
| **Studio: New effects** | Open (roadmap) | Backend modules from Pedalboard and/or ffmpeg filters, with tail handling for length-changing effects; dependency sign-off first | [ADR 0011](adr/0011-backend-effects-chain.md) |
| **Studio: Save / load chains** | Open (roadmap) | Chains as versioned JSON preset files, migrated on load; the CLI side lands in CLI4 | [ADR 0011](adr/0011-backend-effects-chain.md), [ADR 0013](adr/0013-cli-first-agent-interface.md) |
| **Studio: Batch apply chain** | Open (roadmap) | Apply a saved chain to a selection, folder or batch; the CLI half is CLI4 (`sfxsearch fx apply`) | [ADR 0011](adr/0011-backend-effects-chain.md), [ADR 0013](adr/0013-cli-first-agent-interface.md) |
| **Agents CLI0: CLI-first decisions** | Proposed | CLI as the primary agent interface on one command layer, MCP as a thin generated adapter | [ADR 0013](adr/0013-cli-first-agent-interface.md) |
| **Agents CLI1: Command layer and output contract** | Open | Shared command module; `--json`, stdout/stderr split, exit codes and JSON errors; parity with today's MCP tools | [ADR 0013](adr/0013-cli-first-agent-interface.md) |
| **Agents CLI2: Server-backed execution** | Open | The CLI calls a running `sfxsearch serve` (warm model) and falls back to in-process | [ADR 0013](adr/0013-cli-first-agent-interface.md) |
| **Agents CLI3: Library commands** | Open | Roots, index status and start, tags, favorites, notes, paths, multi-file export | [ADR 0013](adr/0013-cli-first-agent-interface.md) |
| **Agents CLI4: Audio commands** | Open | `fx modules`, `fx render`, `fx apply` over files, folders or search results; chains as JSON files | [ADR 0013](adr/0013-cli-first-agent-interface.md) |
| **Agents CLI5: Agent skill and docs** | Open | `SKILL.md`, `sfxsearch skill install <agent>`, generated command reference | [ADR 0013](adr/0013-cli-first-agent-interface.md) |
| **Agents CLI6: MCP adapter** | Open | `sfxsearch mcp` generated from the command layer replaces `mcp_server.py`; dependency sign-off first | [ADR 0013](adr/0013-cli-first-agent-interface.md) |
| **Bundle ffmpeg** | Proposed | `uv sync` is enough: imageio-ffmpeg provides ffmpeg, tinytag + soundfile replace ffprobe; dependency sign-off first | [ADR 0012](adr/0012-bundled-ffmpeg.md) |
| **Desktop wrapper (optional)** | Open (roadmap) | A Tauri or Electron window around the web UI with the Python backend as a sidecar; separate, later decision | [ADR 0012](adr/0012-bundled-ffmpeg.md) |
