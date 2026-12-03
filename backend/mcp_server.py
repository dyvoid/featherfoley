"""MCP server exposing FeatherFoley tools over stdio and local HTTP transports."""

from __future__ import annotations

import json
from typing import Any, Literal

from mcp.server.mcpserver import MCPServer

from .commands import CommandContext, CommandError, compact_hit, run_command
from .config import Config, load_config
from .embed_common import EmbedderProtocol
from .search import SearchEngine, SearchHit, SearchMode
from .store import SearchFilters, SfxStore

MAX_BATCH_QUERIES = 20


def _compact_hit(hit: SearchHit) -> dict[str, Any]:
    return compact_hit(hit).model_dump(mode="json")


def create_mcp_server(
    config: Config | None = None,
    store: SfxStore | None = None,
    embedder: EmbedderProtocol | None = None,
    start_warm: bool = False,
) -> MCPServer:
    cfg = config or load_config()
    st = store or SfxStore(cfg.db_dir)
    # Its own model owner, under the same [model] settings as the web server
    # (ADR 0024); routing MCP through a running server instead is CLI6.
    engine = SearchEngine(config=cfg, store=st, embedder=embedder)
    if start_warm:
        engine.model.start_warm()

    mcp = MCPServer(
        name="FeatherFoley",
        title="FeatherFoley MCP Server",
        description="Semantic and hybrid keyword search over a local sound-effects library.",
        version="0.2.0",
    )

    @mcp.tool()
    def search_sounds(
        query: str,
        k: int = 20,
        mode: SearchMode = "hybrid",
        min_duration: float | None = None,
        max_duration: float | None = None,
        min_lufs: float | None = None,
        max_lufs: float | None = None,
        sample_rate: int | None = None,
        channels: int | None = None,
        format: str | None = None,
        root: str | None = None,
        favorites_only: bool = False,
        user_tag: str | None = None,
        min_loop_score: float | None = None,
    ) -> str:
        """Search sound effects by natural-language description and/or metadata keywords."""
        filters = SearchFilters(
            min_duration=min_duration,
            max_duration=max_duration,
            min_lufs=min_lufs,
            max_lufs=max_lufs,
            sample_rates=[sample_rate] if sample_rate is not None else None,
            channels=[channels] if channels is not None else None,
            formats=[format] if format else None,
            roots=[root] if root else None,
            favorites_only=favorites_only,
            user_tag=user_tag,
            min_loop_score=min_loop_score,
        )
        hits = engine.search(query=query, k=k, mode=mode, filters=filters)
        payload = {
            "query": query,
            "mode": mode,
            "count": len(hits),
            "results": [_compact_hit(h) for h in hits],
        }
        return json.dumps(payload, ensure_ascii=False)

    @mcp.tool()
    def batch_search(
        queries: list[str],
        k: int = 10,
        mode: SearchMode = "hybrid",
        min_duration: float | None = None,
        max_duration: float | None = None,
        min_lufs: float | None = None,
        max_lufs: float | None = None,
        format: str | None = None,
        root: str | None = None,
        favorites_only: bool = False,
        min_loop_score: float | None = None,
    ) -> str:
        """Run multiple sound-effect search queries at once with shared filters."""
        filters = SearchFilters(
            min_duration=min_duration,
            max_duration=max_duration,
            min_lufs=min_lufs,
            max_lufs=max_lufs,
            formats=[format] if format else None,
            roots=[root] if root else None,
            favorites_only=favorites_only,
            min_loop_score=min_loop_score,
        )
        if len(queries) > MAX_BATCH_QUERIES:
            raise ValueError(f"batch_search accepts at most {MAX_BATCH_QUERIES} queries per batch")
        batch_out: list[dict[str, Any]] = []
        for q in queries:
            hits = engine.search(query=q, k=k, mode=mode, filters=filters)
            batch_out.append(
                {
                    "query": q,
                    "count": len(hits),
                    "results": [_compact_hit(h) for h in hits],
                }
            )
        return json.dumps({"batches": batch_out}, ensure_ascii=False)

    @mcp.tool()
    def find_similar(
        file_id_or_path: str,
        k: int = 20,
    ) -> str:
        """Find sounds acoustically similar to a reference file_id or file path."""
        hits = engine.find_similar(
            file_id_or_path=file_id_or_path,
            k=k,
        )
        payload = {
            "reference": file_id_or_path,
            "count": len(hits),
            "results": [_compact_hit(h) for h in hits],
        }
        return json.dumps(payload, ensure_ascii=False)

    @mcp.tool()
    def get_sound(file_id: str) -> str:
        """Return full metadata, acoustic features, chunks, and user annotations for one sound."""
        try:
            result = run_command("detail", CommandContext(config=cfg, store=st), {"sound": file_id})
        except CommandError as exc:
            return json.dumps({"error": exc.message}, ensure_ascii=False)
        return result.model_dump_json()

    @mcp.tool()
    def library_stats() -> str:
        """Return library counts, total duration, embedding model info, and available filters."""
        stats = st.get_library_stats()
        filters = st.get_available_filters()
        return json.dumps({"stats": stats, "available_filters": filters}, ensure_ascii=False)

    return mcp


def run_mcp_server(
    transport: Literal["stdio", "sse", "streamable-http"] = "stdio",
    host: str = "127.0.0.1",
    port: int = 8766,
    config: Config | None = None,
) -> None:
    cfg = config or load_config()
    mcp = create_mcp_server(config=cfg, start_warm=cfg.model.start_warm)
    if transport == "stdio":
        mcp.run(transport="stdio")
    else:
        mcp.run(transport=transport, host=host, port=port)


if __name__ == "__main__":
    run_mcp_server()
