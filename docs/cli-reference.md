# FeatherFoley command reference

Generated from the code: `featherfoley skill install` writes it next to SKILL.md for the installed version (reinstall after updating), and `docs/cli-reference.md` is the repository's copy (`python -m featherfoley.skill docs/cli-reference.md` regenerates it). SKILL.md has the workflows; this file has every command, option, result field and effect module.

## Output contract

- Results go to stdout, progress and logs to stderr.
- Output is JSON when stdout is not a terminal, or with `--json`; `--no-json` forces the table view. Every JSON result has an `execution` field: `server` (a running `featherfoley serve` answered) or `in-process`.
- On failure stdout holds `{"error": {"code", "message"}}` and the exit code is:

| Exit | Error codes |
|---|---|
| 1 | `failed`, `internal` |
| 2 | `usage`, `invalid_argument` |
| 3 | `not_found` |
| 4 | `model_mismatch` |
| 5 | `backend_unavailable` |

Options most commands take, described here once:

- `--json` / `--no-json`: JSON or table output (default: JSON when piped).
- `--server` / `--in-process`: where to run. Default: a `featherfoley serve` on this machine for the same library, if one runs (faster: the model is already loaded); else in this process. Library changes always go through that server when it runs.
- `--config` / `-c` PATH: the config.toml to use.

## Commands

### `search`

`featherfoley search [WORDS...] [OPTIONS]`

Search the library by description, keywords and filters.

Runs `search` (a running server answers when there is one, else it runs here). JSON result: `SearchResult`.

| Argument or option | What it does |
|---|---|
| `WORDS` | The query; unquoted words form one query. Inline filters work too (dur:<2, fmt:wav, loop:true, fav:true, tag:x, -exclude, "phrase"). |
| `--query` / `-q` STR (repeatable) | Another query, run with the same filters (repeatable). |
| `-k` / `--top-k` INT | Results per query (default: config default_k). |
| `--mode` / `-m` hybrid\|audio_only\|keyword_only | hybrid, audio_only or keyword_only. Default: `hybrid`. |
| `--min-dur` FLOAT | Minimum seconds. |
| `--max-dur` FLOAT | Maximum seconds. |
| `--min-lufs` FLOAT | Minimum LUFS. |
| `--max-lufs` FLOAT | Maximum LUFS. |
| `--sample-rate` INT | Only this sample rate (Hz). |
| `--channels` INT | Only this channel count. |
| `--format` STR | Only this format (wav, flac, ...). |
| `--root` STR | Only files under this library root. |
| `--favorites` | Only favorites. |
| `--user-tag` STR | Only sounds with this user tag. |
| `--min-loop` FLOAT | Minimum loop score (0 to 1). |
| `--folder` STR (repeatable) | Only files under this folder; given more than once, under any of them. |
| `--sort` relevance\|name_asc\|name_desc\|duration_asc\|duration_desc\|lufs_desc\|lufs_asc | Order of the results: relevance, or by name, duration or loudness. Default: `relevance`. |
| `--offset` INT | Skip this many (paging). Default: `0`. |
| `--detail` | Every stored field and the full tag set per result. |

### `similar`

`featherfoley similar REFERENCE [OPTIONS]`

Find sounds that sound like a reference file.

Runs `similar` (a running server answers when there is one, else it runs here). JSON result: `SimilarResult`.

| Argument or option | What it does |
|---|---|
| `REFERENCE` (required) | A file_id, an indexed path, or any audio file. |
| `-k` / `--top-k` INT | Results per query (default: config default_k). |
| `--detail` | Every stored field and the full tag set per result. |

### `detail`

`featherfoley detail SOUND [OPTIONS]`

Everything stored about one sound: metadata, tags, analysis windows, user data.

Runs `detail` (a running server answers when there is one, else it runs here). JSON result: `SoundDetail`.

| Argument or option | What it does |
|---|---|
| `SOUND` (required) | A file_id or an indexed file path. |

### `stats`

`featherfoley stats [OPTIONS]`

Library counts, total duration, the embedding model and the values filters can take.

Runs `stats` (a running server answers when there is one, else it runs here). JSON result: `StatsResult`.

### `index`

`featherfoley index [ROOTS...] [OPTIONS]`

Scan library folders and index new or changed sounds.

Runs `index` (changes the library; runs here, and is refused while a server serves it). JSON result: `IndexResult`.

| Argument or option | What it does |
|---|---|
| `ROOTS` | Library folders to scan. Default: the configured roots. |
| `--limit` INT | Scan at most N files. |
| `--reindex` | Re-index every file, and rebuild if the model changed. |
| `--model` STR | Embedding model ID (overrides config). |
| `--fp16` / `--fp32` | GPU precision. |

### `eval`

`featherfoley eval QUERIES_FILE [OPTIONS]`

Measure search quality on a YAML query set and save a report.

Runs `eval` (always runs here). JSON result: `EvalResult`.

| Argument or option | What it does |
|---|---|
| `QUERIES_FILE` (required) | The YAML query set to evaluate. |
| `--config-variant` / `-v` STR (repeatable) | Search modes or config [variants] to compare (default: all three modes). |
| `--show-misses` | List top results of low-recall queries. |
| `--recall-threshold` FLOAT | Recall@10 threshold for misses. Default: `0.5`. |
| `--output-dir` PATH | Where the reports are saved. Default: `eval/runs`. |

### `serve`

`featherfoley serve [OPTIONS]`

Start the web server and UI (`featherfoley mcp` is the MCP server).

| Argument or option | What it does |
|---|---|
| `--host` STR | Bind host. |
| `--port` INT | Bind port. |
| `--open` / `--no-open` | Open the web UI in the default browser once the server answers. |

### `mcp`

`featherfoley mcp [OPTIONS]`

Serve the commands as MCP tools, for agents that cannot run shell commands. Searches and library changes go through a running `featherfoley serve` when there is one.

| Argument or option | What it does |
|---|---|
| `--transport` / `-t` stdio\|streamable-http | stdio for a local client; streamable-http to serve. Default: `stdio`. |
| `--host` STR | HTTP bind host. Beyond this machine (e.g. 0.0.0.0) only tools that change nothing are served. Default: `127.0.0.1`. |
| `--port` INT | HTTP port. Default: `8766`. |

### `favorite`

`featherfoley favorite SOUNDS... [OPTIONS]`

Mark sounds as favorites (or unmark them with --off).

Runs `favorite` (changes the library; goes through the server serving it when one runs, else runs here). JSON result: `UserDataResult`.

| Argument or option | What it does |
|---|---|
| `SOUNDS` (required) | Sounds by file_id or indexed path; '-' reads them from stdin, one per line. |
| `--off` | Unmark them instead. |

### `tag`

`featherfoley tag SOUNDS... [OPTIONS]`

Add or remove user tags on sounds.

Runs `tag` (changes the library; goes through the server serving it when one runs, else runs here). JSON result: `UserDataResult`.

| Argument or option | What it does |
|---|---|
| `SOUNDS` (required) | Sounds by file_id or indexed path; '-' reads them from stdin, one per line. |
| `--add` / `-a` STR (repeatable) | A user tag to add (repeatable). |
| `--remove` / `-r` STR (repeatable) | A user tag to remove (repeatable). |

### `note`

`featherfoley note SOUND TEXT [OPTIONS]`

Set or clear the note on a sound.

Runs `note` (changes the library; goes through the server serving it when one runs, else runs here). JSON result: `UserDataResult`.

| Argument or option | What it does |
|---|---|
| `SOUND` (required) | A file_id or an indexed file path. |
| `TEXT` (required) | The note; an empty string clears it. |

### `browse`

`featherfoley browse [OPTIONS]`

List sounds by filters alone, without a query (favorites, a user tag, a root...).

Runs `browse` (a running server answers when there is one, else it runs here). JSON result: `BrowseResult`.

| Argument or option | What it does |
|---|---|
| `--favorites` | Only favorites. |
| `--user-tag` STR | Only sounds with this user tag. |
| `--root` STR | Only files under this library root. |
| `--format` STR | Only this format (wav, flac, ...). |
| `--min-dur` FLOAT | Minimum seconds. |
| `--max-dur` FLOAT | Maximum seconds. |
| `--min-loop` FLOAT | Minimum loop score (0 to 1). |
| `--folder` STR (repeatable) | Only files under this folder; given more than once, under any of them. |
| `--sort` STR | name_asc, name_desc, duration_asc, duration_desc, lufs_asc or lufs_desc. Default: `name_asc`. |
| `--offset` INT | Skip this many (paging). Default: `0`. |
| `--limit` / `-n` INT | At most this many. Default: `50`. |

### `duplicates`

`featherfoley duplicates [OPTIONS]`

Find near-duplicate sounds: copies, conversions and re-exports that sound the same, grouped. Filters limit what is compared; nothing is changed.

Runs `duplicates` (a running server answers when there is one, else it runs here). JSON result: `DuplicatesResult`.

| Argument or option | What it does |
|---|---|
| `--threshold` FLOAT | Audio similarity from which sounds count as duplicates, 0.5 to 1. Default: `0.97`. |
| `--max-length-diff` FLOAT | Most two duplicates may differ in length, in seconds (raise for trimmed copies). Default: `0.25`. |
| `--favorites` | Only favorites. |
| `--user-tag` STR | Only sounds with this user tag. |
| `--root` STR | Only files under this library root. |
| `--format` STR | Only this format (wav, flac, ...). |
| `--min-dur` FLOAT | Minimum seconds. |
| `--max-dur` FLOAT | Maximum seconds. |
| `--folder` STR (repeatable) | Only files under this folder; given more than once, under any of them. |
| `--offset` INT | Skip this many (paging). Default: `0`. |
| `--limit` / `-n` INT | At most this many groups. Default: `50`. |

### `select`

`featherfoley select [OPTIONS]`

Pick sounds by a search or filters and print their file_ids, one per line, to pipe into tag, export or fx apply ('-' reads them): the dry run of a batch change.

Runs `select` (a running server answers when there is one, else it runs here). JSON result: `SelectResult`.

| Argument or option | What it does |
|---|---|
| `--query` / `-q` STR | A search: take its top results. |
| `--favorites` | Only favorites. |
| `--user-tag` STR | Only sounds with this user tag. |
| `--root` STR | Only files under this library root. |
| `--format` STR | Only this format (wav, flac, ...). |
| `--min-dur` FLOAT | Minimum seconds. |
| `--max-dur` FLOAT | Maximum seconds. |
| `--min-loop` FLOAT | Minimum loop score (0 to 1). |
| `--folder` STR (repeatable) | Only files under this folder; given more than once, under any of them. |
| `--limit` / `-n` INT | At most this many; filters alone that match more fail instead. Default: `100`. |

### `problems`

`featherfoley problems [OPTIONS]`

List files the library could not index, with the reason, and files gone from disk.

Runs `problems` (a running server answers when there is one, else it runs here). JSON result: `ProblemsResult`.

| Argument or option | What it does |
|---|---|
| `--kind` STR | error (indexing failed), missing (gone from disk) or all. Default: `all`. |
| `--root` STR | Only files under this library root. |
| `--offset` INT | Skip this many (paging). Default: `0`. |
| `--limit` / `-n` INT | At most this many files. Default: `100`. |

### `paths`

`featherfoley paths SOUNDS... [OPTIONS]`

The files on disk behind sounds (one native path per line on a terminal).

Runs `paths` (a running server answers when there is one, else it runs here). JSON result: `PathsResult`.

| Argument or option | What it does |
|---|---|
| `SOUNDS` (required) | Sounds by file_id or indexed path; '-' reads them from stdin, one per line. |

### `export`

`featherfoley export SOUNDS... [OPTIONS]`

Copy the original files of sounds into a folder or a zip; existing files are kept.

Runs `export` (always runs here). JSON result: `ExportResult`.

| Argument or option | What it does |
|---|---|
| `SOUNDS` (required) | Sounds by file_id or indexed path; '-' reads them from stdin, one per line. |
| `--to` PATH | Copy the original files into this folder (created if needed). |
| `--zip` PATH | Write them into this new .zip file instead. |
| `--prefix` STR | Put this in front of each file's name. Default: `""`. |

### `status`

`featherfoley status [OPTIONS]`

Library roots, the background indexer's progress and file counts.

Runs `status` (a running server answers when there is one, else it runs here). JSON result: `StatusResult`.

