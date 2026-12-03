# ADR 0024: The Search Model Lives in Its Own Process, Owned by One Host

- **Status:** Accepted
- **Date:** 2026-12-03
- **Amends:** [ADR 0013](0013-cli-first-agent-interface.md) (what a server-backed command sees
  while the model loads)

## Context

The search model loaded on the first request that needed it and stayed until the process
exited. Right after start-up a text search blocked for the whole load with no sign of why, which
looked like nothing happening. Every process kept its own copy (the web server, the MCP server,
each in-process CLI call), and nothing ever gave the memory back.

Memory matters both ways. Most users want the first search to be instant and never think about
the model. Others share the machine's VRAM (or RAM, on a CPU-only machine) with other tools and
want it back when they are not searching, accepting a wait on the next search.

Freeing GPU memory inside a long-lived process is not complete: dropping the model and calling
`torch.cuda.empty_cache()` returns the weights and torch's cached blocks, but the CUDA context
the driver created for the process stays until the process exits (reports put it between about
12 MB and 700 MB, depending on GPU, driver and CUDA version).

## Decision

1. **One owner per process.** `backend/model_host.py` (`ModelHost`) holds the only reference to
   the model. Callers borrow it for one job (`with host.use() as model:`); jobs that may finish
   without embedding anything (indexing, save to library, eval) take a `host.lazy(store)` handle
   that borrows on its first embedding call. The search engine creates the host; the web server,
   the command layer and the MCP server reach it through the engine.
2. **States:** unloaded, loading, ready, unloading, failed. One load at a time; every caller that
   arrives during a load waits on that load, and if it fails they all get its error (the next
   borrow tries again). An unload only ever happens with no borrowers, so a job never loses the
   model halfway; a borrow that arrives during an unload waits for it, then loads again.
3. **The model runs in a process of its own** (`backend/model_worker.py`): a fresh
   `python -m featherfoley.model_worker` connected over an authenticated loopback
   `multiprocessing.connection`. Unloading ends that process, which returns all of its memory,
   the driver's context included. The app process never imports torch. A model process that dies
   is noticed on the next borrow and replaced.
4. **Settings live in `config.toml` only** (`[model]`), read at start: `start_warm` loads in the
   background when `serve` (or the MCP server) starts; `keep_warm_minutes` is how long the
   model stays loaded after its last borrow: -1 until the process quits, 0 unloads it as soon as
   nothing holds it, N after N idle minutes. Defaults: `start_warm = true`,
   `keep_warm_minutes = -1`. One number, not a switch plus a timeout. There is no settings UI and
   no API that changes them. A one-shot in-process CLI call ignores them.
5. **Recent text queries are cached in the host**, not in the model, so repeating one needs no
   model even after an unload.
6. **What callers see while it loads:** a request simply waits. `GET /api/model` reports the state;
   the web app asks it only while a search or similarity request is slow, and then
   shows that the model is loading. `/api/health` (local callers) carries `model_state`, and the
   CLI prints one stderr line when it sends a model command to a server whose model is not ready.
   A failed load is HTTP 503 with the reason, and `backend_unavailable` in the command layer.

## Consequences

- Each reload pays the torch import as well as the weights, so it is slower than reloading inside
  a warm process. `start_warm` and `keep_warm_minutes = -1` are for users who never want to wait.
- Every embedding request crosses a process boundary. Text queries are tiny; indexing sends
  audio windows (up to a few hundred MB for the longest files) over loopback, which is small next
  to the model's own time on them.
- The web server and a separately started MCP server still hold one model each, each under the
  same settings, until MCP routes through the running server (roadmap CLI6).
- The in-process `index` command still builds the model in the calling process (it loads it
  before dropping tables, so a bad model ID cannot destroy an index); it exits when done.

## Sources (2026-12-03)

- [torch.cuda.empty_cache](https://pytorch.org/docs/stable/generated/torch.cuda.empty_cache)
  frees the caching allocator's unused memory only.
- [PyTorch forum: nvidia-smi does not drop after empty_cache](https://discuss.pytorch.org/t/nvidia-smi-does-not-drop-after-empty-cache-although-cuda-memory-summary-says-there-is-no-current-usage/143741):
  the CUDA context's memory stays until the process exits.
