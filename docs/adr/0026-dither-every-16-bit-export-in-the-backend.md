# ADR 0026: Dither Every 16-bit Export, in the Backend Only

- **Status:** Accepted
- **Date:** 2026-12-05
- **Supersedes:** item 4 of [ADR 0006](0006-studio-output-encoding-via-backend-ffmpeg.md) (WAV
  downloads encoded in the browser)

## Context

Reducing audio to 16-bit without dither turns quiet detail (fades, reverb tails, room tone) into
correlated distortion, or rounds it to silence. Nothing dithered: the browser's WAV writer rounded
to 16-bit for WAV downloads, and every other path (save to library, other download formats, CLI and
MCP render) let ffmpeg convert the sample format, which does not dither unless asked.

Fixing the browser writer as well would put the same signal processing in TypeScript and Python,
two implementations to keep equal.

## Decision

1. **One place reduces bit depth:** `transcode_file` in `backend/transcode.py`. Whenever the target
   is 16-bit WAV or FLAC, the rate change (if any) and the reduction run in one resampler step with
   triangular (TPDF) dither, so nothing converts the samples after the dither.
2. **Every download goes through `POST /api/transcode`**, WAV included. The browser only writes the
   lossless upload (24-bit PCM, or 32-bit float when that is the target); `wav.ts` has no 16-bit
   path.
3. **`[output] dither` in `config.toml`** chooses plain TPDF (`"tpdf"`, the default) or
   noise-shaped TPDF (`"noise_shaped"`). There is no UI for it. Shaping works at rates up to 48 kHz;
   above that the resampler falls back to high-passed TPDF.
4. 24-bit, 32-bit float and lossy outputs are not dithered: 24-bit truncation noise is far below
   any playback chain, and lossy formats have no fixed bit depth to reduce to.

## Consequences

- Studio, CLI and MCP exports get the same output for the same spec.
- A WAV download now takes a round trip to the backend: negligible on the machine running it; a LAN
  client uploads and downloads the file once each. Downloads stay open to LAN clients
  ([ADR 0023](0023-lan-clients-are-read-only.md) covers library writes only).
- Two 16-bit paths are not exports and stay undithered: the playback stream for formats a browser
  cannot play (`/api/audio`), and the scaled 16-bit transfer of Studio renders to LAN clients
  ([ADR 0011](0011-backend-effects-chain.md)), which a LAN client's export is then built from.
- A 16-bit export is never bit-exact: digital silence comes out as dither noise at about
  -96 dBFS RMS, and exporting an untouched 16-bit source adds a new layer of dither.