### `rescan`

`featherfoley rescan [OPTIONS]`

Index every root in the background on the running server (`index` runs in this shell).

Runs `rescan` (changes the library; goes through the server serving it when one runs, else runs here). JSON result: `StatusResult`.

| Argument or option | What it does |
|---|---|
| `--reindex` | Re-index every file, not only new and changed. |
| `--wait` | Wait for the run to end, progress on stderr. |

### `analyze`

`featherfoley analyze SOUNDS... [OPTIONS]`

Measure sounds, or a chain's output: levels, true peak, loudness, silence, noise floor, stereo image, spectrum, onsets, envelope and pitch. One entry per sound; nothing is written.

Runs `analyze` (always runs here). JSON result: `AnalyzeResult`.

| Argument or option | What it does |
|---|---|
| `SOUNDS` (required) | Sounds (file_id or path) or audio files; '-' reads them from stdin. |
| `--chain` PATH | Measure this chain's output instead, without writing a file. |
| `--field` STR (repeatable) | Only these measurements; repeat for several: format, levels, loudness, silence, stereo, spectrum, onsets, envelope, pitch. |
| `--compare` | With --chain: also measure the sound before it and what it changed. |
| `--start` FLOAT | Render from this time (seconds). Default: the start. |
| `--end` FLOAT | Render up to this time (seconds). Default: the end. |
| `--trim-silence` | Cut the silence (below -50 dBFS, or --silence-threshold) from the start and end of the sound. |
| `--silence-threshold` FLOAT | With --trim-silence: quieter than this counts as silence, in dBFS (-120 to -1; default -50). A sound that never gets louder than it is left whole. |

### `hits`

`featherfoley hits SOUNDS... [OPTIONS]`

Find each hit in sounds (steps, knocks, impacts): where to cut it in and out on zero crossings, its peak and envelope. Nothing is written; cut one out with fx render --start/--end.

Runs `hits` (always runs here). JSON result: `HitsResult`.

| Argument or option | What it does |
|---|---|
| `SOUNDS` (required) | Sounds (file_id or path) or audio files; '-' reads them from stdin. |
| `--min-gap` FLOAT | Hits closer together than this (s) count as one (steps: 0.2-0.3). Default: `0.05`. |
| `--max-hits` / `-n` INT | Only the loudest this many, in time order. |
| `--start` first\|peak | first: a hit's first sound; peak: its loudest transient (tight one-shots). Default: `first`. |

### `match`

`featherfoley match SOUNDS... [OPTIONS]`

Score sounds against descriptions with the search model: does it still sound like what it should? Ranks candidates for a description too.

Runs `text_match` (a running server answers when there is one, else it runs here). JSON result: `TextMatchResult`.

| Argument or option | What it does |
|---|---|
| `SOUNDS` (required) | Sounds (file_id or path) or audio files; '-' reads them from stdin. |
| `--description` / `-d` STR (required) (repeatable) | What the sound should be; repeat for several. |
| `--chain` PATH | Score this chain's output instead, without writing a file. |
| `--start` FLOAT | Render from this time (seconds). Default: the start. |
| `--end` FLOAT | Render up to this time (seconds). Default: the end. |
| `--trim-silence` | Cut the silence (below -50 dBFS, or --silence-threshold) from the start and end of the sound. |
| `--silence-threshold` FLOAT | With --trim-silence: quieter than this counts as silence, in dBFS (-120 to -1; default -50). A sound that never gets louder than it is left whole. |

### `picture`

`featherfoley picture SOUND [OPTIONS]`

Draw a sound, a part of it or a chain's output as a PNG: each channel's waveform above a spectrogram, with time and frequency marks.

Runs `picture` (always runs here). JSON result: `PictureResult`.

| Argument or option | What it does |
|---|---|
| `SOUND` (required) | A file_id, an indexed path or any audio file. |
| `--output` / `-o` PATH (required) | The PNG file to write; must not exist. |
| `--chain` PATH | Draw this chain's output instead. |
| `--view` STR | both, waveform or spectrogram. Default: `both`. |
| `--width` INT | Pixels, 200 to 4000. Default: `1200`. |
| `--height` INT | Pixels, 100 to 2000. Default: `600`. |
| `--start` FLOAT | Render from this time (seconds). Default: the start. |
| `--end` FLOAT | Render up to this time (seconds). Default: the end. |
| `--trim-silence` | Cut the silence (below -50 dBFS, or --silence-threshold) from the start and end of the sound. |
| `--silence-threshold` FLOAT | With --trim-silence: quieter than this counts as silence, in dBFS (-120 to -1; default -50). A sound that never gets louder than it is left whole. |

### `roots list`

`featherfoley roots list [OPTIONS]`

The library roots and whether each is reachable.

Runs `status` (a running server answers when there is one, else it runs here). JSON result: `StatusResult`.

### `roots add`

`featherfoley roots add PATH [OPTIONS]`

Add a folder to the library and index it (on the running server).

Runs `roots_add` (changes the library; goes through the server serving it when one runs, else runs here). JSON result: `RootsResult`.

| Argument or option | What it does |
|---|---|
| `PATH` (required) | The folder to add. |
| `--no-index` | Do not start indexing it. |

### `roots remove`

`featherfoley roots remove PATH [OPTIONS]`

Remove a folder from the library and drop its sounds from the index.

Runs `roots_remove` (changes the library; goes through the server serving it when one runs, else runs here). JSON result: `RootsResult`.

| Argument or option | What it does |
|---|---|
| `PATH` (required) | A configured root. |
| `--keep-files` | Keep its sounds in the index. |

### `fx modules`

`featherfoley fx modules [OPTIONS]`

Every effect module, its parameters (range, default, unit) and the chain file format.

Runs `fx_modules` (always runs here). JSON result: `FxModulesResult`.

### `fx formats`

`featherfoley fx formats [OPTIONS]`

Output formats with their bit depths, bitrates and sample rates (`render`, `apply`).

Runs `output_formats` (always runs here). JSON result: `OutputFormatsResult`.

### `fx render`

`featherfoley fx render CHAIN SOUND [OPTIONS]`

Run an effects chain over one sound and write the result.

Runs `fx_render` (always runs here). JSON result: `FxRenderResult`.

Then runs `index_files` (changes the library; goes through the server serving it when one runs, else runs here).

| Argument or option | What it does |
|---|---|
| `CHAIN` (required) | A chain JSON file (`featherfoley fx modules` shows the format). |
| `SOUND` (required) | A file_id, an indexed path or any audio file. |
| `--output` / `-o` PATH (required) | The file to write; must not exist. |
| `--start` FLOAT | Render from this time (seconds). Default: the start. |
| `--end` FLOAT | Render up to this time (seconds). Default: the end. |
| `--trim-silence` | Cut the silence (below -50 dBFS, or --silence-threshold) from the start and end of the sound. |
| `--silence-threshold` FLOAT | With --trim-silence: quieter than this counts as silence, in dBFS (-120 to -1; default -50). A sound that never gets louder than it is left whole. |
| `--format` / `-f` STR | wav, flac, mp3, ogg or opus. Default: from the name. |
| `--bit-depth` INT | WAV 16/24/32 (float), FLAC 16/24. Default: the source's. |
| `--bitrate` INT | MP3, Ogg, Opus bitrate in kbps. Default 192. |
| `--sample-rate` INT | Resample the output (Hz). |
| `--no-index` | Do not index outputs written inside a library folder (they are by default). |

### `fx trace`

`featherfoley fx trace CHAIN SOUND [OPTIONS]`

How much a dynamics module in a chain (compressor, gate, de-esser, limiter or multiband compressor) turns the sound down over time.

Runs `fx_trace` (always runs here). JSON result: `FxTraceResult`.

| Argument or option | What it does |
|---|---|
| `CHAIN` (required) | A chain JSON file (`featherfoley fx modules` shows the format). |
| `SOUND` (required) | A file_id, an indexed path or any audio file. |
| `--module` / `-m` STR (required) | The id of the dynamics module to trace, as the chain names it. |
| `--step` FLOAT | Milliseconds per value in the series (--json). Default: `10.0`. |
| `--start` FLOAT | Render from this time (seconds). Default: the start. |
| `--end` FLOAT | Render up to this time (seconds). Default: the end. |
| `--trim-silence` | Cut the silence (below -50 dBFS, or --silence-threshold) from the start and end of the sound. |
| `--silence-threshold` FLOAT | With --trim-silence: quieter than this counts as silence, in dBFS (-120 to -1; default -50). A sound that never gets louder than it is left whole. |

### `fx apply`

`featherfoley fx apply CHAIN SOUNDS... [OPTIONS]`

Run an effects chain over many sounds or folders, one file each; existing files are kept. One failing file does not stop the rest: it is listed with its error.

Runs `fx_apply` (always runs here). JSON result: `FxApplyResult`.

Then runs `index_files` (changes the library; goes through the server serving it when one runs, else runs here).

| Argument or option | What it does |
|---|---|
| `CHAIN` (required) | A chain JSON file (`featherfoley fx modules` shows the format). |
| `SOUNDS` (required) | Sounds (file_id or path), audio files or folders; '-' reads them from stdin. |
| `--to` PATH (required) | The folder to write into. |
| `--recursive` / `-r` | Include subfolders of folders. |
| `--suffix` STR | Added to each name before the extension. Default: `""`. |
| `--trim-silence` | Cut the silence (below -50 dBFS, or --silence-threshold) from the start and end of the sound. |
| `--silence-threshold` FLOAT | With --trim-silence: quieter than this counts as silence, in dBFS (-120 to -1; default -50). A sound that never gets louder than it is left whole. |
| `--format` / `-f` STR | wav, flac, mp3, ogg or opus. Default: from the name. |
| `--bit-depth` INT | WAV 16/24/32 (float), FLAC 16/24. Default: the source's. |
| `--bitrate` INT | MP3, Ogg, Opus bitrate in kbps. Default 192. |
| `--sample-rate` INT | Resample the output (Hz). |
| `--no-index` | Do not index outputs written inside a library folder (they are by default). |

### `variations generate`

`featherfoley variations generate SOUND [OPTIONS]`

Make round-robin takes of one sound, one file each (<name>_var_01 and on). Settings left out keep their defaults; existing files are kept (a new name gets " (2)").

Runs `variations_generate` (always runs here). JSON result: `VariationsResult`.

Then runs `index_files` (changes the library; goes through the server serving it when one runs, else runs here).

| Argument or option | What it does |
|---|---|
| `SOUND` (required) | A file_id, an indexed path or any audio file. |
| `--to` PATH (required) | The folder to write the takes into. |
| `--count` / `-n` INT | Takes in a batch. Allowed: 1 to 12. Default 6. |
| `--style` STR | natural: pitch and length move together, as with a lighter or heavier object. fixed_length: every take keeps the source's length; only the body is stretched. Default natural. |
| `--pitch` FLOAT | Pitch spread, ± cents (100 is a semitone). Allowed: 0 to 1200. Default 100. |
| `--snap-to-notes` | Every take lands on a whole semitone from the source, so a tonal sound stays on notes; the pitch spread is then rounded down to whole semitones. Default False. |
| `--movement` FLOAT | Slow pitch drift over the body, ± cents. Allowed: 0 to 300. Default 0. |
| `--level` FLOAT | Level spread, ± dB. Allowed: 0 to 6. Default 1.5. |
| `--tone` FLOAT | Bright/dark tilt spread, ± dB; leans with the level. Allowed: 0 to 9. Default 2. |
| `--attack` FLOAT | Level of the hit against the body, ± dB. Allowed: 0 to 9. Default 2. |
| `--timing` FLOAT | The body moved against the hit, ± ms. Allowed: 0 to 10. Default 2. |
| `--tail` FLOAT | How far each take's tail gets its own fine structure, so overlapping tails do not comb against each other (%). Allowed: 0 to 100. Default 50. |
| `--seed` INT | Batch seed: the same sound, settings and seed give the same takes. Allowed: 0 to 4294967295. |
| `--chain` PATH | A chain JSON file run over the sound first. |
| `--format` / `-f` STR | wav, flac, mp3, ogg or opus. Default wav. |
| `--bit-depth` INT | WAV 16/24/32 (float), FLAC 16/24. Default: the source's. |
| `--bitrate` INT | MP3, Ogg, Opus bitrate in kbps. Default 192. |
| `--sample-rate` INT | Resample the output (Hz). |
| `--no-index` | Do not index outputs written inside a library folder (they are by default). |

