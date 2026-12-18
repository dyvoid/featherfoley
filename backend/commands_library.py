"""Library hygiene commands: what in the library needs attention.

`duplicates` groups sounds that sound the same, from the stored whole-file vectors, so an agent
or a user can clean up copies and conversions. It reads only the index: no audio is decoded and
nothing changes, so remote (read-only) clients may run it.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from .commands import CommandContext, CommandError, FilterParams, command, summarize_tags

#: Two sounds are near-duplicates from this audio similarity (cosine of the whole-file vectors,
#: 1 = the same) when their lengths are within `DUPLICATE_MAX_LENGTH_DIFF_S`.
DUPLICATE_THRESHOLD = 0.97
DUPLICATE_MAX_LENGTH_DIFF_S = 0.25
#: Sounds compared against the rest at once (rows of one matrix product).
DUPLICATE_BLOCK = 1024
MAX_DUPLICATE_GROUPS = 1000


class DuplicatesParams(FilterParams):
    threshold: float = Field(
        default=DUPLICATE_THRESHOLD,
        ge=0.5,
        le=1.0,
        description="Audio similarity from which two sounds count as duplicates, 0.5 to 1 "
        f"(1: identical). Default {DUPLICATE_THRESHOLD}; lower finds more, less alike.",
    )
    max_length_diff_s: float = Field(
        default=DUPLICATE_MAX_LENGTH_DIFF_S,
        ge=0,
        le=3600,
        description="Most two duplicates may differ in length, in seconds. Default "
        f"{DUPLICATE_MAX_LENGTH_DIFF_S}; raise it to find trimmed copies.",
    )
    offset: int = Field(0, ge=0, description="Skip this many groups (paging).")
    limit: int = Field(
        50,
        ge=1,
        le=MAX_DUPLICATE_GROUPS,
        description=f"At most this many groups, 1 to {MAX_DUPLICATE_GROUPS}.",
    )


class DuplicateSound(BaseModel):
    file_id: str
    path: str
    filename: str
    duration_s: float
    format: str
    sample_rate: int
    channels: int
    size_bytes: int
    tags_summary: str = Field(description="The most descriptive embedded tags on one line.")
    similarity: float = Field(description="Audio similarity to the group's first sound.")


class DuplicateGroup(BaseModel):
    count: int
    sounds: list[DuplicateSound] = Field(
        description="Highest sample rate and largest file first: a suggestion of which to keep, "
        "not a judgement of quality."
    )


class DuplicatesResult(BaseModel):
    compared: int = Field(description="Sounds compared (the library, or what the filters keep).")
    total_groups: int = Field(description="Groups found, before paging.")
    offset: int
    count: int
    groups: list[DuplicateGroup] = Field(description="Largest groups first.")


def duplicate_groups(
    vecs: Any, durations: Any, threshold: float, max_length_diff_s: float
) -> list[list[int]]:
    """Indices of sounds that are near-duplicates, grouped (two sounds alike to a third are one
    group). Only sounds within `max_length_diff_s` of each other are compared, so the cost
    follows how many sounds share a length, not the library size squared."""
    import numpy as np

    from .embed_common import l2_normalize

    n = len(durations)
    if n < 2:
        return []
    order = np.argsort(durations, kind="stable")
    x = l2_normalize(np.asarray(vecs, dtype=np.float32)[order])
    d = np.asarray(durations, dtype=np.float64)[order]
    parent = list(range(n))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for lo in range(0, n, DUPLICATE_BLOCK):
        hi = min(n, lo + DUPLICATE_BLOCK)
        end = int(np.searchsorted(d, d[hi - 1] + max_length_diff_s, side="right"))
        sims = x[lo:hi] @ x[lo:end].T
        rows, cols = np.nonzero(sims >= threshold)
        for r, c in zip(rows.tolist(), cols.tolist(), strict=True):
            i, j = lo + r, lo + c
            if j <= i or d[j] - d[i] > max_length_diff_s:
                continue
            a, b = find(i), find(j)
            if a != b:
                parent[b] = a
    groups: dict[int, list[int]] = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(int(order[i]))
    return [g for g in groups.values() if len(g) > 1]


@command("duplicates", DuplicatesParams, DuplicatesResult, server=True)
def duplicates(ctx: CommandContext, p: DuplicatesParams) -> DuplicatesResult:
    """Find near-duplicate sounds in the library: copies, format conversions and re-exports that
    sound the same, grouped, from the stored audio vectors. Filters limit what is compared.
    Nothing is changed."""
    import numpy as np

    st = ctx.store
    ids, vecs, durations = st.file_vectors(p.to_filters())
    if ids and vecs.shape[1] == 0:
        raise CommandError("failed", "The index holds no audio vectors.")
    found = duplicate_groups(vecs, durations, p.threshold, p.max_length_diff_s)
    rows_all = st.get_files_by_ids([ids[i] for g in found for i in g])

    def keep_key(i: int) -> tuple[int, int]:
        row = rows_all.get(ids[i]) or {}
        return (-int(row.get("sample_rate") or 0), -int(row.get("size_bytes") or 0))

    ordered = [sorted(g, key=keep_key) for g in found]
    ordered.sort(key=lambda g: (-len(g), str(rows_all.get(ids[g[0]], {}).get("path", ""))))
    page = ordered[p.offset : p.offset + p.limit]
    groups: list[DuplicateGroup] = []
    for g in page:
        first = vecs[g[0]] / max(1e-12, float(np.linalg.norm(vecs[g[0]])))
        sounds: list[DuplicateSound] = []
        for i in g:
            row = rows_all.get(ids[i])
            if row is None:
                continue
            v = vecs[i] / max(1e-12, float(np.linalg.norm(vecs[i])))
            try:
                tags = json.loads(str(row.get("tags_json") or "{}"))
            except ValueError:
                tags = {}
            filename = Path(str(row["path"])).name
            sounds.append(
                DuplicateSound(
                    file_id=ids[i],
                    path=str(row["path"]),
                    filename=filename,
                    duration_s=round(float(row.get("duration_s") or 0.0), 3),
                    format=str(row.get("format") or ""),
                    sample_rate=int(row.get("sample_rate") or 0),
                    channels=int(row.get("channels") or 0),
                    size_bytes=int(row.get("size_bytes") or 0),
                    tags_summary=summarize_tags(tags if isinstance(tags, dict) else {}, filename),
                    similarity=round(float(np.dot(first, v)), 4),
                )
            )
        groups.append(DuplicateGroup(count=len(sounds), sounds=sounds))
    return DuplicatesResult(
        compared=len(ids),
        total_groups=len(ordered),
        offset=p.offset,
        count=len(groups),
        groups=groups,
    )
