"""Déposer et retirer une version d'un contrat, pour l'agent (tickets docflow e3ea0336 et
118300dc, epic « Contrats — espace Contrats et formats GraphQL / WSDL »).

Gael, 30/11 : « ce n'est pas un retrait, c'est un déplacement » ; « les MCP restent,
juste ça bouge l'endroit où ça les stocke ». Les actions `deposit_contract` et
`remove_contract` gardent leur nom : elles écrivent désormais dans l'espace Contrats
(`contrats/<clé>/versions/`), avec le même validateur que l'écran (`contrats.format`),
au lieu du répertoire `contrats/` d'une source. Un fichier déposé ne produit rien dans
raw. L'agent ne remplace jamais une version existante : il la retire d'abord (geste
destructif, confirmé par le client), puis la redépose.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pydantic import Field

from ossie_studio.contrats.format import (
    ContractError,
    contract_dir,
    default_filename,
    deposit_version,
    read_contract,
    remove_version,
)
from ossie_studio.mcp_surface.branch import BranchArgs
from ossie_studio.mcp_surface.core import PrimitiveContext, PrimitiveError
from ossie_studio.mcp_surface.source_writes import _changed, _snapshot
from ossie_studio.mcp_surface.writes import open_for_write
from ossie_studio.spaces.workdir import WorkdirError

_CONTRACT_KEY = (
    "Key of the contract in the Contracts space (list_documents, document type 'contrat')."
)


class ContractVersionArgs(BranchArgs):
    contrat: str = Field(description=_CONTRACT_KEY)
    version: str = Field(description="Version name, e.g. 'v1' (lowercase, digits, dots, hyphens).")


class DepositContractArgs(ContractVersionArgs):
    content: str = Field(
        description=(
            "The contract file as text, in the contract's format: OpenAPI 3.x (YAML or JSON), "
            "GraphQL (SDL, or JSON introspection), WSDL 1.1 (XML), or Avro (JSON: an .avsc "
            "schema or an .avpr protocol)."
        )
    )
    filename: str = Field(
        default="",
        description=(
            "Original file name (its extension tells YAML from JSON, SDL from introspection, "
            "an Avro schema .avsc from a protocol .avpr); "
            "deduced from the content when empty."
        ),
    )


def _refusal(exc: ContractError) -> PrimitiveError:
    extra: dict[str, object] = {"detail": exc.detail} if exc.detail else {}
    return PrimitiveError(exc.code, **extra)


async def _write(
    ctx: PrimitiveContext, args: ContractVersionArgs, intent: str, fn: Any
) -> dict[str, Any]:
    bv, user = await open_for_write(ctx, args)
    before = await _snapshot(ctx, user, bv)
    results: list[Any] = []
    try:
        await bv.workdir.commit_to_branch(
            bv.space.id,
            bv.branch.git_ref,
            bv.space.repo_url,
            bv.username,
            bv.token,
            user.email,
            user.email,
            f"contrats : {intent}",
            lambda root: results.append(fn(root)),
        )
    except ContractError as exc:
        raise _refusal(exc) from None
    except WorkdirError as exc:
        raise PrimitiveError(exc.code) from None
    return {
        "view": "draft",
        "changed_paths": _changed(before, await _snapshot(ctx, user, bv)),
        **(results[-1] if results else {}),
    }


async def deposit_contract(ctx: PrimitiveContext, args: DepositContractArgs) -> dict[str, Any]:
    key, name = args.contrat.strip(), args.version.strip()

    def deposit(root: Path) -> dict[str, Any]:
        contract = read_contract(root, key)
        if contract is None:
            raise ContractError("contract_not_found", key)
        if contract.version(name) is not None:
            raise ContractError("contract_version_taken", name)
        filename = args.filename.strip() or default_filename(args.content)
        written, _replaced = deposit_version(
            root, key, name, filename, args.content.encode("utf-8")
        )
        version = written.version(name)
        file = f"{contract_dir(key)}/{version.file}" if version is not None else ""
        return {"contract": {"key": key, "version": name, "format": written.format, "file": file}}

    return await _write(ctx, args, f"dépose la version {name} du contrat {key}", deposit)


async def remove_contract(ctx: PrimitiveContext, args: ContractVersionArgs) -> dict[str, Any]:
    key, name = args.contrat.strip(), args.version.strip()

    def remove(root: Path) -> dict[str, Any]:
        remove_version(root, key, name)
        return {}

    return await _write(ctx, args, f"retire la version {name} du contrat {key}", remove)
