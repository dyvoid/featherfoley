# ADR 0012: Bundle ffmpeg, No System Dependency

- **Status:** Accepted (2026-12-02, dependencies signed off by the user); implemented, see
  [Implementation](#implementation-2026-12-02)
- **Date:** 2026-12-01

## Context

Every decode and encode in the backend runs `ffmpeg` / `ffprobe` from `PATH` (or
`[paths] ffmpeg` / `ffprobe`). Users have to install them themselves, which is the most fragile
step of setup, and builds differ (codecs, versions). The goal: **`uv sync` is enough**, with no
ffmpeg on `PATH`, keeping `paths.ffmpeg` / `paths.ffprobe` as an override.

### Where the backend uses ffmpeg today

| Use | Code | What it needs |
|---|---|---|
| Indexer decode (also similarity uploads) | `decode.decode_file` → `decode_audio_pcm` (`indexer.py`, `search.py`) | any input → 48 kHz mono float32 |
| Probe: duration, rate, channels, codec, container tags | `decode.probe_audio` (ffprobe JSON) | tags feed `metadata.extract_metadata`; codec feeds `_needs_transcode` |
| Studio sources | `decode.decode_audio_planar` via `/api/fx/sources/library` and `/api/fx/sources/file` | any input → native rate, all channels |
| Browser playback of formats browsers cannot play (AIFF, WMA, 24/32-bit or >2 ch WAV) | `api._ensure_transcoded_wav` | decode + 16-bit WAV |
| Output encoding | `transcode.transcode_file` via `/api/transcode`, `save-edited`, `/api/library/save` | WAV 16/24/32f, FLAC 16/24, MP3 (LAME), Ogg Vorbis, Opus, with tags copied |

Inputs that must decode: WAV (PCM, float, ADPCM), FLAC, AIFF, MP3, Ogg Vorbis, Opus, M4A/AAC,
WMA (the library's configured extensions).

### What each candidate provides

Verified on 2026-12-01 by installing the current releases in a scratch environment, running the
Linux builds and reading the Windows / macOS wheels (their binaries' embedded configuration
strings; not run, as this container is Linux).

| | imageio-ffmpeg 0.8.2 | PyAV (av) 19.0.2 | soundfile 0.14.0 (already a dependency) |
|---|---|---|---|
| What it ships | a static `ffmpeg` 9.0.2 executable per wheel: Windows x64/x86/arm64, Linux x86_64/aarch64 (manylinux_2_28), macOS arm64/x86_64 | FFmpeg 9.0.2 shared libraries, linked in-process | libsndfile 1.2.2 (Linux, Windows; mpg123, LAME and Opus seen in the Windows DLL's strings) |
| ffprobe | **not included** | n/a (probing via `av.open`) | `sf.info` (rate, channels, frames, subtype) |
| Decoders we need | all: WAV/PCM variants, FLAC, AIFF, MP3, Vorbis, Opus, AAC (M4A), WMA v1/v2/Pro/Lossless | all of them | WAV, FLAC, AIFF, MP3, Ogg Vorbis, Opus; **no M4A/AAC, no WMA** |
| Encoders we need | all: PCM 16/24/f32, FLAC, libmp3lame, libvorbis, libopus | PCM, FLAC, LAME, libopus; **no libvorbis**, only FFmpeg's experimental `vorbis` | WAV 16/24/32f, FLAC 16/24, MP3, Vorbis, Opus (quality via compression level, not exact kbps) |
| License of the bundled code | **GPL v3** build (`--enable-gpl --enable-version3`) on Windows, Linux and macOS; the Python package itself is BSD-2 | reports "LGPL version 3 or later" but links **libx264 and libx265 (GPL)** without `--enable-gpl`: in practice GPL code in-process | LGPL 2.1 (libsndfile, mpg123, LAME), BSD (FLAC, Vorbis, Opus) |
| Size | wheel 39 MB (Windows), binary 105 MB Windows / 172 MB Linux / 52 MB macOS arm64 | wheel 27 MB, ~127 MB installed (mostly video codecs) | ~1-3.6 MB |
| How it fits our code | drop-in: same command lines, the executable path comes from `imageio_ffmpeg.get_ffmpeg_exe()` | rewrite every call site to the PyAV API (decode loops, resampler, muxing, tag copying) | rewrite call sites, add resampling (`scipy.signal.resample_poly`), still needs a fallback for M4A / WMA |

Probing without ffprobe: **tinytag 2.3.2** (MIT, pure Python, no native code) read duration,
sample rate, channels and title / comment tags from WAV, FLAC, AIFF, MP3, Ogg, Opus, M4A and WMA
files made with the bundled ffmpeg (it missed the MP3 comment). WAV / AIFF / FLAC subtypes
(24-bit, float) come from `soundfile.info`. BWF `bext` and iXML are already parsed by
`metadata.py` itself, not by ffprobe. Parsing `ffmpeg -i` stderr was rejected: unstable text.
mutagen was rejected as the probe: GPL-2.0-or-later and tags only.

### Licenses, if we redistribute

Under "`uv sync` is enough", sfx-search redistributes nothing: the user's machine downloads the
wheels from PyPI. Obligations start when we ship binaries ourselves (an installer, a desktop
wrapper). Then (not legal advice; see FFmpeg's own [legal page](https://www.ffmpeg.org/legal.html)):

- **GPL ffmpeg executable** (imageio-ffmpeg): ship the GPL v3 text, and the complete source of
  that exact build or a written offer for it, and add no restrictions on it. It runs as a separate
  process we call, so it is an aggregate, not a derivative of our code; our code's license is
  unaffected.
- **PyAV**: the GPL libraries are loaded into our own process, so the combined program is arguably
  a derivative work and GPL terms reach our code. Its license string is also wrong for what it
  contains, which makes compliance claims hard to state.
- **LGPL libsndfile** (soundfile): ship the LGPL text and source (or offer), keep it a replaceable
  shared library (it is: loaded at run time via cffi).
- An **LGPL-only ffmpeg** (no `--enable-gpl`, no x264 / LAME-GPL parts) would need our own builds
  per platform: real maintenance for no gain while we do not redistribute.

## Decision

1. **imageio-ffmpeg provides ffmpeg.** A small resolver picks the executable: `paths.ffmpeg`
   when it is set to something that exists, else `ffmpeg` on `PATH` if present, else
   `imageio_ffmpeg.get_ffmpeg_exe()`. Every call site keeps its command line; only the path it
   receives changes. The default config value becomes "auto" (resolver), so existing
   `config.toml` files that say `ffmpeg = "ffmpeg"` keep working.
2. **ffprobe is replaced by an in-process probe**: tinytag for duration, rate, channels and
   container tags, plus `soundfile.info` for the PCM subtype where libsndfile reads the file.
   `paths.ffprobe`, when set and present, keeps using ffprobe's JSON as today (an override for
   users who have it). `ProbeInfo` stays the interface, so the indexer, metadata and
   `_needs_transcode` change only where codec names are derived.
3. **PyAV and an LGPL build are not adopted** (PyAV: no libvorbis, GPL code in-process, mislabelled
   license, call-site rewrite; LGPL build: our own build pipeline). soundfile stays what it is
   today (WAV reading, tests) and is not promoted to a second decoder, so one engine decides how
   every file sounds.
4. New dependencies on sign-off: `imageio-ffmpeg` and `tinytag` (pinned, lockfile updated).
   README, `build_spec.md`, `config.example.toml` and CI (which then no longer needs
   `apt-get install ffmpeg`) follow.

## Consequences

- Install grows by about 40 MB download / 105 MB on disk on Windows; small next to CUDA torch.
- ffmpeg updates arrive with imageio-ffmpeg releases instead of the user's own install;
  pinning keeps decode results reproducible, an override still allows any build.
- The probe's tag names differ from ffprobe's; the metadata tests must pin the mapping (title,
  artist, comment, album, genre, date, ...) so search text does not silently change, and a
  re-index is not required for existing libraries (stored tags stay as they are).
- **Desktop wrapper (later, separate decision):** a local window (Tauri or Electron) around the
  existing web UI, with the FastAPI server still reachable over LAN. The Python backend with CUDA
  torch (gigabytes) cannot reasonably be embedded; it would run as a sidecar, either a
  uv-managed environment the wrapper creates on first run (downloading torch for the user's GPU)
  or a frozen bundle (PyInstaller-style, very large). Either way the ffmpeg choice carries over:
  imageio-ffmpeg's executable is part of that Python environment, and if the wrapper ships it
  pre-installed, the GPL obligations above (license text, source offer for that build) apply to
  the installer.

## Implementation (2026-12-02)

- `backend/ffmpeg.py` resolves the executable. **Changed from the proposal:** `"auto"` (the new
  default) means the bundled build, not "PATH first", so every machine decodes and encodes with
  the same ffmpeg unless the user asks otherwise. Any other value (a path, or a name such as the
  old default `"ffmpeg"`) is an override, looked up as a file or on PATH; if it is not found the
  bundled build is used and a warning logged. A `config.toml` copied from the old example still
  says `ffmpeg = "ffmpeg"` and so keeps using a PATH install while there is one; set `"auto"` (or
  remove the line) to switch.
- `decode.probe_audio` probes in-process by default: `soundfile.info` for the stream (codec names
  mapped to ffmpeg's: `pcm_s24le`, `flac`, `vorbis`, ...; FLAC reports its bit depth as the
  subtype and is named `flac`), tinytag for tags and for files libsndfile cannot open (M4A, AAC,
  WMA: codec by extension). Tags keep ffprobe's names (`year` becomes `date`, `albumartist`
  `album_artist`, tinytag's `_comment` fills `comment` when the MP3 has no plain comment). A WAV
  libsndfile cannot read gets codec `unknown`, which the browser-playback rule now transcodes.
  `[paths] ffprobe`, when set to one that exists, uses ffprobe's JSON as before.
- Tests (`tests/test_media.py`): resolver, the bundled build's encoders, the probe on every
  library format (codec, rate, channels, duration, tags), parity with ffprobe where one is on
  PATH, planar decode and every output encoder. The whole backend suite passes with the system
  ffmpeg and ffprobe hidden. CI no longer installs ffmpeg.
- Not changed: existing libraries keep their stored tags and `format` values; no re-index needed.