### `split plan`

`featherfoley split plan SOUND [OPTIONS]`

List the pieces and cuts a split would make, without writing anything.

Runs `split_plan` (always runs here). JSON result: `SplitPlanResult`.

| Argument or option | What it does |
|---|---|
| `SOUND` (required) | A file_id, an indexed path or any audio file. |
| `--threshold` FLOAT | Quieter than this (dBFS) counts as silence. Default -45. |
| `--min-pause` FLOAT | A silence must last this long (ms) to become a cut; set it longer than the short pauses inside a line. Default 600. |
| `--padding` FLOAT | Pause kept before and after each piece (ms), never more than half the pause. Default 150. |
| `--min-piece` FLOAT | Pieces shorter than this (ms) merge into the neighbour across the shorter pause. Default 400. |
| `--join` FLOAT (repeatable) | Join the pieces at the cut whose pause holds this time (s), e.g. a cut's time from `split plan`, or at a --cut of this time. They become one file, the pause between them kept. Repeat for more. |
| `--cut` FLOAT (repeatable) | Also cut at this time (s), moved onto the nearest zero crossing. Repeat for more. |
| `--name` STR (repeatable) | Name a piece: NUMBER=NAME (the number from `split plan`), e.g. 3=door-slam. The name is its file name and its marker label. Repeat for more. |
| `--chain` PATH | A chain JSON file run over the sound first. |

### `split write`

`featherfoley split write SOUND [OPTIONS]`

Split a sound at its pauses and write the pieces, one file each (<name>_01 and on). Settings left out keep their defaults; existing files are kept (a new name gets " (2)").

Runs `split_write` (always runs here). JSON result: `SplitWriteResult`.

Then runs `index_files` (changes the library; goes through the server serving it when one runs, else runs here).

| Argument or option | What it does |
|---|---|
| `SOUND` (required) | A file_id, an indexed path or any audio file. |
| `--to` PATH (required) | The folder to write into. |
| `--threshold` FLOAT | Quieter than this (dBFS) counts as silence. Default -45. |
| `--min-pause` FLOAT | A silence must last this long (ms) to become a cut; set it longer than the short pauses inside a line. Default 600. |
| `--padding` FLOAT | Pause kept before and after each piece (ms), never more than half the pause. Default 150. |
| `--min-piece` FLOAT | Pieces shorter than this (ms) merge into the neighbour across the shorter pause. Default 400. |
| `--join` FLOAT (repeatable) | Join the pieces at the cut whose pause holds this time (s), e.g. a cut's time from `split plan`, or at a --cut of this time. They become one file, the pause between them kept. Repeat for more. |
| `--cut` FLOAT (repeatable) | Also cut at this time (s), moved onto the nearest zero crossing. Repeat for more. |
| `--name` STR (repeatable) | Name a piece: NUMBER=NAME (the number from `split plan`), e.g. 3=door-slam. The name is its file name and its marker label. Repeat for more. |
| `--leave-out` INT (repeatable) | Don't write this piece (its number in `split plan`). Repeat for more. |
| `--one-file` | One WAV (<name>.split.wav) with a marker per piece; a left-out piece is cut out of it with the pause after it. |
| `--fade-ms` FLOAT | Length (ms) of the fade in and out at each piece's cut edges. Default 10. |
| `--no-fade` | Write the pieces without fades. |
| `--chain` PATH | A chain JSON file run over the sound first. |
| `--format` / `-f` STR | wav, flac, mp3, ogg or opus. Default wav. |
| `--bit-depth` INT | WAV 16/24/32 (float), FLAC 16/24. Default: the source's. |
| `--bitrate` INT | MP3, Ogg, Opus bitrate in kbps. Default 192. |
| `--sample-rate` INT | Resample the output (Hz). |
| `--no-index` | Do not index outputs written inside a library folder (they are by default). |

### `loop find`

`featherfoley loop find SOUND [OPTIONS]`

List where a sound loops cleanly, best first.

Runs `loop_find` (always runs here). JSON result: `LoopFindResult`.

| Argument or option | What it does |
|---|---|
| `SOUND` (required) | A file_id, an indexed path or any audio file. |
| `--min-length` FLOAT | Shortest loop to suggest (s). Default: `1.5`. |
| `--end` FLOAT | Keep the loop's end here (s) and find starts for it. Default: both ends free. |
| `--window` FLOAT | Audio compared on each side of a join (ms). Default: `400`. |
| `--count` INT | Most suggestions to list. Default: `8`. |
| `--chain` PATH | A chain JSON file run over the sound first. |

### `loop write`

`featherfoley loop write SOUND [OPTIONS]`

Write a seamless loop of a sound (<name>.loop): its end crossfaded into its start. A WAV gets loop points a sampler reads; an existing file is kept (a new name gets " (2)").

Runs `loop_write` (always runs here). JSON result: `LoopWriteResult`.

Then runs `index_files` (changes the library; goes through the server serving it when one runs, else runs here).

| Argument or option | What it does |
|---|---|
| `SOUND` (required) | A file_id, an indexed path or any audio file. |
| `--to` PATH (required) | The folder to write into. |
| `--start` FLOAT | Loop start (s). Default: `0`. |
| `--end` FLOAT | Loop end (s). Default: the end of the sound. |
| `--fade` FLOAT | Crossfade length (ms) across the loop's seam; at most the loop. Default 350. |
| `--placement` STR | pre: the end blends into the audio just before the start; post: the start blends in from the audio just after the end; head: only the loop itself (it comes out one crossfade shorter); auto: pre, else post, else head, whichever has room. Default auto. |
| `--snap` / `--no-snap` | Move the points given onto the nearest rising zero crossing. |
| `--chain` PATH | A chain JSON file run over the sound first. |
| `--format` / `-f` STR | wav, flac, mp3, ogg or opus. Default wav. |
| `--bit-depth` INT | WAV 16/24/32 (float), FLAC 16/24. Default: the source's. |
| `--bitrate` INT | MP3, Ogg, Opus bitrate in kbps. Default 192. |
| `--sample-rate` INT | Resample the output (Hz). |
| `--no-index` | Do not index outputs written inside a library folder (they are by default). |

### `skill install`

`featherfoley skill install [AGENT] [OPTIONS]`

Write SKILL.md and a command reference generated from this version. Installing again updates both; run it after updating FeatherFoley.

| Argument or option | What it does |
|---|---|
| `AGENT` | claude (~/.claude/skills), codex (~/.codex/skills), or cursor or gemini (~/.agents/skills). With --project: .agents/skills, or .claude/skills for claude. |
| `--project` | Install into this folder's project, not your home. |
| `--dir` PATH | Install into DIR/featherfoley instead, for any other agent. |

### `skill uninstall`

`featherfoley skill uninstall [AGENT] [OPTIONS]`

Remove the skill (its two files; anything else you put in its folder stays).

| Argument or option | What it does |
|---|---|
| `AGENT` | The agent it was installed for. |
| `--project` | Remove it from this folder's project. |
| `--dir` PATH | Remove DIR/featherfoley instead. |

### `skill show`

`featherfoley skill show [OPTIONS]`

Print SKILL.md as Markdown (always, even when piped), e.g. to install it by hand.

| Argument or option | What it does |
|---|---|
| `--reference` | Print the generated command reference instead. |

## Result shapes

`AnalyzeResult`

- `count` (integer): Sounds measured or failed: one entry each.
- `sounds` (list of SoundAnalysis): In the order given.

`AvailableFilters`

- `formats` (list of string)
- `roots` (list of string)
- `sample_rates` (list of integer)
- `channels` (list of integer)
- `min_duration_s` (number)
- `max_duration_s` (number)
- `min_lufs` (number)
- `max_lufs` (number)
- `user_tags` (list of string)

`BandChange`

- `name` (string)
- `change_db` (number): How much louder (+) or quieter (-) the band got.

`BandInfo`

- `name` (string)
- `low_hz` (number)
- `high_hz` (number)
- `level_db` (number): The band's energy against the whole sound's (<= 0).

`BrowseItem`

- `file_id` (string)
- `path` (string)
- `filename` (string)
- `duration_s` (number)
- `format` (string)
- `sample_rate` (integer)
- `channels` (integer)
- `lufs_integrated` (number or null)
- `loop_score` (number or null)
- `tags_summary` (string): The most descriptive embedded tags on one line.
- `favorite` (boolean)
- `user_tags` (list of string)
- `note` (string)

`BrowseResult`

- `total` (integer): How many sounds match the filters, before paging.
- `offset` (integer)
- `count` (integer)
- `sounds` (list of BrowseItem)

`ChainChange`: What the chain did to the sound: its output against its input.

- `duration_change_s` (number)
- `peak_change_db` (number)
- `true_peak_change_db` (number)
- `rms_change_db` (number)
- `integrated_change_lu` (number or null): Null when either side is below the loudness gate.
- `loudness_range_change_lu` (number or null)
- `clipped_samples_added` (integer): Clipped samples in the output, minus the input's.
- `centroid_change_hz` (number or null): Brighter (+) or darker (-).
- `bands` (list of BandChange)

`ChunkInfo`

- `chunk_idx` (integer)
- `start_s` (number)
- `end_s` (number)

`CompactHit`: One search result, trimmed to what picking a sound needs.

- `file_id` (string)
- `path` (string)
- `filename` (string)
- `duration_s` (number)
- `format` (string)
- `sample_rate` (integer)
- `channels` (integer)
- `lufs_integrated` (number or null)
- `loop_score` (number or null)
- `tags_summary` (string): The most descriptive embedded tags on one line.
- `best_offset_s` (number): Start of the best-matching window, in seconds.
- `best_end_s` (number)
- `scores` (HitScores)
- `favorite` (boolean)
- `user_tags` (list of string)

`DescriptionScore`

- `description` (string)
- `score` (number): Audio-text similarity of the best-matching part, as search's clap_score.
- `whole_score` (number): Similarity of the sound as a whole.
- `match_level` (integer): 0 (very weak) to 4 (strong), graded like search results.
- `close_match` (boolean): Strong enough to count as a close match (level 2+).
- `best_start_s` (number): Start of the best-matching part, in the sound.
- `best_end_s` (number)

`DuplicateGroup`

- `count` (integer)
- `sounds` (list of DuplicateSound): Highest sample rate and largest file first: a suggestion of which to keep, not a judgement of quality.

`DuplicateSound`

- `file_id` (string)
- `path` (string)
- `filename` (string)
- `duration_s` (number)
- `format` (string)
- `sample_rate` (integer)
- `channels` (integer)
- `size_bytes` (integer)
- `tags_summary` (string): The most descriptive embedded tags on one line.
- `similarity` (number): Audio similarity to the group's first sound.

`DuplicatesResult`

- `compared` (integer): Sounds compared (the library, or what the filters keep).
- `total_groups` (integer): Groups found, before paging.
- `offset` (integer)
- `count` (integer)
- `groups` (list of DuplicateGroup): Largest groups first.

`EnvelopeInfo`

- `time_to_peak_s` (number or null): When the level peaks (5 ms RMS), from the start of the part measured.
- `attack_s` (number or null): Rise from 10% to 90% of the peak level: a few ms or less for a hit, longer for a swell. Read every 1 ms; noise-like sounds jitter by a few ms.
- `tail_s` (number or null): From the peak until the level falls 30 dB below it and stays there: how long it rings out.
- `tail_cut` (boolean): The level is still within 30 dB of the peak at the end: the tail is cut off or the sound sustains, so tail_s is a minimum.

`EvalQueryResult`

- `query_id` (string)
- `query` (string)
- `relevant_total_in_db` (integer)
- `recall_at_10` (number)
- `recall_at_50` (number)
- `mrr` (number)
- `ndcg_at_20` (number)
- `first_relevant_rank` (integer or null)
- `top_misses` (list of object)

`EvalResult`

- `variants` (list of EvalVariant)
- `report_markdown` (string): Path of the saved Markdown report.
- `report_json` (string): Path of the saved JSON report.
- `warnings` (list of string): Problems with the query set, e.g. no relevant files.

`EvalVariant`

- `variant_name` (string)
- `mean_recall_at_10` (number)
- `mean_recall_at_50` (number)
- `mean_mrr` (number)
- `mean_ndcg_at_20` (number)
- `query_results` (list of EvalQueryResult)

