"""Commands for saved effects chains (ADR 0043): list them, and save one under a name. Every
command with a `chain` parameter takes a saved chain's name too (`commands_fx.load_chain`).

They run in the calling process: the chains folder belongs to the config, not to the index, so no
server needs to answer for it.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from .commands import CommandContext, NonBlank, command
from .commands_fx import CHAIN_REF, chain_data


class ChainsParams(BaseModel):
    pass


class ChainsResult(BaseModel):
    folder: str = Field(description="Where the chain files are, one JSON file each.")
    chains: list[str] = Field(description="Names: give one as `chain` to any command taking one.")


@command("chains", ChainsParams, ChainsResult)
def chains(ctx: CommandContext, p: ChainsParams) -> ChainsResult:
    """The saved effects chains, by name: the ones the Studio's Load chain lists."""
    from .chain_files import saved_chains

    return ChainsResult(
        folder=str(Path(ctx.config.chains_dir)), chains=list(saved_chains(ctx.config))
    )


class ChainSaveParams(BaseModel):
    name: NonBlank = Field(description="The chain's name, also its file name.")
    chain: str | dict[str, Any] = Field(description=CHAIN_REF)
    replace: bool = Field(
        default=False, description="Replace the saved chain of this name; refused otherwise."
    )


class ChainSaveResult(BaseModel):
    name: str
    path: str = Field(description="The chain file written.")
    replaced: bool = Field(description="A saved chain of this name was there and is replaced.")


@command("chain_save", ChainSaveParams, ChainSaveResult)
def chain_save(ctx: CommandContext, p: ChainSaveParams) -> ChainSaveResult:
    """Save an effects chain under a name, to load in the Studio or use by that name."""
    # Imported here: chain_files imports commands, which imports this module.
    from .chain_files import save_chain

    data = chain_data(ctx, p.chain)
    path, replaced = save_chain(ctx.config, p.name, data, replace=p.replace)
    return ChainSaveResult(name=path.stem, path=str(path), replaced=replaced)
