# Git Strategy for FeatherFoley

## Core Approach: Develop Branch, Releases on Main

`develop` is the integration branch: all work lands there. `main` follows releases only and moves
when a release is cut, so it always matches the latest released version. Feature branches are
short-lived (hours, not days) and branch from `develop`. Everything merges fast or gets scrapped.

Direct commits to `develop` are the exception, not the norm -- see
[Branch Protection](#branch-protection) for the cases where they're allowed. Nothing is committed to
`main` directly.

---

## Branch Naming

Format: `<type>/<short-kebab-description>`, where type is `feat`, `fix`, `docs`, `refactor` or `chore`.

```
feat/master-fader
fix/windows-long-path-hash
docs/branch-naming
refactor/indexer-manifest
chore/lock-python-deps
```

Never keep an auto-generated platform name (`claude/project-thread-xxxx` and the like), and never
push work under one. A remote agent session is assigned such a branch at start: rename it before the
first push (`git branch -m <proper-name>`), or create the proper branch and push that. Pushing to any
branch name is allowed from remote sessions.

---

## Merging

- **Fast-forward only** -- no merge commits, history stays linear. Never merge `develop` or `main` into a branch.
- **Rebase onto `develop`** before landing, pushed or not. A pushed branch that fell behind `develop` is
  rebased and force-pushed (`--force-with-lease`) by whoever owns it; branches are short-lived and
  single-owner, so this rewrites nothing anyone else holds. An agent that cannot force-push asks
  the user to rebase it.
- **Land locally**: fast-forward `develop` to the branch and push. GitHub's merge button makes a merge
  commit, so don't use it.
- **Landing includes cleanup**: delete the branch, local and remote, as part of the same step.
  Nothing is left behind for later.
- **No squashing** -- each atomic commit is a meaningful unit; squashing destroys the audit trail
- **Releases**: once a release's work is feature complete, two gates run in order, each finished
  with all its fixes landed on `develop`: a full UI audit (the impeccable skill, checked against
  [DESIGN](../DESIGN.md)), then a full code review and tech-debt analysis. Only then fast-forward
  `main` to `develop` (or to the release commit on it), then tag. Same rules: no merge commits, no
  GitHub merge button. Fixes for a released version land on `develop` first like any other work.

---

## Test Links

A way for the user to try a branch without switching branches or restarting anything: a test
server of the branch, on a machine of theirs, with their checkout, running app, config and library
untouched. It is a tool, not a step every handoff has to go through.

- **When:** when the user asks for one, or when the change is something only using it can judge
  (look, feel, sound, interaction). A basic fix with passing checks is handed off as a branch.
- **Where:** a reachable machine of the user's. A cloud thread pushes the named branch first; the
  user fetches it, then it is served from there. A local thread serves its own branch.
- **How:** `uv run --no-project python scripts/serve_worktree.py <branch>` (see the script's header).
  It keeps one worktree in a `featherfoley-test/` folder next to the checkout and moves it to the
  branch, so the Python environment and node_modules are installed once and reused; it builds the
  web UI and serves it on port 8800 with a copy of the library index and waveform cache, so edits made
  while testing never reach the real library. Run it as a background process and give the user
  `http://127.0.0.1:8800`. Afterwards `--stop` ends the server (found by its port, and only if it
  runs from the test folder) and `--remove` also deletes the worktree.
- **Checking it yourself:** drive the served branch in a browser only where the change needs it
  (an interaction or keyboard behavior the checks can't cover), and keep it to what that change
  touches. Not for a basic fix.
- **One at a time:** one test server runs at once. Stop yours (kill the process tree) when the
  user is done. Leave the worktree in place (it is the cache); `--remove` deletes it.
- **Cold start:** the search model loads on start, so search works about a minute after the link
  does. Say so in the handoff.
- **Never** write pid, port or lock files for it, and never serve on the app's own port.

---

## Commits

One commit = one reviewable concern, not one task or prompt session. A session that touches several
unrelated things (a bug fix, a perf change, a docs migration, a new dependency) produces several
commits, in the order a reviewer would want to read them.

**Split when any of these is true:**

- You can't describe the commit in one sentence without "and"
- The changes touch unrelated files or concerns, even if they landed in the same session
- Reverting one part shouldn't force reverting the other
- The change mixes categories that have their own prefix below (`feat` + `fix` + `docs`)

**Keep together** what only makes sense as one unit: a behavior change and the test that pins it, a
rename applied across the files it touches, a refactor and the call sites it requires. Each commit
should leave the tree in a working state (lints, type checks and tests pass).

AI-generated code has no inherent intent -- the commit message is the only record of *why* this code
exists. Use [Conventional Commits](https://www.conventionalcommits.org):

```
feat(index): add deterministic 10s/5s audio windowing
fix(decode): handle extended-length Windows paths in ffprobe call
chore(deps): lock Python dependencies with uv
```

AI-assisted commits are marked by the agent's `Co-Authored-By` trailer; add nothing else to flag
them.

---

## Feature Flags

Use config toggles (`config.toml`) or feature flags to manage incomplete or experimental work on `develop` (for example, `loop_score` estimation or alternative embedding checkpoints). Merge when the code is safe; enable by default when verified by the evaluation harness.

---

## Generated Sources

Do not commit generated source files, LanceDB data directories (`data/`), waveform peak caches, or evaluation output runs (`eval/runs/`). Commit lockfiles (`uv.lock`, `package-lock.json`) for reproducibility; regenerate everything else from source.

---

## Code Review

Review diffs skeptically -- AI code looks clean but can be subtly wrong.

High-blast-radius files always get manual review:

- `.gitignore` and `.gitattributes`
- Dependency manifests and lockfiles (`pyproject.toml`, `uv.lock`, `package.json`, `package-lock.json`)
- Anything touching filesystem path resolution, subprocess execution, or network bindings
- CI/CD config
- Agent hooks and the files they run (`.github/hooks/`, `.github/skills/**/scripts/`, including
  committed binaries): an AI coding agent runs them on the user's machine automatically

---

## CI

CI is load-bearing for this strategy -- slow or weak pipelines break the entire strategy.

Before anything lands on `develop` or `main` (CI runs on pushes to both and on pull requests targeting them):

- `scripts/check.sh` passes: CI's jobs call it, so it holds the exact commands (lint, format and type
  checks for Python and Web; with `--full`, pytest and the e2e suite). Run it before handing off;
  `scripts/check.ps1` is the same for PowerShell.
- All existing `pytest` tests must pass (including window determinism, manifest diffing, and path normalization)
- The web e2e suite (Playwright against a mocked API) must pass; it encodes the [Keyboard Contract](testing/keyboard-contract.md)
- New code must be covered by tests -- AI optimizes for code that *looks* correct, not code that *is* correct
- Build must succeed
- `PICKUP.md` stays within its cap and allowed sections (`scripts/check-pickup.sh`, also run by `scripts/check.sh`)

---

## Branch Protection

Enforce the strategy at the repo level on GitHub:

- `main` only moves at a release, by fast-forward from `develop`.
- No direct push to `develop`, with two exceptions:
  - Non-functional changes (documentation, comments, formatting) that touch no runtime behavior
  - The user has explicitly authorized a direct commit to `develop` for this change
- Neither exception is a standing default -- re-evaluate every time. When in doubt, branch.
- Remote agent sessions push to a properly named branch (see [Branch Naming](#branch-naming)), not
  the auto-assigned one. Local agent sessions (on the user's machine) never push; the user pushes.
- Require CI to pass before merge

---

## Versioning

Tag releases as `vMAJOR.MINOR.PATCH` (for example `v0.2.0`).