`ExportResult`

- `destination` (string)
- `zip` (boolean)
- `count` (integer)
- `total_bytes` (integer)
- `files` (list of ExportedFile)

`ExportedFile`

- `file_id` (string)
- `source` (string): The original file.
- `target` (string): The copy: a file path, or the name inside the zip.

`FormatInfo`

- `container` (string): The file's container, as probed.
- `codec` (string)
- `sample_rate` (integer)
- `channels` (integer)
- `bit_depth` (integer or null): Bits per sample; null for a lossy file.
- `float_samples` (boolean)
- `duration_s` (number): The whole file's length.

`FullHit`: A search result with every stored field, including the full embedded tag set.

- `file_id` (string)
- `path` (string)
- `filename` (string)
- `duration_s` (number)
- `format` (string)
- `sample_rate` (integer)
- `channels` (integer)
- `lufs_integrated` (number or null)
- `loop_score` (number or null)
- `tags_summary` (string): The most descriptive embedded tags on one line.
- `best_offset_s` (number): Start of the best-matching window, in seconds.
- `best_end_s` (number)
- `scores` (HitScores)
- `favorite` (boolean)
- `user_tags` (list of string)
- `root` (string)
- `folder` (string)
- `peak_dbfs` (number)
- `tags` (object)
- `search_text` (string)
- `best_chunk_idx` (integer)
- `has_match` (boolean)
- `note` (string)

`FxApplyResult`

- `destination` (string)
- `count` (integer): Files written.
- `failed` (integer): Files that failed; each has its error in `files`.
- `files` (list of RenderedFile)
- `in_library` (boolean): The destination is inside a library root, so `index_files` can index it.
- `indexed` (IndexFilesResult or null): Set when the CLI indexed the outputs right away.
- `warnings` (list of string)

`FxModule`

- `type` (string)
- `version` (integer): Put this in a chain file; older versions are migrated.
- `label` (string)
- `description` (string)
- `category` (string)
- `changes_length` (boolean)
- `params` (object): JSON Schema of the module's parameters.
- `presets` (list of object)

`FxModulesResult`

- `categories` (list of string)
- `modules` (list of FxModule)
- `chain_schema` (object): JSON Schema of a chain file.

`FxRenderResult`

- `file` (RenderedFile)
- `in_library` (boolean): The output is inside a library root, so `index_files` can index it.
- `indexed` (IndexFilesResult or null): Set when the CLI indexed the output right away.
- `warnings` (list of string): Clipping in the output, for one.

`FxTraceBand`

- `band` (string): low, mid or high.
- `most_down_db` (number): The most the band is turned down (dB, <= 0).
- `most_up_db` (number): The most the band is turned up (dB, >= 0).
- `gain_db` (list of number): The band's gain per step (dB, either way): the furthest from 0 in the step.

`FxTraceResult`

- `module` (string)
- `type` (string)
- `duration_s` (number): Length of the part traced.
- `most_reduction_db` (number): The most the module turns down (dB, <= 0).
- `most_reduction_at_s` (number): Where, from the start of the part traced.
- `step_s` (number): Seconds per value in the series.
- `reduction_db` (list of number): What the module turns down per step (dB, <= 0): the most in the step.
- `level_db` (list of number): The level the module reacts to per step (dB): the highest in the step. For the de-esser, the level above its frequency.
- `bands` (list of FxTraceBand): The multiband compressor's bands; empty for other modules. For it, reduction_db is the most any band is turned down. The level it gives the whole result back at the end is not in either.

`HitInfo`

- `start_s` (number): Where to cut in: the zero crossing just before the attack (per `start`), in the sound.
- `peak_s` (number): The hit's loudest sample.
- `end_s` (number): Where to cut out: where the level stays 30 dB under the hit's peak (on a zero crossing), or the next hit's start_s.
- `peak_dbfs` (number): The hit's loudest sample, in dBFS.
- `attack_s` (number): Rise from 10% to 90% of its peak level (5 ms RMS), from start_s on.
- `tail_s` (number): From its peak level to end_s.
- `tail_cut` (boolean): The next hit (or the end of the sound) comes before this one has died away: cut at end_s and its tail is shortened.

`HitScores`

- `rrf_score` (number): Fused rank score; higher is better.
- `clap_score` (number or null): Audio-text similarity, when the query used it.
- `bm25_score` (number or null): Keyword score, when the query used it.
- `match_level` (integer or null): Match strength from 0 (very weak) to 4 (strong), graded for the kind of search that found the sound; null when there is no audio score.
- `close_match` (boolean or null): The match is strong enough to count as a close one (level 2 or more).

`HitsResult`

- `count` (integer): Sounds searched or failed: one entry each.
- `sounds` (list of SoundHits): In the order given.

`IndexFilesResult`

- `count` (integer)
- `files` (list of IndexedFile)

`IndexResult`

- `scanned` (integer)
- `unchanged` (integer)
- `indexed_ok` (integer)
- `errors` (integer)
- `marked_missing` (integer)
- `chunks` (integer)
- `audio_seconds` (number)
- `elapsed_seconds` (number)
- `files_per_min` (number)
- `audio_hours_per_hour` (number)
- `gpu_memory_mb` (number)
- `offline_roots` (list of string): Roots that could not be read; their files were not marked missing.

`IndexStatus`

- `state` ("idle" \| "running" \| "error" \| "no_server"): The server's background indexer. no_server: no `featherfoley serve` runs for this library, so nothing indexes in the background (an index run started from another shell does not show here).
- `error` (string or null): Why the last background run failed.
- `scanned` (integer)
- `unchanged` (integer)
- `to_index` (integer)
- `indexed_ok` (integer)
- `errors` (integer)
- `marked_missing` (integer)
- `chunks` (integer)
- `elapsed_seconds` (number)
- `files_per_min` (number)
- `eta_seconds` (number)

`IndexedFile`

- `file_id` (string)
- `path` (string)
- `status` (string): ok, or error with the reason in `error`.
- `error` (string or null)

`LevelsInfo`

- `peak_dbfs` (number): Highest sample level.
- `true_peak_dbtp` (number): Highest level between samples (oversampled).
- `rms_dbfs` (number): Average level (RMS over all channels).
- `crest_factor_db` (number): Peak minus RMS: high for hits, low for drones.
- `dc_offset_percent` (number): Largest channel offset from zero, % of full scale.
- `clipped_samples` (integer): Samples in runs of 3 or more at full scale.

`LibraryCounts`

- `total_files` (integer)
- `ok_files` (integer)
- `error_files` (integer)
- `missing_files` (integer)

`LibraryStats`

- `total_files` (integer)
- `ok_files` (integer)
- `error_files` (integer)
- `missing_files` (integer)
- `total_chunks` (integer)
- `total_duration_s` (number)
- `total_duration_hours` (number)
- `total_size_bytes` (integer)
- `embedding_model` (string or null)
- `embedding_dim` (integer or null)
- `roots` (list of string)
- `formats` (map of integer)
- `favorites_count` (integer)

`LoopCandidateInfo`

- `number` (integer): The suggestion's number, from 1, best first.
- `start_s` (number)
- `end_s` (number)
- `duration_s` (number)
- `score` (number): How cleanly the end joins the start, 0 to 1.
- `period` (boolean): The length is the sound's own repetition period.

`LoopFindResult`

- `duration_s` (number): Length of the sound searched.
- `sample_rate` (integer)
- `candidates` (list of LoopCandidateInfo)
- `reason` (string or null): Why there are none.

`LoopWriteResult`

- `destination` (string)
- `file` (RenderedFile)
- `start_s` (number): Where the loop starts, once snapped and aligned.
- `end_s` (number): Where the loop ends, once snapped and aligned.
- `duration_s` (number): The loop's length (head placement: one fade shorter).
- `placement` ("pre" \| "post" \| "head"): The crossfade placement used (auto, or one without room, falls back).
- `fade_ms` (number): The crossfade used (head placement: at most half).
- `seam_score` (number): How smooth the wrap is and how well the crossfade holds the level, 0 to 1.
- `level_continuity` (number): How well the level holds through the crossfade, 0 to 1 (1 without one).
- `level_dev_db` (number): The crossfade's largest departure (dB) from the level of its two sides: negative is a dip.
- `in_library` (boolean): The destination is inside a library root, so `index_files` can index it.
- `indexed` (IndexFilesResult or null): Set when the CLI indexed the outputs right away.

`LoudnessInfo`

- `integrated_lufs` (number or null): Programme loudness (ITU-R BS.1770, gated); null when below -70 LUFS.
- `momentary_max_lufs` (number or null): Loudest 400 ms.
- `short_term_max_lufs` (number or null): Loudest 3 s.
- `loudness_range_lu` (number or null): Loudness range (EBU R 128): how much the loudness varies; null under 3 s.

`Measurements`: The measurements asked for; a group left out of `fields` is null.

- `levels` (LevelsInfo or null)
- `loudness` (LoudnessInfo or null)
- `silence` (SilenceInfo or null)
- `stereo` (StereoInfo or null): Two-channel sounds only.
- `spectrum` (SpectrumInfo or null)
- `onsets` (OnsetsInfo or null)
- `envelope` (EnvelopeInfo or null)
- `pitch` (PitchInfo or null)

`OnsetsInfo`

- `count` (integer): Events found (hits, steps, syllables).
- `times_s` (list of number): Their start times, about 20 ms precise; at most 200.

`OutputFormat`

- `format` (string): The value for `format`.
- `label` (string)
- `extension` (string)
- `lossless` (boolean): Takes a bit depth; otherwise a bitrate.
- `bit_depths` (list of integer): Allowed `bit_depth` values; 32 is float.
- `bitrates_kbps` (list of integer): Allowed `bitrate_kbps` values.
- `sample_rates` (list of integer): Allowed `sample_rate` values in Hz.

`OutputFormatsResult`

- `formats` (list of OutputFormat)
- `default_bit_depth` (integer): Bit depth when the source has none (lossy) or it is unknown.
- `default_bitrate_kbps` (integer)

`PathEntry`

- `file_id` (string)
- `path` (string): The path as indexed (forward slashes).
- `native_path` (string): The same path in this system's form, for a shell.
- `exists` (boolean): Whether the file is on disk now.

`PathsResult`

- `count` (integer)
- `paths` (list of PathEntry)

`PictureResult`

- `source` (string)
- `source_file_id` (string or null): Set when the sound is in the library.
- `chain_applied` (boolean): The picture is of the chain's output.
- `start_s` (number): Start of the part drawn, in the sound.
- `duration_s` (number): Length of the part drawn.
- `sample_rate` (integer)
- `channels` (integer)
- `view` (string)
- `width` (integer)
- `height` (integer)
- `png_base64` (string): The PNG: waveform lanes (peak range light, RMS darker, red marks at full scale) above a spectrogram (log frequency, 20 Hz at the bottom, loudest brightest, 90 dB range); time marks below in seconds of the sound.

`PitchInfo`

- `pitched_share` (number): Share of the audible frames with a clear pitch.
- `pitch_hz` (number or null): The dominant pitch (median of the pitched frames); null when under 20% of the frames are pitched (noise, impacts).
- `note` (string or null): The nearest note, A4 = 440 Hz.
- `cents` (number or null): How far the pitch is from that note.

`ProblemFile`

- `file_id` (string)
- `path` (string): The path as indexed (forward slashes).
- `native_path` (string): The same path in this system's form, for a shell.
- `status` ("error" \| "missing")
- `error` (string or null): Why indexing failed (for an error), as the decoder or indexer reported it.
- `on_disk` (boolean): Whether the file is on disk now. Every rescan tries error and missing files again: one that is back or fixed becomes a normal sound.
- `format` (string)
- `size_bytes` (integer)
- `indexed_at` (string or null): When the index last looked at the file (UTC).

`ProblemsResult`

- `errors` (integer): Files whose indexing failed (in the root, if one is given).
- `missing` (integer): Indexed files gone from disk (in the root, if given).
- `total` (integer): Files of the kind asked for, before paging.
- `offset` (integer)
- `count` (integer)
- `files` (list of ProblemFile): Sorted by path.

`QueryResults`

- `query` (string)
- `offset` (integer)
- `count` (integer)
- `total` (integer): How many sounds match, before paging.
- `results` (list of FullHit or CompactHit): Compact hits, or full hits when detail is set.

