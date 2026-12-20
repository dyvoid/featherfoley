# AGENTS.md

<!-- Advisory cap: 100 lines. At the cap, remove or relocate content; do not extend past it. -->

This file governs how AI agents behave in this repository. FeatherFoley is a local, offline search
engine and sound-design studio for a personal SFX library: a Python backend (indexer, hybrid search,
effects chain, CLI, MCP) and a React web UI ([README](README.md), [overview](docs/architecture/overview.md)).

**Before any git work** (commits, branches, merges) **read [Git Strategy](docs/git-strategy.md) in
full.** Do not commit, branch, or merge from partial recollection of the rules.

At session start read only what the task needs, in this order: `PICKUP.md`; the overview section the
task touches and the ADRs it links; for review work, [Review Decisions](docs/review-decisions.md).
UI or visual work: read [DESIGN](DESIGN.md) in full first and use dyvoided components and tokens; check every element against it before handoff.

## AI Instructions
- Needs human review before it lands: the list in [Git Strategy](docs/git-strategy.md#code-review),
  plus anything touching secrets. Flag those files when you change them.
- Build for where the project is going, not the prototype: rework a bad structure properly rather
  than patching around it, and ask before widening a change beyond its root cause.
- Scope check: every proposal or plan shown to the user splits scope in the message itself into
  "What you asked for" and "Extras I'd add (not built unless you say yes)". Extras default to out;
  approving the proposal never approves an extra that was not listed separately. Never build UI,
  settings screens or features that were not asked for, even when a brief mentions them; ask first.

### What docs hold
Docs carry what a reader cannot get by opening the code; write for someone extending the system
months from now, not a log of this change. Touch a doc when asked, when a change makes a claim in it
wrong (fix or delete that claim), or for the roadmap and PICKUP below.
- **Keep:** what a system is for, how its parts connect, contracts and gotchas, how to extend it, and
  where tunables live (file and setting names, not values).
- **Leave out:** current values, inventories and narration of code. Test each line: would a reader
  go wrong without it, and could they not find it in a minute?
- **No status:** never "not reviewed yet", "on branch X", "merged via PR #n" or dates. Review, merge
  and branch state go in the chat reply only. A claim that needs an "as of" date belongs in an ADR.
- `docs/ROADMAP.md` lists open work only: update a row's status as it moves and delete it when the
  feature is finished or dropped.
- `PICKUP.md` answers "what to do next and why": overwrite-only, sections Next task, Open work and
  Open questions. Update it when you finish or stop, then run `scripts/check-pickup.sh`.
- ADRs are for costly-to-reverse structural decisions, not tuning, and the only append-only record:
  supersede one with a new ADR and leave the old text intact.

### Reporting
When you build or change something audible, visible or tunable, end your reply with a "Where to
tweak it" list: per knob, the file and setting (`config.toml` key, module parameter in
`backend/fx/modules.py`, CSS token, constant), what raising or lowering it does, and its current value.
Never claim a runtime, audio or visual result you did not observe; say what you could not run.

