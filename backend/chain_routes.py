"""HTTP routes for saved effects chains, under /api/chains (ADR 0043).

- GET  /api/chains                      the saved chains' names
- POST /api/chains/open    {name}       a saved chain, checked and in its modules' current versions
- POST /api/chains/check   {chain}      the same for a chain file the browser opened; not stored
- POST /api/chains/file    {name, chain}  that chain as a file to download; not stored
- POST /api/chains         {name, chain, replace}  save (host only)
- POST /api/chains/reveal               open the chains folder in Explorer (host only)

Reading is open to LAN clients. Everything that touches the host's disk or desktop is not (ADR
0023); a LAN client keeps its chains as files on its own machine.
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Callable
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from .chain_files import (
    EXTENSION,
    chain_text,
    clean_name,
    current_chain,
    open_chain,
    save_chain,
    saved_chains,
)
from .commands import HTTP_STATUS, CommandError
from .config import Config
from .scan import to_os_path


class NameBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(max_length=255)


class ChainBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    chain: dict[str, Any]


class NamedChainBody(ChainBody):
    name: str = Field(max_length=255)


class SaveChainBody(NamedChainBody):
    replace: bool = False


def build_chain_router(cfg: Config, require_local: Callable[[Request], None]) -> APIRouter:
    router = APIRouter(prefix="/api/chains")

    def _http(exc: CommandError) -> HTTPException:
        return HTTPException(status_code=HTTP_STATUS[exc.code], detail=exc.message)

    @router.get("")
    def chain_names() -> dict[str, Any]:
        try:
            return {"chains": list(saved_chains(cfg))}
        except CommandError as exc:
            raise _http(exc) from exc

    @router.post("/open")
    def chain_open(body: NameBody) -> dict[str, Any]:
        try:
            return open_chain(cfg, body.name)
        except CommandError as exc:
            raise _http(exc) from exc

    @router.post("/check")
    def chain_check(body: ChainBody) -> dict[str, Any]:
        try:
            return current_chain(body.chain)
        except CommandError as exc:
            raise _http(exc) from exc

    @router.post("/file")
    def chain_file(body: NamedChainBody) -> Response:
        try:
            name = clean_name(body.name) + EXTENSION
            text = chain_text(current_chain(body.chain))
        except CommandError as exc:
            raise _http(exc) from exc
        return Response(
            content=text.encode("utf-8"),
            media_type="application/json",
            headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name, safe='')}"},
        )

    @router.post("")
    def chain_save(body: SaveChainBody, request: Request) -> dict[str, Any]:
        require_local(request)
        try:
            path, replaced = save_chain(cfg, body.name, body.chain, replace=body.replace)
        except CommandError as exc:
            raise _http(exc) from exc
        return {"name": path.stem, "replaced": replaced}

    @router.post("/reveal")
    def chain_reveal(request: Request) -> dict[str, Any]:
        require_local(request)
        if sys.platform != "win32":
            raise HTTPException(
                status_code=501, detail="Opening the folder is only supported on Windows"
            )
        folder = cfg.chains_dir
        try:
            os.makedirs(to_os_path(folder), exist_ok=True)
            subprocess.Popen(["explorer.exe", str(folder)])
        except OSError as exc:
            raise HTTPException(status_code=500, detail=f"Could not open {folder}: {exc}") from exc
        return {"revealed": True}

    return router