`RenderedFile`

- `source` (string)
- `source_file_id` (string or null): Set when the source is in the library.
- `target` (string or null): The file written; null when this one failed.
- `duration_s` (number or null)
- `sample_rate` (integer or null)
- `error` (string or null): Why this file failed.
- `peak_dbfs` (number or null): fx_render and fx_apply: the output's sample peak.
- `true_peak_dbtp` (number or null): fx_render and fx_apply: the output's true peak.

`RootEntry`

- `path` (string)
- `available` (boolean): Whether the folder can be read now (a drive may be off).

`RootsResult`

- `roots` (list of RootEntry): The library roots after the change.
- `changed` (boolean): False when the root was already there (add).
- `removed_files` (integer): Indexed sounds dropped with the root (remove).
- `indexing` (IndexStatus)
- `warnings` (list of string)

`SearchResult`

- `mode` ("hybrid" \| "audio_only" \| "keyword_only")
- `sort` ("relevance" \| "name_asc" \| "name_desc" \| "duration_asc" \| "duration_desc" \| "lufs_desc" \| "lufs_asc")
- `searches` (list of QueryResults): One entry per query, in the order given.

`SelectResult`

- `total` (integer): Sounds that match before the limit (a search: all hits).
- `count` (integer): Sounds the selection picks.
- `sounds` (list of SelectedSound)

`SelectedSound`

- `file_id` (string)
- `path` (string)
- `filename` (string)
- `duration_s` (number)

`SilenceInfo`

- `silent` (boolean): Nothing reaches -50 dBFS.
- `leading_silence_s` (number): Time before the first sample over -50 dBFS.
- `trailing_silence_s` (number): Time after the last sample over -50 dBFS.
- `noise_floor_dbfs` (number or null): Level of the quietest parts (10th percentile of 50 ms windows, digital silence left out); null when all of it is digital silence.

`SimilarResult`

- `reference` (string)
- `count` (integer)
- `results` (list of FullHit or CompactHit): Compact hits, or full hits when detail is set.

`SoundAnalysis`: One sound's measurements. When `error` is set, only `source` and `source_file_id` are.

- `levels` (LevelsInfo or null)
- `loudness` (LoudnessInfo or null)
- `silence` (SilenceInfo or null)
- `stereo` (StereoInfo or null): Two-channel sounds only.
- `spectrum` (SpectrumInfo or null)
- `onsets` (OnsetsInfo or null)
- `envelope` (EnvelopeInfo or null)
- `pitch` (PitchInfo or null)
- `source` (string)
- `source_file_id` (string or null): Set when the sound is in the library.
- `error` (string or null): Why this sound could not be measured.
- `chain_applied` (boolean): The measurements are of the chain's output.
- `start_s` (number or null): Start of the part measured, in the sound.
- `duration_s` (number or null): Length of the part measured.
- `sample_rate` (integer or null)
- `channels` (integer or null): Channels of the audio measured.
- `format` (FormatInfo or null): The sound's file.
- `before` (Measurements or null): With compare: the same measurements before the chain.
- `change` (ChainChange or null): With compare: what the chain changed.
- `warnings` (list of string): Clipping and other problems with the audio measured.

`SoundDetail`: Everything stored about one sound.

- `file_id` (string)
- `path` (string)
- `filename` (string)
- `root` (string)
- `size_bytes` (integer)
- `format` (string)
- `duration_s` (number)
- `sample_rate` (integer)
- `channels` (integer)
- `lufs_integrated` (number or null)
- `peak_dbfs` (number)
- `loop_score` (number or null)
- `tags` (object)
- `tags_summary` (string)
- `search_text` (string)
- `embedding_model` (string)
- `status` (string): ok, error or missing.
- `favorite` (boolean)
- `user_tags` (list of string)
- `note` (string)
- `chunks` (list of ChunkInfo): The embedded analysis windows.

`SoundHits`

- `source` (string)
- `source_file_id` (string or null): Set when the sound is in the library.
- `error` (string or null): Why this sound could not be searched.
- `duration_s` (number or null): The sound's length.
- `count` (integer): Hits found, also those max_hits leaves out.
- `hits` (list of HitInfo): In time order.

`SoundMatch`

- `source` (string)
- `source_file_id` (string or null)
- `best_description` (string or null): The description that fits best.
- `scores` (list of DescriptionScore): One per description, in the order given.
- `error` (string or null): Why this sound could not be scored.

`SpectrumInfo`

- `centroid_hz` (number or null): Brightness: the spectrum's centre of mass.
- `rolloff_hz` (number or null): 85% of the energy lies below this.
- `flatness` (number or null): 0 for a pure tone up to 1 for white noise.
- `bands` (list of BandInfo)

`SplitCutInfo`

- `at_s` (number): Where the cut is (the middle of its pause).
- `pause_start_s` (number)
- `pause_end_s` (number)
- `state` ("cut" \| "joined" \| "merged" \| "manual"): cut: splits here; joined: joined by joins_s; merged: joined because a side is shorter than min_piece_ms; manual: from cuts_s.

`SplitPiece`: One output file.

- `number` (integer): The piece's number, from 1.
- `name` (string): The name its file gets, without extension.
- `start_s` (number)
- `end_s` (number)
- `duration_s` (number): Its whole length, the pauses inside included.
- `ranges` (list of SplitRange): What was joined into it by joins_s, in order; one range when nothing was.

`SplitPlanResult`

- `duration_s` (number): Length of the sound split.
- `sample_rate` (integer)
- `count` (integer): Pieces.
- `pieces` (list of SplitPiece)
- `cuts` (list of SplitCutInfo)

`SplitRange`

- `start_s` (number)
- `end_s` (number)
- `duration_s` (number)

`SplitWriteResult`

- `destination` (string)
- `count` (integer): Files written.
- `files` (list of RenderedFile)
- `pieces` (list of SplitPiece): The pieces written.
- `in_library` (boolean): The destination is inside a library root, so `index_files` can index it.
- `indexed` (IndexFilesResult or null): Set when the CLI indexed the outputs right away.

`StatsResult`

- `database_path` (string)
- `stats` (LibraryStats)
- `available_filters` (AvailableFilters): Values the filters can take.

`StatusResult`

- `roots` (list of RootEntry)
- `indexing` (IndexStatus)
- `files` (LibraryCounts)

`StereoInfo`

- `correlation` (number or null): 1: the same in both channels; 0: unrelated; below 0: out of phase, which cancels in mono. Null when a channel is silent.
- `balance_db` (number): Left level minus right level.
- `mono_level_change_db` (number): Level change when folded to mono: 0 for identical channels, about -3 for unrelated ones, far below for out-of-phase content.
- `identical_channels` (boolean): Both channels hold the same samples.

`TextMatchResult`

- `count` (integer)
- `sounds` (list of SoundMatch): In the order given; sort by a description's score to rank them.

`UserDataEntry`

- `file_id` (string)
- `path` (string)
- `favorite` (boolean)
- `user_tags` (list of string)
- `note` (string)

`UserDataResult`

- `count` (integer)
- `sounds` (list of UserDataEntry): The sounds' user data after the change.

`VariationFile`

- `source` (string)
- `source_file_id` (string or null): Set when the source is in the library.
- `target` (string or null): The file written; null when this one failed.
- `duration_s` (number or null)
- `sample_rate` (integer or null)
- `error` (string or null): Why this file failed.
- `peak_dbfs` (number or null): fx_render and fx_apply: the output's sample peak.
- `true_peak_dbtp` (number or null): fx_render and fx_apply: the output's true peak.
- `take` (integer): The take's number in the batch, from 1.
- `semitones` (number): The take's overall pitch shift.
- `length_ratio` (number): Take length / source length.
- `level_db` (number): The take's level change.
- `tilt_db` (number): The take's bright (+) or dark (-) tilt.
- `attack_db` (number): The hit's level change against the body.
- `timing_ms` (number): How far the body moved against the hit.

`VariationsResult`

- `destination` (string)
- `seed` (integer): The batch seed; pass it again to make the same takes.
- `count` (integer): Files written.
- `files` (list of VariationFile)
- `in_library` (boolean): The destination is inside a library root, so `index_files` can index it.
- `indexed` (IndexFilesResult or null): Set when the CLI indexed the outputs right away.

## Effect modules

A chain file is JSON: `{"version": 1, "modules": [...], "output_gain_db": 0}`. Each module is `{"id": <any unique name>, "type": <type>, "version": <version>, "params": {...}}`, plus `"enabled": false` to bypass it. Modules run in list order. Leave out a parameter to use its default.

Chain file fields:

| Parameter | Type | Range or values | Default | Unit | What it does |
|---|---|---|---|---|---|
| `version` | 1 |  | 1 |  |  |
| `modules` | list of ModuleSpec |  |  |  |  |
| `output_gain_db` | number | -90.0 to 6.0 | 0.0 |  |  |
| `mono` | "off" \| "mix" \| "left" \| "right" | "off", "mix", "left", "right" | "off" |  | Fold the output to mono: mix (both channels), left or right; off keeps the channels. Applied after the output gain. |

Module entry fields:

| Parameter | Type | Range or values | Default | Unit | What it does |
|---|---|---|---|---|---|
| `id` | string |  |  |  |  |
| `type` | string |  |  |  |  |
| `version` | integer | 1 to  |  |  |  |
| `enabled` | boolean |  | true |  |  |
| `params` | object |  |  |  |  |

### `gain` (version 1, Level): Gain

Raise or lower the level.

| Parameter | Type | Range or values | Default | Unit | What it does |
|---|---|---|---|---|---|
| `gain_db` | number | -24.0 to 24.0 | 0.0 | dB | Raises or lowers the level by this many dB. Past 0 dBFS the result clips when it is saved; the Output meter shows it. |

### `normalize` (version 2, Level): Normalize

Scale so the highest peak, or the loudness, lands on a target level.

| Parameter | Type | Range or values | Default | Unit | What it does |
|---|---|---|---|---|---|
| `mode` | "peak" \| "loudness" | "peak", "loudness" | "peak" |  | Peak lines up the loudest sample; Loudness lines up how loud the sound sounds (integrated LUFS), so sounds normalized this way play at an even level. |
| `peak_dbfs` | number | -24.0 to 0.0 | -1.0 | dBFS | Scales the sound so its loudest peak lands exactly here. Around -1 dBFS leaves room for MP3 and Ogg encoding, which can push peaks up a little. |
| `target_lufs` | number | -40.0 to -5.0 | -16.0 | LUFS | Scales the sound so its integrated loudness lands here; the length stays the same. Peaks can pass 0 dBFS on a quiet, peaky sound: put a Limiter after it. A sound shorter than 0.4 s is measured whole, without gating, so treat it as approximate. Silence is left alone. |

### `clipper` (version 2, Dynamics): Clipper

Clip peaks relative to the sound's own peak; the knee sets how soft (0 is hard).

| Parameter | Type | Range or values | Default | Unit | What it does |
|---|---|---|---|---|---|
| `mix_pct` | number | 0.0 to 100.0 | 100.0 | % | How much of the processed sound you hear against the sound going in. 100% is fully processed; lower values blend the unprocessed sound back in. |
| `output_gain_db` | number | -24.0 to 24.0 | 0.0 | dB | Raises or lowers what comes out of this module, after the Mix. A Limiter's ceiling and a Clipper's threshold apply before it. |
| `reduction_db` | number | 0.0 to 12.0 | 3.0 | dB | Shaves this much off the loudest peaks of the sound reaching the Clipper, so a few stray peaks no longer hold a Normalize after it down. More than a few dB on sustained sound starts to distort. |
| `knee` | number | 0.0 to 1.0 | 0.5 |  | 0 is a hard clip at the threshold; higher values start bending earlier (up to 8 dB below it) for a rounder, less audible clip. |
| `oversample` | boolean |  | true |  | Clips at four times the sample rate so its harmonics don't fold back as aliasing (audible on hard clips of bright sounds). Off is a fast draft for long files; the save dialog says so while it is off. |

### `fades` (version 1, Shape): Fades

Fade in at the start, out at the end.