### Never do
- Commit directly to `main` (it moves only at a release), or to `develop` except the two cases in [Git Strategy](docs/git-strategy.md#branch-protection)
- Delete or rename files without being asked
- Make a structural decision without recording an ADR in `docs/adr/`
- Change a system an ADR covers without reading it first; if the change goes against it, stop and ask
- Add a dependency without explicit instruction, even a well-known one
- Add a row to `docs/ROADMAP.md` without the user's explicit permission

## Python (`backend/`)
- Python 3.11+ with `uv` only (commit `uv.lock`). Type hints on every function; run
  `scripts/check.sh` (or `check.ps1`) before calling changes done: CI's own static checks, mypy
  also as on Linux. `--full` adds pytest and e2e; run the tests you touched instead while building.
- Baseline hardware is in the [overview's Constraints](docs/architecture/overview.md#constraints) (8 GB VRAM, batch 32, `fp16` under `inference_mode`). The
  user's machines vary; ask before changing VRAM budgets, batch sizes or model checkpoints.
- Windows paths: handle Unicode, extended-length (>260 chars) and case-insensitive forward-slash
  normalization when computing `file_id` or manifest keys.

## Web (`web/`)
- `npm` only; commit `package-lock.json`. TypeScript strict, React, Vite, the vendored `dyvoided.2`
  kit (`web/src/design-system/`, from `dyvoid/dyvoided-design-system`; re-vendor `components.css`
  alone, since `tokens/` holds app overrides). No other UI framework or styling system unprompted.
- Use the kit's compound structures (`ds-*`) over re-skinned native inputs (`DsRange`, `DsSelect`,
  `ds-segmented`, `DsKnob`). One audio stream plays at a time.
- Accents by category, never per element: `--primary` user intent, `--accent-2` live audio signal,
  `--accent-1` processing, `--accent-3` machine-proposed, `--success/--danger/--warning` status only.
- Verify with `scripts/check.sh` (or `check.ps1`), as for Python; for keyboard, focus or dialog
  changes also the e2e specs for the area you touched plus `smoke.spec.ts`
  (`npx playwright test <files>`). CI runs
  the full e2e suite on every push, so run it locally (`npm run test:e2e`) only when you change
  shared code: `web/e2e/fixtures.ts`, the app shell or keyboard routing. A new keyboard rule still
  needs a Keyboard Contract row and a test. Browser checks reuse `web/e2e/fixtures.ts` (typed mock
  of every `/api/*` route).

## Handing off
When the user wants to try a branch, or only using it can judge it, serve it as a test link
instead of asking them to switch branches: see [Test Links](docs/git-strategy.md#test-links). Not
every handoff needs one.

## Review & fix rounds (multi-agent)
- Cheaper subagents find and verify (reproduce, mark VERIFIED or SUSPECTED, propose a fix plan) and
  change nothing until the orchestrator approves the plan. The orchestrator reviews every diff and
  runs the checks before committing.
- Mechanical, local fixes go back to the finding agent. The orchestrator writes fixes in shared,
  interaction-heavy code (Studio and library keyboard handlers, the indexer's missing/offline logic,
  library save endpoints): subagent fixes there kept breaking neighboring behavior.
- Each round: point agents at Review Decisions (do not re-report) and the Keyboard Contract, and have
  them reuse `web/e2e/fixtures.ts`. Stop after a round with no major issues, then do one bounded
  low-hanging-fruit pass. Rejected findings go into Review Decisions; new keyboard rules into the
  contract with a test.
- A release candidate's review goes further: our own agents share blind spots, and reviewing only
  past hotspots missed real bugs. Assign every file to a finding agent, CSS and docs included,
  and have each list what it read. Ask the user for a review by a different model as well, and
  verify its findings the same way. Stop only when that outside review finds no major issue, not
  when our agents come up empty. A fresh agent reviews the fix commits once before the branch
  lands.
- Dev servers on distinct ports; stop the real `node .../vite` process, not the npm wrapper and not
  with `pkill -f` (it can match the caller's shell).

## Machine tooling
Tools vary per machine ([docs/tooling.md](docs/tooling.md): probe and fallback per tool). Never probe
at session start; when a task needs a tool, probe that one, once per session. If it is absent, tell
the user and ask before taking the fallback. Never install a tool unasked.

## Where facts live
Each fact has one home. Link to it; do not copy it into a second file.

| Fact | Home |
|---|---|
| What the project is and how to run it | [README](README.md) |
| System structure, components, data flow | [Architecture Overview](docs/architecture/overview.md) |
| Why a choice was made | [ADR Log](docs/adr/) |
| Branching, commits, merging, review gates, CI | [Git Strategy](docs/git-strategy.md) |
| Open features and their status | [Roadmap](docs/ROADMAP.md) |
| Optional local tools and how to probe for them | [Tooling](docs/tooling.md) |
| Keyboard/focus rules (each has an e2e test) | [Keyboard Contract](docs/testing/keyboard-contract.md) |
| Findings deliberately not fixed | [Review Decisions](docs/review-decisions.md) |
| Product intent and visual identity | [PRODUCT](PRODUCT.md), [DESIGN](DESIGN.md) |
| Third-party licenses and credits (add a row with each new dependency or vendored file) | [Third-Party Notices](THIRD_PARTY_NOTICES.md) |
| What to do next and why | [PICKUP](PICKUP.md) |
