"""Search vocabulary shared by the engine and its front ends, kept free of heavy imports so the
CLI can parse arguments and talk to a running server without loading torch or LanceDB."""

from __future__ import annotations

from typing import Literal

# Upper bound for k everywhere (matches the HTTP API's le=500).
MAX_K = 500

SearchMode = Literal["hybrid", "audio_only", "keyword_only"]
SortMode = Literal[
    "relevance",
    "name_asc",
    "name_desc",
    "duration_asc",
    "duration_desc",
    "lufs_desc",
    "lufs_asc",
]