| Parameter | Type | Range or values | Default | Unit | What it does |
|---|---|---|---|---|---|
| `fade_in_ms` | number | 0.0 to 60000.0 | 0.0 | ms | Ramps the level up from silence over this long at the start of the sound reaching this module. |
| `fade_out_ms` | number | 0.0 to 60000.0 | 0.0 | ms | Ramps the level down to silence over this long at the end of the sound reaching this module. |
| `curve` | "cosine" \| "equal-power" \| "linear" | "cosine", "equal-power", "linear" | "cosine" |  | S-curve starts and ends gently; Fast attack rises quickly and holds the level up (equal power); Linear is a straight ramp. |

### `reverse` (version 1, Shape): Reverse

Play the sound backwards.

No parameters.

### `utility` (version 1, Shape): Utility

DC offset, polarity, channel swap and stereo width (0% is mono).

| Parameter | Type | Range or values | Default | Unit | What it does |
|---|---|---|---|---|---|
| `dc_remove` | boolean |  | false |  | Centers the waveform on zero by removing a constant offset: avoids clicks at cuts and loop seams, and frees headroom. |
| `invert_left` | boolean |  | false |  | Flips the left channel's polarity (on a mono file: the channel). Inverting one side of a stereo pair cancels what both sides share when summed to mono. |
| `invert_right` | boolean |  | false |  | Flips the right channel's polarity. Both inverted sounds the same as none. |
| `swap` | boolean |  | false |  | Mirrors the stereo image. |
| `width_pct` | number | 0.0 to 200.0 | 100.0 | % | Stereo width: 100% leaves it as is, 0% folds it to mono, 200% doubles the difference between left and right. Stereo files only. |

### `eq` (version 1, Tone): EQ

Five-band equalizer: cuts, shelves and bells.

| Parameter | Type | Range or values | Default | Unit | What it does |
|---|---|---|---|---|---|
| `mix_pct` | number | 0.0 to 100.0 | 100.0 | % | How much of the processed sound you hear against the sound going in. 100% is fully processed; lower values blend the unprocessed sound back in. |
| `output_gain_db` | number | -24.0 to 24.0 | 0.0 | dB | Raises or lowers what comes out of this module, after the Mix. A Limiter's ceiling and a Clipper's threshold apply before it. |
| `hp` | CutBand |  | {"on": false, "freq_hz": 80.0, "slope": 24} |  |  |
| `low` | ToneBand |  | {"on": false, "freq_hz": 120.0, "gain_db": 0.0, "q": 0.7071067811865476, "type": "shelf"} |  |  |
| `mid` | BellBand |  | {"on": true, "freq_hz": 1200.0, "gain_db": 0.0, "q": 1.0} |  |  |
| `high` | ToneBand |  | {"on": false, "freq_hz": 4500.0, "gain_db": 0.0, "q": 0.7071067811865476, "type": "shelf"} |  |  |
| `lp` | CutBand |  | {"on": false, "freq_hz": 16000.0, "slope": 24} |  |  |

`BellBand` fields:

| Parameter | Type | Range or values | Default | Unit | What it does |
|---|---|---|---|---|---|
| `on` | boolean |  | true |  |  |
| `freq_hz` | number | 20.0 to 20000.0 | 1200.0 | Hz |  |
| `gain_db` | number | -18.0 to 18.0 | 0.0 | dB |  |
| `q` | number | 0.3 to 10.0 | 1.0 |  |  |

`CutBand` fields:

| Parameter | Type | Range or values | Default | Unit | What it does |
|---|---|---|---|---|---|
| `on` | boolean |  | false |  |  |
| `freq_hz` | number | 20.0 to 20000.0 | 80.0 | Hz |  |
| `slope` | 12 \| 24 \| 36 \| 48 | 12, 24, 36, 48 | 24 |  |  |

`ToneBand` fields:

| Parameter | Type | Range or values | Default | Unit | What it does |
|---|---|---|---|---|---|
| `on` | boolean |  | false |  |  |
| `freq_hz` | number | 20.0 to 20000.0 | 1200.0 | Hz |  |
| `gain_db` | number | -18.0 to 18.0 | 0.0 | dB |  |
| `q` | number | 0.3 to 10.0 | 1.0 |  |  |
| `type` | "shelf" \| "bell" | "shelf", "bell" | "shelf" |  |  |

Presets (use their `params` as they are, or as a starting point):

- De-Rumble: `{"mix_pct": 100.0, "output_gain_db": 0.0, "hp": {"on": true, "freq_hz": 110.0, "slope": 24}, "low": {"on": true, "freq_hz": 120.0, "gain_db": -3.0, "q": 0.7071067811865476, "type": "shelf"}, "mid": {"on": true, "freq_hz": 1200.0, "gain_db": 0.0, "q": 1.0}, "high": {"on": false, "freq_hz": 4500.0, "gain_db": 0.0, "q": 0.7071067811865476, "type": "shelf"}, "lp": {"on": false, "freq_hz": 16000.0, "slope": 24}}`
- Warm Ambience: `{"mix_pct": 100.0, "output_gain_db": 0.0, "hp": {"on": true, "freq_hz": 60.0, "slope": 12}, "low": {"on": false, "freq_hz": 120.0, "gain_db": 0.0, "q": 0.7071067811865476, "type": "shelf"}, "mid": {"on": true, "freq_hz": 1200.0, "gain_db": 0.0, "q": 1.0}, "high": {"on": true, "freq_hz": 4500.0, "gain_db": -6.0, "q": 0.7071067811865476, "type": "shelf"}, "lp": {"on": true, "freq_hz": 2400.0, "slope": 12}}`
- Radio Comms: `{"mix_pct": 100.0, "output_gain_db": 0.0, "hp": {"on": true, "freq_hz": 420.0, "slope": 24}, "low": {"on": false, "freq_hz": 120.0, "gain_db": 0.0, "q": 0.7071067811865476, "type": "shelf"}, "mid": {"on": true, "freq_hz": 1400.0, "gain_db": 6.0, "q": 1.8}, "high": {"on": false, "freq_hz": 4500.0, "gain_db": 0.0, "q": 0.7071067811865476, "type": "shelf"}, "lp": {"on": true, "freq_hz": 3400.0, "slope": 24}}`

### `transient_shaper` (version 1, Dynamics): Transient shaper

Raise or lower the attack and the sustain of each hit apart, at any level.

| Parameter | Type | Range or values | Default | Unit | What it does |
|---|---|---|---|---|---|
| `mix_pct` | number | 0.0 to 100.0 | 100.0 | % | How much of the processed sound you hear against the sound going in. 100% is fully processed; lower values blend the unprocessed sound back in. |
| `output_gain_db` | number | -24.0 to 24.0 | 0.0 | dB | Raises or lowers what comes out of this module, after the Mix. A Limiter's ceiling and a Clipper's threshold apply before it. |
| `attack_db` | number | -24.0 to 24.0 | 0.0 | dB | Raises (punchier, snappier) or lowers (softer, further away) the start of each hit, whatever its level. |
| `sustain_db` | number | -24.0 to 24.0 | 0.0 | dB | Raises (fuller, more room and ring) or lowers (tighter, drier) what follows each hit while it dies away. |
| `attack_ms` | number | 5.0 to 100.0 | 20.0 | ms | How long the start of a hit counts as its attack. Short shapes only the click; longer takes in more of the body. |
| `sustain_ms` | number | 50.0 to 2000.0 | 200.0 | ms | How long the dying-away part counts as sustain after the level starts to fall. Longer reaches further into the tail. |

Presets (use their `params` as they are, or as a starting point):

- Punch: `{"mix_pct": 100.0, "output_gain_db": 0.0, "attack_db": 6.0, "sustain_db": 0.0, "attack_ms": 20.0, "sustain_ms": 200.0}`
- Soften attack: `{"mix_pct": 100.0, "output_gain_db": 0.0, "attack_db": -6.0, "sustain_db": 0.0, "attack_ms": 20.0, "sustain_ms": 200.0}`
- Tighten tail: `{"mix_pct": 100.0, "output_gain_db": 0.0, "attack_db": 0.0, "sustain_db": -9.0, "attack_ms": 20.0, "sustain_ms": 200.0}`
- Longer tail: `{"mix_pct": 100.0, "output_gain_db": 0.0, "attack_db": 0.0, "sustain_db": 6.0, "attack_ms": 20.0, "sustain_ms": 400.0}`
- Snappy and dry: `{"mix_pct": 100.0, "output_gain_db": 0.0, "attack_db": 6.0, "sustain_db": -6.0, "attack_ms": 10.0, "sustain_ms": 200.0}`

### `saturation` (version 1, Creative): Saturation

Add harmonics and soft compression: from warm and round to crunchy and distorted.

| Parameter | Type | Range or values | Default | Unit | What it does |
|---|---|---|---|---|---|
| `mix_pct` | number | 0.0 to 100.0 | 100.0 | % | How much of the processed sound you hear against the sound going in. 100% is fully processed; lower values blend the unprocessed sound back in. |
| `output_gain_db` | number | -24.0 to 24.0 | 0.0 | dB | Raises or lowers what comes out of this module, after the Mix. A Limiter's ceiling and a Clipper's threshold apply before it. |
| `character` | "soft" \| "tape" \| "hard" | "soft", "tape", "hard" | "soft" |  | Soft rounds the peaks off gently. Tape is rounder still, with a lift of the low end and a roll-off of the highs. Hard flattens the peaks: pushed far, it is distortion. |
| `drive_db` | number | 0.0 to 36.0 | 12.0 | dB | How hard the sound is pushed into the saturation. At 0 dB only the loudest peak reaches it; more adds more harmonics and squashes more of the sound. |
| `tone_pct` | number | -100.0 to 100.0 | 0.0 | % | Where the saturation lands: down saturates the low end (warm, thick), up the highs (bright, edgy). The sound's own balance is kept. |
| `output_db` | number | -24.0 to 12.0 | 0.0 | dB | Level after the saturation. The sound comes back at its own peak level first; this raises or lowers it from there. |
| `low_lift_db` | number | 0.0 to 6.0 | 2.0 | dB | Tape only: a gentle lift of the low end, as tape gives it. |
| `high_cut_hz` | number | 2000.0 to 20000.0 | 12000.0 | Hz | Tape only: where the highs start to roll off, as tape softens them. At the top of the range nothing is rolled off. |

Presets (use their `params` as they are, or as a starting point):

- Warm: `{"mix_pct": 100.0, "output_gain_db": 0.0, "character": "soft", "drive_db": 9.0, "tone_pct": -40.0, "output_db": 0.0, "low_lift_db": 2.0, "high_cut_hz": 12000.0}`
- Tape: `{"mix_pct": 100.0, "output_gain_db": 0.0, "character": "tape", "drive_db": 12.0, "tone_pct": 0.0, "output_db": 0.0, "low_lift_db": 2.0, "high_cut_hz": 12000.0}`
- Edge: `{"mix_pct": 100.0, "output_gain_db": 0.0, "character": "soft", "drive_db": 15.0, "tone_pct": 60.0, "output_db": 0.0, "low_lift_db": 2.0, "high_cut_hz": 12000.0}`
- Crunch: `{"mix_pct": 100.0, "output_gain_db": 0.0, "character": "hard", "drive_db": 12.0, "tone_pct": 0.0, "output_db": 0.0, "low_lift_db": 2.0, "high_cut_hz": 12000.0}`
- Fuzz: `{"mix_pct": 100.0, "output_gain_db": 0.0, "character": "hard", "drive_db": 30.0, "tone_pct": 20.0, "output_db": 0.0, "low_lift_db": 2.0, "high_cut_hz": 12000.0}`

### `bitcrusher` (version 1, Creative): Bitcrusher

Lower the bit depth and the sample rate for lo-fi grit.

| Parameter | Type | Range or values | Default | Unit | What it does |
|---|---|---|---|---|---|
| `mix_pct` | number | 0.0 to 100.0 | 100.0 | % | How much of the processed sound you hear against the sound going in. 100% is fully processed; lower values blend the unprocessed sound back in. |
| `output_gain_db` | number | -24.0 to 24.0 | 0.0 | dB | Raises or lowers what comes out of this module, after the Mix. A Limiter's ceiling and a Clipper's threshold apply before it. |
| `bits` | number | 1.0 to 24.0 | 8.0 | bit | How finely each sample's level is stored. Fewer bits add a hiss and grit that follow the sound, harshest on its quiet parts; at the top nothing is lost. |
| `rate_hz` | number | 500.0 to 192000.0 | 11025.0 | Hz | The lower sample rate the sound is held at. Lower loses more highs and folds them back as a metallic ring; at the sound's own rate or above, nothing changes. |

