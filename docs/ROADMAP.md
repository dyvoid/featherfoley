# Roadmap

<!-- Open work only, one line per row. Update a row's status as it moves; delete it when the feature
     is finished or dropped (git keeps the history). Detail that needs a paragraph goes in an ADR. -->

| Feature | Status | Description | ADR |
|---------|--------|-------------|-----|
| **Bug: Seam scope ignores end-point drag** | Open | On the Loop page, dragging the loop end point should redraw the Seam Continuity Scope, as the other loop edits do | — |
| **Library: Multi-select download** | Open | Select several results (Ctrl/Shift+click plus a keyboard equivalent) and download the originals in one go, for remote sessions where Reveal in Explorer does not help | — |
| **Library: Similarity map** | Open (post-v1) | A 2D map of the library where each sound is a dot placed by acoustic similarity, for browsing and finding gaps; reuses the stored per-file vectors, so the work is a projection (cached, refreshed after indexing), a canvas view and click-to-audition. Dot colour must map to a category (folder, tag) per DESIGN.md. A projection library is a new dependency | [ADR 0003](adr/0003-chunked-clap-audio-embeddings.md) |
| **Library: Technical filters** | For consideration | Filter results by sample rate, channel count and bit depth next to the existing duration and loudness filters; bit depth is not indexed yet, so it needs a scan change and a re-index | — |
| **Library: Loudness-matched auditioning** | For consideration | An audition option that plays every result at a common loudness, using the stored per-file loudness, so quiet and loud sounds can be compared without riding the volume; playback only, files are untouched | — |
| **Library: Stem and vocal separation** | For consideration | Split a sound into stems (vocals, drums, bass, other) or isolate/remove a voice, for reuse and cleanup beyond sound effects; runs a local model, so it needs a new dependency and sign-off | — |
| **Library: Audio to MIDI** | For consideration | Convert a sound into a MIDI file: extract notes and pitch, and possibly onsets and rhythm, for reuse in a DAW; an open-source transcription model could be evaluated, which would be a new dependency and needs sign-off | — |
| **Studio: Spectral view** | For consideration | A spectrogram of the sound with time and frequency selection; possible extension: selection-based repair (attenuate or remove a marked region) | — |
| **Studio: Loudness meter** | For consideration | Integrated and short-term loudness (LUFS) and true peak for the source and the rendered result, alongside Normalize | — |
| **Studio: A/B chain snapshots** | For consideration | Two whole-chain states to flip between while playing; concern: two heavy chains render twice, so cost and latency need checking before committing | — |
| **Studio: Mono downmix on the output** | For consideration | A small channel switch on the Output strip that folds the result to mono (mix, left only or right only) when rendering, playing and exporting, with a warning when out-of-phase content cancels in the mix; a setting of the output, not a chain module, so no module changes the channel count mid-chain | — |
| **Studio: Simple and advanced modes** | Open | Switch between a Studio with the controls most edits need and the full rack | — |
| **Studio: Transient shaper** | For consideration | A module that raises or lowers the attack and the sustain of a sound independently, keeping its length; follows the shared module runner and the batch 1 conventions | [ADR 0016](adr/0016-ffmpeg-filter-modules.md) |
| **Studio: New effects** | In progress (batch 1) | Backend modules on the bundled ffmpeg's filters (dynamics, de-esser, de-noise, limiter, bitcrush, modulation) or our own numpy DSP; every effect keeps the sound's length, so no delay or reverb; Pedalboard rejected (ADR 0011 item 10) | [ADR 0011](adr/0011-backend-effects-chain.md), [ADR 0016](adr/0016-ffmpeg-filter-modules.md) |
| **Studio: Save / load chains** | Open (roadmap) | Chains as versioned JSON preset files, migrated on load; the CLI side lands in CLI4 | [ADR 0011](adr/0011-backend-effects-chain.md), [ADR 0013](adr/0013-cli-first-agent-interface.md) |
| **Studio: Batch apply chain** | Open (roadmap) | Apply a saved chain to a selection, folder or batch; the CLI half is CLI4 (`featherfoley fx apply`) | [ADR 0011](adr/0011-backend-effects-chain.md), [ADR 0013](adr/0013-cli-first-agent-interface.md) |
| **Agents CLI0: CLI-first decisions** | Proposed | CLI as the primary agent interface on one command layer, MCP as a thin generated adapter | [ADR 0013](adr/0013-cli-first-agent-interface.md) |
| **Agents CLI1: Command layer and output contract** | Open | Shared command module; `--json`, stdout/stderr split, exit codes and JSON errors; parity with today's MCP tools | [ADR 0013](adr/0013-cli-first-agent-interface.md) |
| **Agents CLI2: Server-backed execution** | Open | The CLI calls a running `featherfoley serve` (warm model) and falls back to in-process | [ADR 0013](adr/0013-cli-first-agent-interface.md) |
| **Agents CLI3: Library commands** | Open | Roots, index status and start, tags, favorites, notes, paths, multi-file export | [ADR 0013](adr/0013-cli-first-agent-interface.md) |
| **Agents CLI4: Audio commands** | Open | `fx modules`, `fx render`, `fx apply` over files, folders or search results; chains as JSON files | [ADR 0013](adr/0013-cli-first-agent-interface.md) |
| **Agents CLI5: Agent skill and docs** | Open | `SKILL.md` (task-first recipes, not an API dump), `featherfoley skill install <agent>` (or print it to stdout); the command and module reference is generated from the command layer and `describe_registry()`, so it cannot drift | [ADR 0013](adr/0013-cli-first-agent-interface.md) |
| **Agents CLI6: MCP adapter** | Open | `featherfoley mcp` generated from the command layer replaces `mcp_server.py`; dependency sign-off first | [ADR 0013](adr/0013-cli-first-agent-interface.md) |
| **Desktop wrapper (optional)** | Open (roadmap) | A Tauri or Electron window around the web UI with the Python backend as a sidecar; separate, later decision | [ADR 0012](adr/0012-bundled-ffmpeg.md) |
