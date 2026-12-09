"""Écrire un contrat de fichiers, pour l'agent (ticket docflow 5a6c232e, epic « Contrats de
fichiers — spécifications d'échange de fichiers écrites dans Ossie »).

Gael a choisi que **le compagnon recopie dans Ossie** une spécification d'échange existante
(présentation, tableur, PDF, texte), plutôt qu'une ressaisie ou un écran d'import ; les mêmes
outils tiennent ensuite le contrat à jour. La demande est générique : rien ici ne connaît
une spécification particulière.

- Créer le contrat : `write_documents`, type `contrat`, `format: fichiers` (existant).
- Lire : `read_document`, type `contrat` (versions, note, date de mise à jour) et type
  `contrat_version` (le contenu d'une version, structuré, sous la forme écrite ici).
- Écrire : les actions de ce module, toujours dans le brouillon de la personne, par les
  écritures et les contrôles de l'écran (`contrats/files.py`), mêmes codes de refus.

Granularité (critère « sans des centaines d'appels ») : `write_files_contract` ajoute ou
remplace, en un appel, des parties, des listes et des **fichiers entiers** (forme,
colonnes, colonne qui commande, règles par valeur). Il ne retire jamais ce qu'il ne cite
pas : remplacer tout un contrat d'un coup écraserait un travail en cours (point réservé à
Gael par le ticket) ; un retrait passe par `remove_files_contract_items`.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from ossie_studio.contrats.files import (
    create_files_version,
    drop_file,
    drop_list,
    drop_party,
    put_file,
    put_list,
    put_party,
    set_version_note,
    update_spec,
)
from ossie_studio.contrats.files_model import FilesSpec, spec_from_mapping, spec_problems
from ossie_studio.contrats.format import (
    MANIFEST_NAME,
    ContractError,
    contract_path,
    read_contract,
)
from ossie_studio.mcp_surface.contrat_documents import contract_message
from ossie_studio.mcp_surface.contrat_writes import ContractVersionArgs, _write
from ossie_studio.mcp_surface.core import PrimitiveContext

# --- Le contenu, sous la forme YAML d'une version (`contrats/files_model.py`) ---------------


class _Item(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PartyItem(_Item):
    cle: str = Field(description="Key of the party: lowercase, digits, hyphens. Frozen.")
    nom: str = Field(default="", description="Name of the party, e.g. 'Partie A'.")


class ListValueItem(_Item):
    valeur: str = Field(description="The value, as it appears in the file.")
    description: str = Field(default="", description="What the value means.")


class ValueListItem(_Item):
    cle: str = Field(description="Key of the list: lowercase, digits, hyphens. Frozen.")
    nom: str = Field(default="", description="Name of the list.")
    description: str = ""
    valeurs: list[ListValueItem] = Field(default_factory=list)


class CatalogKeyItem(_Item):
    cle: str = Field(description="A key of a key-value column, e.g. 'CLE_A' (no space).")
    type: str = Field(default="texte", description="Type of its value (same as a column).")
    format: str = Field(default="", description="Format or pattern of its value.")
    liste: str = Field(default="", description="Key of the value list of its value.")
    description: str = ""


class MultipleItem(_Item):
    separateur: str = Field(description="Separator between the items, e.g. '|'.")
    paire: str = Field(
        default="",
        description="Separator between key and value, e.g. '='; empty: plain values.",
    )
    cles: list[CatalogKeyItem] = Field(
        default_factory=list, description="Catalog of the keys (key-value pairs only)."
    )


class ColumnItem(_Item):
    nom: str = Field(description="Name of the column, unique in the file.")
    type: str = Field(
        default="texte", description="texte | entier | decimal | date | date-heure | booleen."
    )
    longueur: int | None = Field(default=None, description="Maximum length (positive).")
    format: str = Field(default="", description="Format or pattern, e.g. 'AAAA-MM-JJ'.")
    exemple: str = ""
    description: str = ""
    obligation: str = Field(
        default="facultative",
        description="Default obligation: obligatoire | facultative | vide.",
    )
    liste: str = Field(default="", description="Key of the value list of the column.")
    plusieurs: MultipleItem | None = Field(
        default=None, description="The column holds a list (plain values or key-value pairs)."
    )


class ShapeItem(_Item):
    type: str = Field(default="separateur", description="Only 'separateur' exists.")
    separateur: str = Field(default=";", description="Field separator, e.g. ';' or '\\t'.")
    encodage: str = Field(default="utf-8", description="Encoding, e.g. 'utf-8' or 'latin-1'.")
    bom: bool = False
    entete: bool = Field(default=False, description="The first line holds the column names.")
    guillemet: str = Field(default="", description="Quote character, e.g. '\"'.")
    echappement: str = Field(default="", description="Escape character, e.g. '\"'.")


class CellItem(_Item):
    colonne: str = Field(description="Name of a column of the file.")
    obligation: str = Field(
        default="", description="Obligation for this value; empty: the column's default."
    )
    valeurs: list[str] = Field(
        default_factory=list,
        description="Allowed values, from the column's list; empty: all of them.",
    )
    cles: list[str] = Field(
        default_factory=list,
        description="Allowed keys, from the column's catalog; empty: all of them.",
    )
    note: str = ""


class RuleItem(_Item):
    valeur: str = Field(description="A value of the controlling column's list.")
    emetteur: str = Field(default="", description="Key of the party that emits these lines.")
    description: str = ""
    colonnes: list[CellItem] = Field(
        default_factory=list,
        description="Per column, what changes for this value; a column not given keeps "
        "its default.",
    )


class FileItem(_Item):
    cle: str = Field(
        description="Key of the file: lowercase, digits, hyphens. Frozen: Flows of the map "
        "point to it."
    )
    nom: str = Field(default="", description="Name of the file, e.g. 'FICHIER_B'.")
    description: str = ""
    emetteurs: list[str] = Field(default_factory=list, description="Keys of emitting parties.")
    modele_nom: str = Field(default="", description="File name pattern.")
    forme: ShapeItem = Field(default_factory=ShapeItem)
    colonnes: list[ColumnItem] = Field(
        default_factory=list, description="Columns, in order (the number follows the order)."
    )
    commande: str = Field(
        default="",
        description="Name of the controlling column (it needs a value list); empty: none.",
    )
    regles: list[RuleItem] = Field(
        default_factory=list, description="Rules per value of the controlling column."
    )


# --- Arguments ----------------------------------------------------------------------------


class CreateFilesVersionArgs(ContractVersionArgs):
    pass


class FilesVersionNoteArgs(ContractVersionArgs):
    note: str = Field(max_length=5000, description="The version note (free text).")


class WriteFilesContractArgs(ContractVersionArgs):
    parties: list[PartyItem] = Field(default_factory=list, max_length=200)
    listes: list[ValueListItem] = Field(default_factory=list, max_length=200)
    fichiers: list[FileItem] = Field(default_factory=list, max_length=50)


class RemoveFilesItemsArgs(ContractVersionArgs):
    parties: list[str] = Field(default_factory=list, description="Keys of parties to remove.")
    listes: list[str] = Field(default_factory=list, description="Keys of lists to remove.")
    fichiers: list[str] = Field(default_factory=list, description="Keys of files to remove.")


# --- Actions ------------------------------------------------------------------------------


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _names(args: ContractVersionArgs) -> tuple[str, str]:
    return args.contrat.strip(), args.version.strip()


def _signaled(root: Path, key: str, name: str, spec: FilesSpec) -> list[dict[str, str]]:
    """Ce qui reste signalé dans la version écrite (jamais bloquant : un fichier encore sans
    colonne), avec le message qui dit quoi faire."""
    contract = read_contract(root, key)
    if contract is None or contract.version(name) is None:
        return []
    rank = [v.name for v in contract.versions].index(name)
    path = contract_path(contract, MANIFEST_NAME)
    return [
        {"code": p.code, "detail": p.detail, "message": contract_message(p.code, p.detail)}
        for p in spec_problems(spec, path, rank, name)
    ]


def _refuse_twice(label: str, keys: Sequence[str]) -> None:
    """Une même clé deux fois dans un appel : refusée, plutôt que la dernière gagne."""
    twice = sorted(k for k, n in Counter(keys).items() if n > 1)
    if twice:
        raise ContractError("contract_files_duplicate", f"{label} · {twice[0]}")


async def create_files_contract_version(
    ctx: PrimitiveContext, args: CreateFilesVersionArgs
) -> dict[str, Any]:
    key, name = _names(args)

    def create(root: Path) -> dict[str, Any]:
        contract = create_files_version(root, key, name, now=_now())
        return {"contract": key, "version": name, "versions": [v.name for v in contract.versions]}

    return await _write(ctx, args, f"crée la version {name} du contrat {key}", create)


async def set_files_contract_version_note(
    ctx: PrimitiveContext, args: FilesVersionNoteArgs
) -> dict[str, Any]:
    key, name = _names(args)

    def note(root: Path) -> dict[str, Any]:
        set_version_note(root, key, name, args.note, now=_now())
        return {"contract": key, "version": name}

    return await _write(ctx, args, f"note de la version {name} du contrat {key}", note)


async def write_files_contract(
    ctx: PrimitiveContext, args: WriteFilesContractArgs
) -> dict[str, Any]:
    """Ajoute ou remplace des parties, des listes et des fichiers entiers de la dernière
    version, dans cet ordre (un fichier peut citer une liste ou une partie du même appel) ;
    ce qui n'est pas cité est gardé. Contrôles de l'écran sur la version obtenue : le premier
    problème bloquant refuse tout l'appel, rien n'est écrit. Le même appel rejoué ne change
    rien."""
    key, name = _names(args)
    given = spec_from_mapping(
        {
            "parties": [p.model_dump() for p in args.parties],
            "listes": [v.model_dump() for v in args.listes],
            "fichiers": [f.model_dump() for f in args.fichiers],
        }
    )

    def change(spec: FilesSpec) -> FilesSpec:
        for party in given.parties:
            spec = put_party(spec, party)
        for value_list in given.lists:
            spec = put_list(spec, value_list)
        for data_file in given.files:
            spec = put_file(spec, data_file)
        return spec

    def write(root: Path) -> dict[str, Any]:
        _refuse_twice("parties", [p.key for p in given.parties])
        _refuse_twice("listes", [v.key for v in given.lists])
        _refuse_twice("fichiers", [f.key for f in given.files])
        _contract, spec = update_spec(root, key, name, change, now=_now())
        return {
            "contract": key,
            "version": name,
            "written": {
                "parties": [p.key for p in given.parties],
                "listes": [v.key for v in given.lists],
                "fichiers": [f.key for f in given.files],
            },
            "problems": _signaled(root, key, name, spec),
        }

    return await _write(ctx, args, f"écrit le contrat de fichiers {key} ({name})", write)


async def remove_files_contract_items(
    ctx: PrimitiveContext, args: RemoveFilesItemsArgs
) -> dict[str, Any]:
    """Retire des fichiers, puis des listes, puis des parties de la dernière version (un
    fichier retiré libère les listes et les parties qu'il citait, dans le même appel). Une
    liste ou une partie encore citée est refusée ; rien n'est écrit."""
    key, name = _names(args)

    def change(spec: FilesSpec) -> FilesSpec:
        for file_key in args.fichiers:
            spec = drop_file(spec, file_key.strip())
        for list_key in args.listes:
            spec = drop_list(spec, list_key.strip())
        for party_key in args.parties:
            spec = drop_party(spec, party_key.strip())
        return spec

    def remove(root: Path) -> dict[str, Any]:
        _contract, spec = update_spec(root, key, name, change, now=_now())
        return {"contract": key, "version": name, "problems": _signaled(root, key, name, spec)}

    return await _write(ctx, args, f"retire des éléments du contrat {key} ({name})", remove)