Presets (use their `params` as they are, or as a starting point):

- 8-bit: `{"mix_pct": 100.0, "output_gain_db": 0.0, "bits": 8.0, "rate_hz": 16000.0}`
- Old sampler: `{"mix_pct": 100.0, "output_gain_db": 0.0, "bits": 12.0, "rate_hz": 26000.0}`
- Crushed: `{"mix_pct": 100.0, "output_gain_db": 0.0, "bits": 4.0, "rate_hz": 48000.0}`
- Downsampled: `{"mix_pct": 100.0, "output_gain_db": 0.0, "bits": 24.0, "rate_hz": 4000.0}`
- Broken toy: `{"mix_pct": 100.0, "output_gain_db": 0.0, "bits": 3.0, "rate_hz": 2500.0}`

### `ring_modulator` (version 1, Creative): Ring modulator

Multiply the sound by a tone for metallic, robotic or bell-like timbres.

| Parameter | Type | Range or values | Default | Unit | What it does |
|---|---|---|---|---|---|
| `mix_pct` | number | 0.0 to 100.0 | 100.0 | % | How much of the processed sound you hear against the sound going in. 100% is fully processed; lower values blend the unprocessed sound back in. |
| `output_gain_db` | number | -24.0 to 24.0 | 0.0 | dB | Raises or lowers what comes out of this module, after the Mix. A Limiter's ceiling and a Clipper's threshold apply before it. |
| `freq_hz` | number | 1.0 to 8000.0 | 440.0 | Hz | The frequency of the tone the sound is multiplied by. Low values throb and roughen it, values near its own pitch turn it metallic, high ones add glassy, bell-like partials. Never above what the sound's sample rate can hold. |

Presets (use their `params` as they are, or as a starting point):

- Throb: `{"mix_pct": 100.0, "output_gain_db": 0.0, "freq_hz": 8.0}`
- Robot: `{"mix_pct": 100.0, "output_gain_db": 0.0, "freq_hz": 50.0}`
- Metallic: `{"mix_pct": 100.0, "output_gain_db": 0.0, "freq_hz": 440.0}`
- Bell: `{"mix_pct": 100.0, "output_gain_db": 0.0, "freq_hz": 1250.0}`
- Glass: `{"mix_pct": 100.0, "output_gain_db": 0.0, "freq_hz": 3000.0}`

### `frequency_shifter` (version 1, Creative): Frequency shifter

Move every frequency up or down by a fixed number of Hz.

| Parameter | Type | Range or values | Default | Unit | What it does |
|---|---|---|---|---|---|
| `mix_pct` | number | 0.0 to 100.0 | 100.0 | % | How much of the processed sound you hear against the sound going in. 100% is fully processed; lower values blend the unprocessed sound back in. |
| `output_gain_db` | number | -24.0 to 24.0 | 0.0 | dB | Raises or lowers what comes out of this module, after the Mix. A Limiter's ceiling and a Clipper's threshold apply before it. |
| `shift_hz` | number | -500.0 to 500.0 | 20.0 | Hz | How far every frequency in the sound is moved, up (positive) or down (negative), by the same number of Hz. Unlike a pitch shift this breaks the harmonic relations: a few Hz beats slowly against the original, tens to hundreds sound eerie and bell-like. |

Presets (use their `params` as they are, or as a starting point):

- Slow beat: `{"mix_pct": 100.0, "output_gain_db": 0.0, "shift_hz": 3.0}`
- Detune: `{"mix_pct": 100.0, "output_gain_db": 0.0, "shift_hz": 15.0}`
- Eerie: `{"mix_pct": 100.0, "output_gain_db": 0.0, "shift_hz": 60.0}`
- Sci-fi down: `{"mix_pct": 100.0, "output_gain_db": 0.0, "shift_hz": -120.0}`
- Alien: `{"mix_pct": 100.0, "output_gain_db": 0.0, "shift_hz": 300.0}`

### `comb_resonator` (version 1, Creative): Comb / resonator

Ring the sound at a chosen pitch with a very short feedback delay.

| Parameter | Type | Range or values | Default | Unit | What it does |
|---|---|---|---|---|---|
| `mix_pct` | number | 0.0 to 100.0 | 100.0 | % | How much of the processed sound you hear against the sound going in. 100% is fully processed; lower values blend the unprocessed sound back in. |
| `output_gain_db` | number | -24.0 to 24.0 | 0.0 | dB | Raises or lowers what comes out of this module, after the Mix. A Limiter's ceiling and a Clipper's threshold apply before it. |
| `pitch_hz` | number | 20.0 to 5000.0 | 220.0 | Hz | The pitch the sound rings at: the short feedback delay lasts one cycle of it. Low values give a pipe or a hum, high ones a metallic buzz. Never above what the sound's sample rate can hold. |
| `amount_pct` | number | 0.0 to 95.0 | 80.0 | % | How much of the ring is fed back, which sets how long it lasts and how strong the pitch stands out. 0 changes nothing. At the highest values a tone at the pitch gets much louder, so follow it with a Limiter if it peaks. The ring is cut where the sound ends. |

Presets (use their `params` as they are, or as a starting point):

- Pipe: `{"mix_pct": 100.0, "output_gain_db": 0.0, "pitch_hz": 110.0, "amount_pct": 85.0}`
- Tuned noise: `{"mix_pct": 100.0, "output_gain_db": 0.0, "pitch_hz": 330.0, "amount_pct": 92.0}`
- Metal: `{"mix_pct": 100.0, "output_gain_db": 0.0, "pitch_hz": 880.0, "amount_pct": 90.0}`
- Bell ring: `{"mix_pct": 100.0, "output_gain_db": 0.0, "pitch_hz": 1760.0, "amount_pct": 95.0}`
- Subtle colour: `{"mix_pct": 100.0, "output_gain_db": 0.0, "pitch_hz": 220.0, "amount_pct": 45.0}`

### `multiband_compressor` (version 1, Dynamics): Multiband compressor

Even out the low, mid and high bands separately, turning loud parts down and quiet parts up.

| Parameter | Type | Range or values | Default | Unit | What it does |
|---|---|---|---|---|---|
| `mix_pct` | number | 0.0 to 100.0 | 100.0 | % | How much of the processed sound you hear against the sound going in. 100% is fully processed; lower values blend the unprocessed sound back in. |
| `output_gain_db` | number | -24.0 to 24.0 | 0.0 | dB | Raises or lowers what comes out of this module, after the Mix. A Limiter's ceiling and a Clipper's threshold apply before it. |
| `low_up_pct` | number | 0.0 to 100.0 | 80.0 | % | How much the quiet parts of the low band are turned up, towards one level shared by all bands. 100 lifts them the most, noise included; 0 lifts nothing. |
| `low_down_pct` | number | 0.0 to 100.0 | 80.0 | % | How much the loud parts of the low band are turned down, towards one level shared by all bands. 100 holds them nearly flat; 0 turns nothing down. |
| `mid_up_pct` | number | 0.0 to 100.0 | 80.0 | % | How much the quiet parts of the mid band are turned up, towards one level shared by all bands. 100 lifts them the most, noise included; 0 lifts nothing. |
| `mid_down_pct` | number | 0.0 to 100.0 | 80.0 | % | How much the loud parts of the mid band are turned down, towards one level shared by all bands. 100 holds them nearly flat; 0 turns nothing down. |
| `high_up_pct` | number | 0.0 to 100.0 | 80.0 | % | How much the quiet parts of the high band are turned up, towards one level shared by all bands. 100 lifts them the most, noise included; 0 lifts nothing. |
| `high_down_pct` | number | 0.0 to 100.0 | 80.0 | % | How much the loud parts of the high band are turned down, towards one level shared by all bands. 100 holds them nearly flat; 0 turns nothing down. |
| `depth_pct` | number | 0.0 to 100.0 | 100.0 | % | Scales all three bands together, both ways. Lower values keep more of the original dynamics; it changes how much each band is evened out, where Mix blends the whole sound back. The result always gets its peak level back, so more depth usually sounds louder. |
| `low_hz` | number | 40.0 to 1000.0 | 120.0 | Hz | Where the low band ends and the mid band begins. |
| `high_hz` | number | 500.0 to 12000.0 | 2500.0 | Hz | Where the mid band ends and the high band begins. Kept at least an octave above the low / mid split. |
| `attack_ms` | number | 0.1 to 100.0 | 2.0 | ms | How fast the turning down follows a rise in level. Short ones catch every hit but can sound grabby; longer ones let the start of each hit through. |
| `release_ms` | number | 5.0 to 1000.0 | 120.0 | ms | How fast the gain lets go after a fall in level. Short ones sound dense and lively (and can pump); longer ones sound smoother. |

Presets (use their `params` as they are, or as a starting point):

- Dense and loud: `{"mix_pct": 100.0, "output_gain_db": 0.0, "low_up_pct": 100.0, "low_down_pct": 100.0, "mid_up_pct": 100.0, "mid_down_pct": 100.0, "high_up_pct": 100.0, "high_down_pct": 100.0, "depth_pct": 100.0, "low_hz": 120.0, "high_hz": 2500.0, "attack_ms": 1.0, "release_ms": 80.0}`
- Even out: `{"mix_pct": 100.0, "output_gain_db": 0.0, "low_up_pct": 40.0, "low_down_pct": 40.0, "mid_up_pct": 40.0, "mid_down_pct": 40.0, "high_up_pct": 40.0, "high_down_pct": 40.0, "depth_pct": 100.0, "low_hz": 120.0, "high_hz": 2500.0, "attack_ms": 2.0, "release_ms": 120.0}`
- Bring up detail: `{"mix_pct": 100.0, "output_gain_db": 0.0, "low_up_pct": 30.0, "low_down_pct": 20.0, "mid_up_pct": 80.0, "mid_down_pct": 20.0, "high_up_pct": 100.0, "high_down_pct": 20.0, "depth_pct": 100.0, "low_hz": 120.0, "high_hz": 2500.0, "attack_ms": 2.0, "release_ms": 120.0}`
- Hold the peaks: `{"mix_pct": 100.0, "output_gain_db": 0.0, "low_up_pct": 0.0, "low_down_pct": 80.0, "mid_up_pct": 0.0, "mid_down_pct": 80.0, "high_up_pct": 0.0, "high_down_pct": 80.0, "depth_pct": 100.0, "low_hz": 120.0, "high_hz": 2500.0, "attack_ms": 2.0, "release_ms": 120.0}`
- Tight low end: `{"mix_pct": 100.0, "output_gain_db": 0.0, "low_up_pct": 30.0, "low_down_pct": 100.0, "mid_up_pct": 20.0, "mid_down_pct": 20.0, "high_up_pct": 20.0, "high_down_pct": 20.0, "depth_pct": 100.0, "low_hz": 120.0, "high_hz": 2500.0, "attack_ms": 2.0, "release_ms": 120.0}`
- Gentle glue: `{"mix_pct": 100.0, "output_gain_db": 0.0, "low_up_pct": 50.0, "low_down_pct": 50.0, "mid_up_pct": 50.0, "mid_down_pct": 50.0, "high_up_pct": 50.0, "high_down_pct": 50.0, "depth_pct": 50.0, "low_hz": 120.0, "high_hz": 2500.0, "attack_ms": 10.0, "release_ms": 200.0}`

### `pitch` (version 1, Creative): Pitch

Shift the pitch without changing the length.

| Parameter | Type | Range or values | Default | Unit | What it does |
|---|---|---|---|---|---|
| `semitones` | number | -24.0 to 24.0 | 0.0 | st | Shifts the pitch by this many semitones (12 is an octave) without changing the length. |
| `cents` | number | -100.0 to 100.0 | 0.0 | ct | Fine pitch in cents (100 cents is a semitone), added to the semitones. |

### `compressor` (version 1, Dynamics): Compressor

Turn loud parts down to even out the dynamics; makeup gain brings the level back up.

