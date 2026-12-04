# ADR 0013: CLI-First Agent Interface; MCP as a Thin Adapter

- **Status:** Accepted
- **Date:** 2026-12-01
- **Amends:** [Build Spec](../../build_spec.md) §4.6 (CLI) and §8 (MCP Server)

## Context

sfx-search has three ways in: the web UI, the `sfxsearch` CLI and an MCP server. AI agents are
an important user of the library (search it, pull sounds, process them), and the agent world has
moved since the MCP server was built (M4):

- **Coding agents run shell commands well.** Claude Code, Codex, Cursor and similar agents work in
  a terminal on the user's machine. Models know shell conventions, CLI output composes (pipes,
  `jq`, files), and `--help` plus a skill means nothing is loaded into the context up front.
- **Agent Skills became a cross-vendor standard.** A skill is a folder with a `SKILL.md` (name,
  description, instructions); agents read the name and description at startup and the rest when a
  task needs it. Anthropic donated the standard to the Agentic AI Foundation (Linux Foundation)
  and reports more than 70 platforms adopting it since December 2025 (self-reported figure).
- **The reference case: Unity.** Unity shipped a standalone `unity` CLI that turns the running
  Editor into a local command server (JSON output, a predictable exit-code contract), installs
  agent skills with `unity skill install <agent>`, and deprecated its in-Editor MCP server in
  favor of it. Unity kept `unity mcp`, the CLI's MCP mode, as fully supported for agents that
  cannot run shell commands.
- **MCP is not going away.** It moved to the Agentic AI Foundation in December 2025, and its
  largest revision (2026-07-28) made the protocol stateless. Chat clients without a shell
  (desktop and web chat apps) and agents on another machine still reach tools through MCP.
- **The "CLI beats MCP" numbers are contested.** A widely quoted benchmark (100% vs 72%
  reliability, 4-32x tokens for MCP) is not independently verified; another analysis found the
  two close once tool design was controlled for. The defensible conclusion is the common one:
  a CLI where the agent works as the user on their machine, MCP where the client has no shell or
  needs structured remote access.

Research done 2026-12-01; sources at the end. Most sources are vendor posts and essays, marked as
such where they carry numbers.

### Where sfx-search stands

| | CLI (`backend/cli.py`) | MCP (`backend/mcp_server.py`, `sfxsearch serve --mcp`) |
|---|---|---|
| Search, similar | yes, `--json` on both | `search_sounds`, `find_similar` |
| Several queries at once | no | `batch_search` |
| One file's full metadata | no | `get_sound` |
| Library stats | `stats` (table only) | `library_stats` |
| Index, serve, eval | yes | no |
| Tags, favorites, notes, roots | no | no |
| Studio / effects chain | no | no |
| Execution | in-process: each search call opens the store and, for text queries, loads the CLAP model (cold start per call; not measured) | in-process, model stays loaded while the server runs |

The two surfaces were written separately and already differ. Neither covers library
management or the effects chain, which is where an agent would add the most (processing sounds,
not only finding them).

## Decision

1. **The CLI is the primary interface for agents and scripts.** Every capability the app has is
   a CLI command, and a capability is not done until its command exists.
2. **One command layer.** Each capability is defined once (name, typed parameters, typed result,
   errors) in a shared module. The CLI, the MCP adapter and, where it fits, the HTTP API call that
   layer; none of them carries its own logic. This is what keeps the surfaces from drifting.
3. **A stable output contract.**
   - `--json` on every command (to be decided in CLI1: also by default when stdout is not a terminal);
   - data on stdout, logs and progress on stderr;
   - documented exit codes (0 ok, 2 usage, 3 not found, 4 model or index mismatch, 5 backend
     unavailable, 1 other);
   - errors as JSON (`{"error": {"code", "message"}}`) under `--json`;
   - result schemas documented, and versioned when they change incompatibly.
4. **The CLI uses the running server when there is one.** If `sfxsearch serve` runs locally,
   commands go to it (model already loaded, instant answers); otherwise they run in-process.
   Commands report which one they used (stderr, and a field in `--json` output).
5. **An agent skill ships with the app.** A `SKILL.md` in the Agent Skills format (what the tool
   is, when to use it, the common workflows, the output contract), installed with
   `sfxsearch skill install <agent>`, plus agent-oriented CLI reference docs generated from the
   command layer.
