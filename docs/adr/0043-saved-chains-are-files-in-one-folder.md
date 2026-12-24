# ADR 0043: Saved Chains Are Files in One Folder on the Host

- **Status:** Accepted
- **Date:** 2026-12-24
- **Extends:** [ADR 0013](0013-cli-first-agent-interface.md) item 7 (chains are JSON files) and
  [ADR 0023](0023-lan-clients-are-read-only.md) (LAN clients are read-only)

## Context

ADR 0013 settled the format: the Studio saves the chain file the CLI already runs. Open were where
the files live, how the Studio offers import, export, rename and delete without a screen for them,
what another machine on the LAN can do, and how the CLI and MCP name a saved chain.

A browser cannot keep a real folder on the machine it runs on: its storage goes with the site data,
the CLI and MCP cannot see it, and a page served over plain HTTP gets no access to local folders.

## Decision

1. **One folder, one file per chain.** `chains` in the data folder (`Config.chains_dir`). The file
   name is the chain's name, and there is no index beside it: every list reads the folder. The
   Studio opens that folder in Explorer, which covers import, export, rename and delete.
2. **One implementation.** `backend/chain_files.py` reads, checks, migrates and writes chain files
   for the Studio (`backend/chain_routes.py`), the CLI and MCP. A chain that is saved or opened in
   the Studio has every module checked and brought to its current version, also one that is off;
   a render still checks only the modules that run.
3. **A chain keeps the Output fader and channel switch, not the trim.** The trim belongs to the
   sound. Bypassing the whole chain ([ADR 0021](0021-chain-bypass.md)) is not kept either: the
   modules' own switches are.
4. **A LAN client keeps its chains on its own machine, as files.** It lists and loads the host's
   chains, saves by download, and opens a chain file from its own disk; the backend checks that
   file without storing it. Saving on the host and opening the folder are host-only.
5. **A name or a path, told apart by form.** Wherever a command takes a chain, text that ends in
   `.json` or has a folder separator is a file's path and anything else a saved chain's name; a
   name can hold neither. In the CLI, a file in the current folder wins over a saved chain of that
   name. A read-only MCP client may use saved chains, but still no other file.

## Consequences

- A name is refused, not altered, when it cannot be a Windows file name, and names that differ only
  in case are one chain. A lookup compares names with the folder's entries and never builds a path
  from one, so it cannot leave the folder.
- A broken file stays in the list and fails only when it is loaded.
- A module's version bump needs its migration (ADR 0011): saved chains outlive the version that
  wrote them.
- The `chains` folder is user data in a folder otherwise made of rebuildable caches and the index:
  a cleanup of the data folder must leave it alone.