| Parameter | Type | Range or values | Default | Unit | What it does |
|---|---|---|---|---|---|
| `mix_pct` | number | 0.0 to 100.0 | 100.0 | % | How much of the processed sound you hear against the sound going in. 100% is fully processed; lower values blend the unprocessed sound back in. |
| `output_gain_db` | number | -24.0 to 24.0 | 0.0 | dB | Raises or lowers what comes out of this module, after the Mix. A Limiter's ceiling and a Clipper's threshold apply before it. |
| `threshold_db` | number | -60.0 to 0.0 | -18.0 | dB | The level above which the sound is turned down. Lower values compress more of the sound. |
| `ratio` | number | 1.0 to 20.0 | 4.0 | :1 | How strongly levels above the threshold are reduced: at 4:1, a level 8 dB over the threshold comes out 2 dB over it. 1:1 does nothing; 20:1 is close to limiting. |
| `attack_ms` | number | 0.1 to 300.0 | 10.0 | ms | How quickly the gain comes down once the level goes over the threshold. Short attacks catch transients; longer ones let the start of each hit through. |
| `release_ms` | number | 5.0 to 3000.0 | 100.0 | ms | How quickly the gain recovers once the level drops back under the threshold. Short releases can pump on sustained sound; long ones smooth it out. |
| `knee_db` | number | 0.0 to 18.0 | 6.0 | dB | How gradually compression sets in around the threshold: 0 dB starts it abruptly at the threshold, wider knees ease into it over this many dB. |
| `makeup_db` | number | 0.0 to 36.0 | 0.0 | dB | Raises the compressed sound by this much to win back the level the compression took away. |
| `auto_makeup` | boolean |  | true |  | Raises the compressed sound by an amount worked out from the threshold, ratio and knee, so it stays about as loud as before. Turn it off to set Makeup by hand. |
| `detection` | "rms" \| "peak" | "rms", "peak" | "rms" |  | How the level is measured. RMS follows the average loudness for smooth, even compression; Peak reacts to every peak for tighter control. |

Presets (use their `params` as they are, or as a starting point):

- Vocal smooth: `{"mix_pct": 100.0, "output_gain_db": 0.0, "threshold_db": -24.0, "ratio": 3.0, "attack_ms": 25.0, "release_ms": 300.0, "knee_db": 9.0, "makeup_db": 0.0, "auto_makeup": true, "detection": "rms"}`
- Vocal fast: `{"mix_pct": 100.0, "output_gain_db": 0.0, "threshold_db": -18.0, "ratio": 4.0, "attack_ms": 1.0, "release_ms": 60.0, "knee_db": 3.0, "makeup_db": 0.0, "auto_makeup": true, "detection": "peak"}`
- Punch: `{"mix_pct": 100.0, "output_gain_db": 0.0, "threshold_db": -24.0, "ratio": 4.0, "attack_ms": 30.0, "release_ms": 120.0, "knee_db": 3.0, "makeup_db": 0.0, "auto_makeup": true, "detection": "peak"}`
- Sustain: `{"mix_pct": 100.0, "output_gain_db": 0.0, "threshold_db": -40.0, "ratio": 6.0, "attack_ms": 0.5, "release_ms": 80.0, "knee_db": 6.0, "makeup_db": 0.0, "auto_makeup": true, "detection": "peak"}`
- Pumping: `{"mix_pct": 100.0, "output_gain_db": 0.0, "threshold_db": -30.0, "ratio": 10.0, "attack_ms": 5.0, "release_ms": 180.0, "knee_db": 0.0, "makeup_db": 0.0, "auto_makeup": true, "detection": "peak"}`
- Parallel: `{"mix_pct": 40.0, "output_gain_db": 0.0, "threshold_db": -36.0, "ratio": 10.0, "attack_ms": 1.0, "release_ms": 100.0, "knee_db": 0.0, "makeup_db": 0.0, "auto_makeup": true, "detection": "peak"}`

### `de_esser` (version 1, Cleanup): De-esser

Tame harsh, hissing high frequencies (sibilance) when they get loud.

| Parameter | Type | Range or values | Default | Unit | What it does |
|---|---|---|---|---|---|
| `mix_pct` | number | 0.0 to 100.0 | 100.0 | % | How much of the processed sound you hear against the sound going in. 100% is fully processed; lower values blend the unprocessed sound back in. |
| `output_gain_db` | number | -24.0 to 24.0 | 0.0 | dB | Raises or lowers what comes out of this module, after the Mix. A Limiter's ceiling and a Clipper's threshold apply before it. |
| `intensity_pct` | number | 0.0 to 100.0 | 50.0 | % | How readily harsh high frequencies are turned down. Raise it until the sharp sounds are tamed; 0% does nothing. |
| `max_reduction_db` | number | 0.0 to 48.0 | 12.0 | dB | The most the high frequencies can be turned down. Lower values keep more of the sharpness on the loudest moments. |
| `frequency_hz` | number | 500.0 to 8000.0 | 3000.0 | Hz | Where the reduced range starts: sound above this frequency is turned down, sound below it is left alone. At low sample rates the highest settings are out of reach and the highest one possible is used. |

Presets (use their `params` as they are, or as a starting point):

- Gentle: `{"mix_pct": 100.0, "output_gain_db": 0.0, "intensity_pct": 30.0, "max_reduction_db": 6.0, "frequency_hz": 5000.0}`
- Lower voice: `{"mix_pct": 100.0, "output_gain_db": 0.0, "intensity_pct": 50.0, "max_reduction_db": 10.0, "frequency_hz": 4000.0}`
- Higher voice: `{"mix_pct": 100.0, "output_gain_db": 0.0, "intensity_pct": 50.0, "max_reduction_db": 10.0, "frequency_hz": 5500.0}`
- Strong: `{"mix_pct": 100.0, "output_gain_db": 0.0, "intensity_pct": 75.0, "max_reduction_db": 18.0, "frequency_hz": 4500.0}`

### `gate` (version 1, Dynamics): Gate

Turn quiet parts down or off: noise between sounds, tails, room spill.

| Parameter | Type | Range or values | Default | Unit | What it does |
|---|---|---|---|---|---|
| `mix_pct` | number | 0.0 to 100.0 | 100.0 | % | How much of the processed sound you hear against the sound going in. 100% is fully processed; lower values blend the unprocessed sound back in. |
| `output_gain_db` | number | -24.0 to 24.0 | 0.0 | dB | Raises or lowers what comes out of this module, after the Mix. A Limiter's ceiling and a Clipper's threshold apply before it. |
| `threshold_db` | number | -80.0 to 0.0 | -40.0 | dB | The level below which the sound is turned down. Raise it to cut more of the quiet parts. |
| `ratio` | number | 1.0 to 20.0 | 10.0 | :1 | How steeply levels below the threshold are turned down: at 2:1, a level 5 dB under the threshold comes out 10 dB under it. Low ratios soften quiet parts (expansion), high ratios shut them off (gating). 1:1 does nothing. |
| `range_db` | number | 0.0 to 80.0 | 40.0 | dB | The most the sound is turned down while the gate is closed. Small values only lower the quiet parts; large values silence them. |
| `attack_ms` | number | 0.1 to 300.0 | 1.0 | ms | How quickly the gate opens once the level rises over the threshold. Short attacks keep the start of each hit; longer ones fade it in. |
| `release_ms` | number | 5.0 to 3000.0 | 100.0 | ms | How quickly the gate closes once the level falls under the threshold. Short releases cut tails off; long ones let them ring out. |
| `knee_db` | number | 0.0 to 18.0 | 6.0 | dB | How gradually the gate closes around the threshold: 0 dB switches abruptly at the threshold, wider knees ease in over this many dB. |

Presets (use their `params` as they are, or as a starting point):

- Gentle expander: `{"mix_pct": 100.0, "output_gain_db": 0.0, "threshold_db": -50.0, "ratio": 2.0, "range_db": 12.0, "attack_ms": 2.0, "release_ms": 200.0, "knee_db": 6.0}`
- Dialogue: `{"mix_pct": 100.0, "output_gain_db": 0.0, "threshold_db": -45.0, "ratio": 4.0, "range_db": 20.0, "attack_ms": 1.0, "release_ms": 150.0, "knee_db": 6.0}`
- Tight hits: `{"mix_pct": 100.0, "output_gain_db": 0.0, "threshold_db": -30.0, "ratio": 20.0, "range_db": 60.0, "attack_ms": 0.1, "release_ms": 50.0, "knee_db": 0.0}`
- Hard gate: `{"mix_pct": 100.0, "output_gain_db": 0.0, "threshold_db": -40.0, "ratio": 20.0, "range_db": 80.0, "attack_ms": 0.5, "release_ms": 120.0, "knee_db": 0.0}`

### `limiter` (version 1, Dynamics): Limiter

Hold every peak under a ceiling; drive pushes the sound into it to make it louder.

| Parameter | Type | Range or values | Default | Unit | What it does |
|---|---|---|---|---|---|
| `mix_pct` | number | 0.0 to 100.0 | 100.0 | % | How much of the processed sound you hear against the sound going in. 100% is fully processed; lower values blend the unprocessed sound back in. |
| `output_gain_db` | number | -24.0 to 24.0 | 0.0 | dB | Raises or lowers what comes out of this module, after the Mix. A Limiter's ceiling and a Clipper's threshold apply before it. |
| `drive_db` | number | 0.0 to 24.0 | 0.0 | dB | Raises the sound by this much before it is limited, so more of it is held at the ceiling and it gets louder overall. 0 dB only catches the peaks above the ceiling. |
| `ceiling_db` | number | -24.0 to 0.0 | -1.0 | dB | The highest peak level that comes out. Peaks that would pass it are turned down to it. |
| `attack_ms` | number | 0.1 to 80.0 | 5.0 | ms | How far ahead the limiter looks for a peak, and how long it takes to turn the sound down before it. Short attacks keep transients sharp but can distort; longer ones are smoother. |
| `release_ms` | number | 1.0 to 8000.0 | 50.0 | ms | How quickly the gain recovers after a peak. Short releases keep the sound loud but can distort or pump; long ones are smoother but hold the level down longer. |

Presets (use their `params` as they are, or as a starting point):

- Catch peaks: `{"mix_pct": 100.0, "output_gain_db": 0.0, "drive_db": 0.0, "ceiling_db": -1.0, "attack_ms": 5.0, "release_ms": 50.0}`
- Louder: `{"mix_pct": 100.0, "output_gain_db": 0.0, "drive_db": 6.0, "ceiling_db": -1.0, "attack_ms": 5.0, "release_ms": 100.0}`
- Loudest: `{"mix_pct": 100.0, "output_gain_db": 0.0, "drive_db": 12.0, "ceiling_db": -1.0, "attack_ms": 2.0, "release_ms": 60.0}`
- Smooth: `{"mix_pct": 100.0, "output_gain_db": 0.0, "drive_db": 3.0, "ceiling_db": -1.0, "attack_ms": 20.0, "release_ms": 400.0}`

### `de_noise` (version 1, Cleanup): De-noise

Turn down steady background noise such as hiss, hum and room tone.

| Parameter | Type | Range or values | Default | Unit | What it does |
|---|---|---|---|---|---|
| `mix_pct` | number | 0.0 to 100.0 | 100.0 | % | How much of the processed sound you hear against the sound going in. 100% is fully processed; lower values blend the unprocessed sound back in. |
| `output_gain_db` | number | -24.0 to 24.0 | 0.0 | dB | Raises or lowers what comes out of this module, after the Mix. A Limiter's ceiling and a Clipper's threshold apply before it. |
| `reduction_db` | number | 1.0 to 40.0 | 12.0 | dB | How far the noise is turned down. More removes more of it, and past about 20 dB what remains can start to sound watery. |
| `auto_floor` | boolean |  | true |  | Measures the noise in the sound's quietest stretches and sets Floor from it. Turn it off to set Floor by hand, for a sound with no quiet stretch to measure. |
| `floor_db` | number | -80.0 to -20.0 | -50.0 | dB | The level of the noise to remove: everything around it and below is treated as noise. Set it just above the hiss you hear in the quiet parts. |

Presets (use their `params` as they are, or as a starting point):

- Light: `{"mix_pct": 100.0, "output_gain_db": 0.0, "reduction_db": 6.0, "auto_floor": true, "floor_db": -50.0}`
- Medium: `{"mix_pct": 100.0, "output_gain_db": 0.0, "reduction_db": 12.0, "auto_floor": true, "floor_db": -50.0}`
- Strong: `{"mix_pct": 100.0, "output_gain_db": 0.0, "reduction_db": 24.0, "auto_floor": true, "floor_db": -50.0}`