6. **MCP stays, as a thin adapter.** `sfxsearch mcp` (replacing `serve --mcp`) exposes the
   command layer as MCP tools, generated, not hand-written. It is kept for clients without a shell
   and for remote agents (LAN, [ADR 0008](0008-lan-access-from-other-machines.md)). Dropping it
   entirely was considered and rejected: it would cut off chat clients and remote agents to save
   a small, generated layer.
7. **Effects chains are JSON files.** Chains (the [ADR 0011](0011-backend-effects-chain.md)
   format) are saved and loaded as files, so `sfxsearch fx render` / `fx apply` can take them as
   arguments. This settles the open storage question of the "Save / load chains" roadmap item:
   files, not the `user_data` table.

## Milestones

Each milestone is evaluated before the next, like the FX milestones. Batch processing through the
CLI (CLI4) delivers the CLI half of the "Batch apply chain" roadmap item; the UI half stays on the
roadmap.

| Milestone | Scope | Evaluate |
|---|---|---|
| **CLI0: Decisions on paper** | This ADR; amend Build Spec §4.6 and §8 when CLI1 lands | The user accepts the ADR |
| **CLI1: Command layer and output contract** | Shared command module; today's commands moved onto it; `--json`, stdout / stderr split, exit codes and JSON errors everywhere; parity with MCP today (`detail` for `get_sound`, several queries per `search`, `stats --json`). Tests per command (exit codes, schemas) | pytest; a script run of each command with `--json` piped into `jq` |
| **CLI2: Server-backed execution** | Discover a running local server (config host/port), call it, fall back to in-process; report the mode. Measure cold vs warm latency per command on the Windows box | The latency numbers; behavior with the server stopped, starting and busy |
| **CLI3: Library commands** | Roots (list, add, remove), index status and start, tags, favorites, notes, file paths for reveal, multi-file export (also serves the "Library: Multi-select download" item from scripts) | pytest; round trips against a test library |
| **CLI4: Audio commands** | `fx modules` (registry with parameter schemas), `fx render <chain.json> <in> -o <out>`, `fx apply <chain.json>` over files, a folder or search results, output format options, save into the library (indexed); chains as JSON files with schema and module versions, migrated on load | pytest per command; a batch run on a real folder |
| **CLI5: Agent skill and docs** | `SKILL.md` (Agent Skills format), `sfxsearch skill install <agent>`, generated command reference, `--help` text reviewed for agents | An agent completes scripted tasks (find, audition-free selection by metadata, process, save) from the skill alone |
| **CLI6: MCP adapter** | `sfxsearch mcp` generated from the command layer (stdio and streamable HTTP); the hand-written `mcp_server.py` removed; the MCP SDK brought to the 2026-07-28 spec if it is not already (dependency change: sign-off first) | The same tasks as CLI5 from an MCP-only chat client |

## Consequences

- One place to add a capability; the CLI, MCP and API cannot disagree about it.
- Breaking change: `serve --mcp` becomes `mcp`, and MCP tool names and result shapes may change
  to match the commands. MCP client configs need updating once (CLI6 notes it in the changelog).
- The CLI's output becomes a public contract: schema changes need versioning and tests.
- Server-backed execution adds a discovery and fallback path to test, and a local-only rule (a
  CLI must not silently drive a remote server unless asked).
- Not decided here: whether the web UI also moves onto the command layer (only where it fits),
  packaging the CLI as a standalone install, and auth for remote agents beyond
  [ADR 0008](0008-lan-access-from-other-machines.md).

## Resolved in CLI1

The points item 3 left to CLI1:

- JSON is the default when stdout is not a terminal (agents and scripts always pipe);
  `--no-json` forces the human view, `--json` forces JSON on a terminal.
- Under JSON an error goes to stdout as `{"error": {"code", "message"}}`, so stdout always holds
  exactly one JSON document; a one-line message also goes to stderr. Command-line parse errors
  follow the same rule.
- Error codes are finer than exit codes: `usage` and `invalid_argument` exit 2, `not_found` 3,
  `model_mismatch` 4, `backend_unavailable` 5, `failed` and `internal` 1
  (`EXIT_CODES` in `backend/commands.py`).
- Invalid input is an error, never silently corrected: `k` outside its range, a blank query,
  non-finite or reversed filter ranges, an unknown eval variant, a `--config` path that does not
  exist.
- `search` takes its query as unquoted words (one query); further queries of a batch use
  `-q/--query`, so a forgotten pair of quotes never splits one search into several.
- stdout and stderr are UTF-8 whatever the console code page.

## Resolved in CLI2

How item 4 (the CLI uses the running server) works:

- Only commands marked `server=True` in the registry go to a server: the read-only, quick ones.
  Long or file-writing commands (index, eval) always run in the calling process.
- The CLI only ever calls `127.0.0.1` on the configured `[server] port`, never the bind host, so
  it cannot drive another machine. The server's `/api/commands/{name}` refuses LAN clients.
- The server must serve the CLI's library with the CLI's model: `/api/health` reports its
  database path and embedding model (to local clients only) and the CLI compares both with its
  own config. Otherwise the server's other settings apply. Loopback calls bypass any proxy
  settings. Relative paths are made absolute on the CLI side, since the server has its own
  working directory.
- Default: try the server, fall back in-process (quietly when nothing listens, with a stderr line
  when a server answered but could not be used). `--server` requires it (exit 5 otherwise),
  `--in-process` skips it. JSON output carries `"execution": "server" | "in-process"`. A server
  that took the command but did not answer in time is an error (exit 5), not a fallback, so a
  slow command never runs twice; an answer the CLI cannot parse (another app version) falls back.
- The CLI imports neither torch nor LanceDB until a command runs in-process, so a call the server
  answers costs only Python start-up plus one local request.

## Resolved in CLI3

Library commands change the library, which the server also writes (its background indexer, the
web UI's saves). How the two are kept apart:

- **One writer per library.** A command marked `writes=True` goes to the server serving the
  library when one runs, and runs in-process only when none does. On the server, the store's
  write lock orders it with the server's own writers; two processes writing one LanceDB index
  have no such lock. A write never falls back next to a server for its library: `--in-process`
  is refused (exit 2), a server that answers but cannot take the command (an older version) is an
  error (exit 5, restart it), and so is a server that took a write but did not confirm it.
  `index` is a write that never runs on the server, so it is refused while one serves the
  library; `rescan` starts the server's background indexer instead (`--wait` follows it).
- **Same library, not same model.** Only commands that embed a query (`uses_model`: search,
  similar) need the server to run the CLI's model; the rest, writes included, only need it to
  serve the CLI's database.
- **Known gap:** the CLI looks for a server on the config's `[server] port` only. `serve --port`
  with another port warns that the CLI will not find it, and library changes from the CLI would
  then be written next to it.
- Root changes are saved where the web UI saves them (`settings.json` in the data folder), so a
  server, a CLI process and the UI see the same roots. The web UI does not refresh by itself
  after a change from the CLI.
- Changes that name sounds fail as a whole when one is unknown, before anything is written.
  `export` copies originals and never overwrites: a name that is taken gets ` (2)`, and a folder
  export that fails midway takes back its copies.
- Sounds can be piped in: `-` reads file_ids or paths from stdin, as UTF-8 with any BOM removed.

## Resolved in CLI4

- **A chain file is the Studio's chain document without `region` and `stop_after`**: the
  `ChainSpec` of [ADR 0011](0011-backend-effects-chain.md) (`version`, `modules` with each
  module's `type`, `version`, `enabled`, `params`, and `output_gain_db`). The trim is per sound
  and the module view is a Studio state, so a chain file that sets either is refused. Module
  parameters of older versions are migrated on load; `featherfoley fx modules --json` carries
  the chain file's schema and every module's parameter schema. The Studio's Save / Load (the UI
  half on the roadmap) uses the same format.
- **Rendering runs in the calling process**, never on the server: it needs neither the search
  model nor the index, and a batch would hold a server request open for minutes.
- **Output:** the ADR 0006 formats and options, plus resampling (`sample_rate`, limited per
  format). A file that exists is never overwritten: `fx render` refuses, `fx apply` names the copy
  ` (2)`. Each file is written through a temporary file, so a failure leaves nothing behind.
- **Batches report per file.** One file that cannot be decoded or rendered is listed with its
  error and the rest go on; only a batch with nothing written is an error.
- **Saving into the library is indexing.** Outputs written inside a library root are indexed with
  `index_files`, a library write (so through the server serving the library, with its model). The
  CLI does this after rendering unless `--no-index`; an indexing failure leaves the files written
  and is reported on stderr, not as the command's error.

## Resolved in CLI5

- **The skill is two files.** `SKILL.md` (`backend/agent_skill/`) is written by hand and organized
  by task; `reference.md` is generated by `featherfoley skill install` from the installed code, so
  every command, option, result field and effect module it lists matches that version. Reinstalling
  after an update refreshes both; other files in the skill folder are left alone.
- **The CLI names what it runs.** CLI words do not always match command names (`roots list` runs
  `status`), so each Typer command declares the commands it runs with `cli._runs`, and the
  generator reads the Typer app for names, arguments and options. Tests fail when a command is not
  reachable from the CLI, or when `SKILL.md` names a command or option that does not exist.
- **Install targets:** `claude` goes to Claude Code's skills folder (honoring `CLAUDE_CONFIG_DIR`);
  `codex`, `cursor` and `gemini` share the cross-agent `.agents/skills`; `--project` installs into
  the current folder and `--dir` anywhere else. These folders move between agent releases
  (`skill.AGENT_SKILL_DIRS`).
- **`skill show` prints Markdown even when piped:** its output is a document, not a result.
- **Checked by an agent working from the skill alone**: find, filter by metadata, favorite and tag,
  browse, render and batch-apply a chain, zip, find similar, and undo, each right the first time.

## Resolved in CLI6

- **`featherfoley mcp` replaces `serve --mcp`**, on the MCP Python SDK 2.x (the 2026-07-28 spec).
  Tools are generated from `COMMANDS` and named after the commands; the hand-written tools and
  their names (`search_sounds`, `batch_search`, `get_sound`, ...) are gone, as item 6 allowed.
- **Not every command is a tool:** `index` (hours long, refused while a server serves the library;
  `rescan` asks the server) and `eval` (a developer's tool) stay CLI-only, and `index_files` runs as
  the second half of `fx_render` and `fx_apply`, as in the CLI.
- **Tools run where the CLI would run the command.** The CLI's routing moved to
  `backend/dispatch.py` and both front ends use it, so the one-writer rule and the model check hold
  for MCP clients too. The MCP process keeps its own model only when no server serves the library.
- **Errors are the CLI's error object** (`{"error": {"code", "message"}}`) with `isError` set.
  Arguments that fail the input schema get the SDK's own message.
- **Over HTTP beyond loopback the tools are read-only**: tools that change the library or write
  files are not served, as for LAN clients of the web app
  ([ADR 0023](0023-lan-clients-are-read-only.md)). Authentication for remote agents is still not
  decided here.
- **Paths are on the machine running FeatherFoley.** An MCP client has no working directory there,
  so chains go inline as JSON objects and paths should be absolute.

## Resolved after CLI6

- **The reference has a repository copy**, `docs/cli-reference.md`, checked by a test against the
  generator; the installed copy stays the one agents read, since it matches the installed version.
  Generated defaults are written the same on every machine (paths with `/`), or the check would
  depend on the OS.
- **`skill uninstall`** removes the skill's own two files and the folder only when nothing else
  is in it.
- **MCP also offers resources** (the effect module reference, the library status) and prompts
  for common requests; prompts that change things are left out where the tools are read-only.
  `rescan` takes `wait`; the wait holds the process's command lock only per progress check, so
  other tools answer meanwhile.

## Corrected after CLI6

- Codex reads user skills from `~/.codex/skills`, not `~/.agents/skills` (`.agents/skills` is its
  project folder), so install targets are per scope: `skill.AGENT_SKILL_DIRS` holds a user and a
  project folder for each agent. Gemini CLI reads `.agents/skills` in both scopes.

## Sources (2026-12-01)

- Unity: [Unity CLI as the replacement for the in-Editor MCP server](https://docs.unity.com/en-us/unity-cli/replace-mcp-server-unity-cli.md),
  [Meet the Unity CLI](https://unity.com/blog/meet-the-unity-cli)
- MCP governance and spec: [AAIF: MCP 2026-07-28](https://aaif.io/blog/mcp-2026-07-28-whats-changing-and-how-to-migrate),
  [Model Context Protocol (Wikipedia)](https://en.wikipedia.org/wiki/Model_Context_Protocol)
- Agent Skills: [Anthropic: donating Agent Skills to the AAIF](https://www.anthropic.com/news/donating-agent-skills-to-the-agentic-ai-foundation),
  [agentskills.io](https://agentskills.io/)
- CLI vs MCP (opinion and vendor posts): [Firecrawl](https://www.firecrawl.dev/blog/mcp-vs-cli),
  [manveerc on Substack](https://manveerc.substack.com/p/mcp-vs-cli-ai-agents),
  [CircleCI](https://circleci.com/blog/mcp-vs-cli)
