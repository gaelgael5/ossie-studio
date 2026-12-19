"""Fiche d'un contrat de fichiers (ticket docflow c568a195, epic « Contrats de fichiers ») :
lire le contenu d'une version et l'écrire avec des écrans — personne n'écrit de YAML.

Le format, ses contrôles et ses écritures sont dans `contrats/files_model.py` et
`contrats/files.py` (ticket dd1813f8) : ici, seulement la traduction HTTP. Les écritures
vont dans le brouillon de la personne, comme le reste de l'espace Contrats (même droit
`contrats:write`), et visent une version nommée : seule la dernière s'écrit, une ancienne
est refusée (« contract_version_frozen »). Chacune rend la fiche relue et le contenu écrit
(`specification`), pour que l'écran n'ait rien à relire.

Les éléments sont désignés par leur clé dans le chemin (parties, fichiers, listes : des
clés en minuscules, chiffres et tirets) ; une colonne l'est dans le corps ou en paramètre,
son nom pouvant contenir n'importe quel caractère. Ajouter (`create`) refuse une clé déjà
prise au lieu de remplacer ce qui existe.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field

from ossie_studio.api.common import ContratsRead, ContratsWrite
from ossie_studio.api.contrats import _error, _read, _require, _write, now_utc
from ossie_studio.api.contrats import router as contrats_router
from ossie_studio.api.governance_common import CryptoDep, DraftWorkdirDep
from ossie_studio.contrats.column_metadata import (
    TARGET_DATASET,
    TARGET_KINDS,
    ColumnMetadata,
    Metadata,
    checked_items,
    file_read_metadata,
)
from ossie_studio.contrats.files import (
    copy_rule,
    create_files_version,
    drop_column,
    drop_file,
    drop_list,
    drop_party,
    drop_rule,
    move_column,
    put_column,
    put_file_header,
    put_list,
    put_party,
    put_rule,
    read_version_spec,
    set_control,
    set_version_note,
    update_spec,
)
from ossie_studio.contrats.files_model import (
    COLUMN_TYPES,
    OBLIGATIONS,
    SHAPES,
    CatalogKey,
    Cell,
    Column,
    DataFile,
    FilesSpec,
    ListValue,
    Multiple,
    Party,
    Rule,
    Shape,
    ValueList,
    spec_problems,
)
from ossie_studio.contrats.format import (
    FORMAT_FILES,
    Contract,
    ContractError,
    is_frozen,
    manifest_path,
)
from ossie_studio.contrats.metadata_targets import reference_choices
from ossie_studio.contrats.metadata_usages import referencing_columns
from ossie_studio.contrats.raw import RawContracts
from ossie_studio.deps import ConnDep
from ossie_studio.models import User
from ossie_studio.profiles.service import load_capabilities

router = APIRouter(prefix=contrats_router.prefix)

# Bornes des corps : une spécification réelle tient en quelques dizaines de colonnes et de
# valeurs par liste ; au-delà, c'est une erreur.
_TEXT = 200
_LONG_TEXT = 5000
_ITEMS = 1000


# --- Corps ------------------------------------------------------------------------------------


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class VersionBody(_Body):
    name: str = Field(max_length=_TEXT)


class NoteBody(_Body):
    note: str = Field(default="", max_length=_LONG_TEXT)


class PartyBody(_Body):
    name: str = Field(default="", max_length=_TEXT)
    create: bool = False


class ShapeBody(_Body):
    kind: str = Field(default="separateur", max_length=_TEXT)
    separator: str = Field(default=";", max_length=10)
    encoding: str = Field(default="utf-8", max_length=_TEXT)
    bom: bool = False
    header: bool = False
    quote: str = Field(default="", max_length=10)
    escape: str = Field(default="", max_length=10)


class FileBody(_Body):
    name: str = Field(default="", max_length=_TEXT)
    description: str = Field(default="", max_length=_LONG_TEXT)
    emitters: list[str] = Field(default_factory=list, max_length=100)
    name_pattern: str = Field(default="", max_length=_TEXT)
    shape: ShapeBody = Field(default_factory=ShapeBody)
    create: bool = False


class CatalogKeyBody(_Body):
    key: str = Field(max_length=_TEXT)
    type: str = Field(default="texte", max_length=_TEXT)
    format: str = Field(default="", max_length=_TEXT)
    list_key: str = Field(default="", max_length=_TEXT)
    description: str = Field(default="", max_length=_LONG_TEXT)


class MultipleBody(_Body):
    separator: str = Field(max_length=10)
    pair: str = Field(default="", max_length=10)
    keys: list[CatalogKeyBody] = Field(default_factory=list, max_length=_ITEMS)


class ColumnBody(_Body):
    name: str = Field(max_length=_TEXT)
    type: str = Field(default="texte", max_length=_TEXT)
    length: int | None = None
    format: str = Field(default="", max_length=_TEXT)
    example: str = Field(default="", max_length=_TEXT)
    description: str = Field(default="", max_length=_LONG_TEXT)
    obligation: str = Field(default="facultative", max_length=_TEXT)
    list_key: str = Field(default="", max_length=_TEXT)
    multiple: MultipleBody | None = None


class MetadataBody(_Body):
    type: str = Field(max_length=_TEXT)
    # Une référence : le genre de la cible et sa désignation (`column_metadata`).
    target: str = Field(default="", max_length=_TEXT)
    ref: str = Field(default="", max_length=_TEXT)


class PutColumnBody(_Body):
    column: ColumnBody
    # Les métadonnées de la colonne (ticket f48544d8), toutes, rangées dans leur fichier
    # dédié ; absentes : celles en place sont gardées (et suivent un renommage).
    metadata: list[MetadataBody] | None = Field(default=None, max_length=_ITEMS)
    # Le nom actuel de la colonne modifiée (renommage compris) ; vide : une colonne ajoutée.
    previous: str = Field(default="", max_length=_TEXT)
    # Rang d'une colonne ajoutée (0 : en premier) ; absent : à la fin.
    position: int | None = Field(default=None, ge=0)


class NewListBody(_Body):
    key: str = Field(max_length=_TEXT)
    name: str = Field(default="", max_length=_TEXT)
    description: str = Field(default="", max_length=_LONG_TEXT)
    values: list[ListValueBody] = Field(default_factory=list, max_length=_ITEMS)


class AddColumnsBody(_Body):
    # Coller depuis un tableur, importer depuis un schéma : les colonnes à ajouter, dans
    # l'ordre, à la fin du fichier.
    columns: list[ColumnBody] = Field(min_length=1, max_length=_ITEMS)
    # Importer depuis un schéma (Gael, 14/12/2026) : les listes de valeurs nouvelles que ces
    # colonnes citent (une par `enum` du schéma), créées dans la même écriture.
    lists: list[NewListBody] = Field(default_factory=list, max_length=_ITEMS)


class MoveColumnBody(_Body):
    column: str = Field(max_length=_TEXT)
    position: int = Field(ge=0)


class ListValueBody(_Body):
    value: str = Field(max_length=_TEXT)
    description: str = Field(default="", max_length=_LONG_TEXT)


class RenameBody(_Body):
    old: str = Field(max_length=_TEXT)
    new: str = Field(max_length=_TEXT)


class ListBody(_Body):
    name: str = Field(default="", max_length=_TEXT)
    description: str = Field(default="", max_length=_LONG_TEXT)
    values: list[ListValueBody] = Field(default_factory=list, max_length=_ITEMS)
    # Les valeurs renommées (ticket a7bf1580) : leurs règles suivent le nouveau nom. Sans
    # elles, une valeur qui n'est plus dans la liste est retirée, règles comprises.
    renames: list[RenameBody] = Field(default_factory=list, max_length=_ITEMS)
    create: bool = False


class ControlBody(_Body):
    # Le nom de la colonne qui commande ; vide : aucune (elle est facultative).
    column: str = Field(default="", max_length=_TEXT)


class CellBody(_Body):
    column: str = Field(max_length=_TEXT)
    # Vide : l'obligation par défaut de la colonne.
    obligation: str = Field(default="", max_length=_TEXT)
    values: list[str] = Field(default_factory=list, max_length=_ITEMS)
    keys: list[str] = Field(default_factory=list, max_length=_ITEMS)
    note: str = Field(default="", max_length=_LONG_TEXT)


class RuleBody(_Body):
    # Une valeur de la liste de la colonne qui commande (dans le corps : une valeur peut
    # contenir n'importe quel caractère).
    value: str = Field(max_length=_TEXT)
    emitter: str = Field(default="", max_length=_TEXT)
    description: str = Field(default="", max_length=_LONG_TEXT)
    cells: list[CellBody] = Field(default_factory=list, max_length=_ITEMS)


class CopyRuleBody(_Body):
    source: str = Field(max_length=_TEXT)
    targets: list[str] = Field(min_length=1, max_length=_ITEMS)


# Les textes saisis perdent leurs blancs de début et de fin ; les séparateurs, guillemets et
# caractères d'échappement sont gardés tels quels (une espace ou une tabulation en est un).


def _shape(body: ShapeBody) -> Shape:
    return Shape(
        kind=body.kind.strip(),
        separator=body.separator,
        encoding=body.encoding.strip(),
        bom=body.bom,
        header=body.header,
        quote=body.quote,
        escape=body.escape,
    )


def _data_file(key: str, body: FileBody) -> DataFile:
    return DataFile(
        key=key,
        name=body.name.strip(),
        description=body.description.strip(),
        emitters=tuple(e.strip() for e in body.emitters),
        name_pattern=body.name_pattern.strip(),
        shape=_shape(body.shape),
    )


def _multiple(body: MultipleBody | None) -> Multiple | None:
    if body is None:
        return None
    return Multiple(
        separator=body.separator,
        pair=body.pair,
        keys=tuple(
            CatalogKey(
                key=k.key.strip(),
                type=k.type.strip(),
                format=k.format.strip(),
                list_key=k.list_key.strip(),
                description=k.description.strip(),
            )
            for k in body.keys
        ),
    )


def _column(body: ColumnBody) -> Column:
    return Column(
        name=body.name.strip(),
        type=body.type.strip(),
        length=body.length,
        format=body.format.strip(),
        example=body.example.strip(),
        description=body.description.strip(),
        obligation=body.obligation.strip(),
        list_key=body.list_key.strip(),
        multiple=_multiple(body.multiple),
    )


def _rule(body: RuleBody) -> Rule:
    """Une case sans rien de réglé (ni obligation, ni valeurs, ni clés, ni note) n'est pas
    gardée : la colonne garde son défaut."""
    cells = (
        Cell(
            column=c.column.strip(),
            obligation=c.obligation.strip(),
            # Une valeur ou une clé ne se choisit qu'une fois.
            values=tuple(dict.fromkeys(v.strip() for v in c.values)),
            keys=tuple(dict.fromkeys(k.strip() for k in c.keys)),
            note=c.note.strip(),
        )
        for c in body.cells
    )
    return Rule(
        value=body.value.strip(),
        emitter=body.emitter.strip(),
        description=body.description.strip(),
        cells=tuple(c for c in cells if c.obligation or c.values or c.keys or c.note),
    )


def _value_list(key: str, body: ListBody | NewListBody) -> ValueList:
    return ValueList(
        key=key,
        name=body.name.strip(),
        description=body.description.strip(),
        values=tuple(
            ListValue(value=v.value.strip(), description=v.description.strip()) for v in body.values
        ),
    )


# --- Ce que l'écran reçoit --------------------------------------------------------------------


def _version_metadata(
    root: Path, contract: Contract, name: str
) -> tuple[list[dict[str, Any]], dict[str, str] | None]:
    """Les métadonnées des colonnes de la version, et le problème qui empêche de les lire.
    Un fichier retouché à la main et illisible n'empêche pas d'ouvrir le contrat (critère du
    ticket f48544d8) : la fiche montre le reste, et le dit."""
    try:
        metadata = file_read_metadata(root, contract)
    except ContractError as exc:
        return [], {"code": exc.code, "detail": exc.detail}
    entries = [
        {
            "file": e.file,
            "column": e.column,
            "items": [{"type": m.type, "target": m.target, "ref": m.ref} for m in e.items],
        }
        for e in metadata.of_version(name)
    ]
    return entries, None


def _specification(root: Path, key: str, name: str) -> dict[str, Any]:
    """Le contenu d'une version, ses problèmes (chacun avec l'élément en cause : `where`,
    par exemple « fichiers[1].colonnes[2] ») et ce que l'écran propose dans ses listes."""
    contract = _require(root, key)
    if contract.format != FORMAT_FILES:
        raise _error(ContractError("contract_files_format_required", key))
    try:
        spec = read_version_spec(root, contract, name)
    except ContractError as exc:
        raise _error(exc) from None
    version = contract.version(name)
    if version is None:  # read_version_spec l'a déjà refusée
        raise _error(ContractError("contract_version_not_found", name))
    rank = contract.versions.index(version)
    prefix = f"versions[{rank}]"
    problems = spec_problems(spec, manifest_path(contract.domain, contract.key), rank, name)
    metadata, metadata_problem = _version_metadata(root, contract, name)
    return {
        "version": name,
        # Seule la dernière version s'écrit (Gael : « on ne fige que les anciennes versions »).
        "frozen": is_frozen(contract, name),
        "note": version.note,
        "updated_at": version.updated_at,
        "spec": asdict(spec),
        "problems": [
            {"code": p.code, "detail": p.detail, "where": p.field.removeprefix(prefix).lstrip(".")}
            for p in problems
        ],
        "metadata": metadata,
        "metadata_problem": metadata_problem,
        "column_types": list(COLUMN_TYPES),
        "obligations": list(OBLIGATIONS),
        "shapes": list(SHAPES),
    }


async def _write_spec(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    user: User,
    intent: str,
    key: str,
    name: str,
    change: Callable[[FilesSpec], FilesSpec],
    metadata: Callable[[ColumnMetadata], ColumnMetadata] | None = None,
) -> dict[str, object]:
    """Applique `change` au contenu de la version `name` dans le brouillon (et `metadata` aux
    métadonnées des colonnes) ; rend la fiche relue et le contenu écrit."""
    written: dict[str, Any] = {}

    def write(root: Path, _raw: RawContracts) -> None:
        update_spec(root, key, name, change, now=now_utc(), metadata=metadata)
        written.update(_specification(root, key, name))

    detail = await _write(conn, crypto, workdir, space_id, branch_id, user, intent, key, write)
    return {**detail, "specification": written}


# --- Routes -----------------------------------------------------------------------------------


@router.get("/-/cibles-de-reference")
async def get_reference_choices(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    """Ce qu'une référence posée sur une colonne peut viser (ticket f48544d8) : les genres de
    cible, les types de la cartographie (chacun une entrée de la liste des types d'objet) et
    les cibles, dans la vue de la personne. Règle 7 du ticket : seulement ce qu'elle peut
    lire, capacité par capacité, lues sur l'espace à chaque appel. Lu avec `contrats:read` :
    le tableau des colonnes en tire les libellés des cibles pour qui ne fait que lire."""
    capabilities = await load_capabilities(conn, user, space_id)
    return await _read(
        conn, crypto, workdir, space_id, branch_id, user,
        lambda root, _raw: reference_choices(root, capabilities),
    )  # fmt: skip


@router.get("/-/colonnes-referencantes")
async def get_referencing_columns(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    cible: str = Query(pattern=f"^({'|'.join(TARGET_KINDS)})$"),
    ref: str = Query(default="", max_length=_TEXT),
    domaine: str = Query(default="", max_length=_TEXT),
) -> dict[str, object]:
    """Les colonnes de contrats qui référencent une cible (ticket 682eb892) : la page de la
    cible les liste, avec de quoi ouvrir chaque contrat. `ref` : la désignation exacte de la
    cible ; pour les datasets, `domaine` les demande tous d'un coup (la page d'un domaine
    montre chacun de ses datasets : une lecture par page, pas une par dataset).

    `contrats:read` suffit et décide de tout : sans lui, 403, et l'écran ne demande rien.
    Seuls les fichiers de métadonnées sont lus (`contrats.metadata_usages`)."""
    prefix = f"{domaine}/" if cible == TARGET_DATASET and domaine else ""
    if not (ref or prefix):
        return {"columns": []}

    def wanted(target: str) -> bool:
        return target == ref if ref else target.startswith(prefix)

    found = await _read(
        conn, crypto, workdir, space_id, branch_id, user,
        lambda root, _raw: referencing_columns(root, cible, wanted),
    )  # fmt: skip
    return {"columns": [c.payload() for c in found]}


@router.get("/{key}/versions/{name}/specification")
async def get_specification(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    name: str,
) -> dict[str, object]:
    """Le contenu d'une version d'un contrat de fichiers : parties, fichiers, colonnes et
    listes de valeurs, avec leurs problèmes."""
    return await _read(
        conn, crypto, workdir, space_id, branch_id, user,
        lambda root, _raw: _specification(root, key, name),
    )  # fmt: skip


@router.post("/{key}/versions", status_code=201)
async def create_version(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    body: VersionBody,
) -> dict[str, object]:
    """Ajoute une version à un contrat de fichiers : copie complète de la dernière (vide
    pour la première) ; elle devient la dernière, la précédente est figée."""
    name = body.name.strip()
    written: dict[str, Any] = {}

    def write(root: Path, _raw: RawContracts) -> None:
        create_files_version(root, key, name, now=now_utc())
        written.update(_specification(root, key, name))

    detail = await _write(
        conn, crypto, workdir, space_id, branch_id, user,
        f"crée la version {name} du contrat {key}", key, write,
    )  # fmt: skip
    return {**detail, "specification": written}


@router.put("/{key}/versions/{name}/note")
async def put_version_note(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    name: str,
    body: NoteBody,
) -> dict[str, object]:
    """Pose la note de version (écrite à la main) de la dernière version (ticket 7a284a06) ;
    une ancienne version est figée. La même note ne réécrit rien."""
    written: dict[str, Any] = {}

    def write(root: Path, _raw: RawContracts) -> None:
        set_version_note(root, key, name, body.note, now=now_utc())
        written.update(_specification(root, key, name))

    detail = await _write(
        conn, crypto, workdir, space_id, branch_id, user,
        f"note de la version {name} du contrat {key}", key, write,
    )  # fmt: skip
    return {**detail, "specification": written}


@router.put("/{key}/versions/{name}/parties/{party_key}")
async def put_party_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    name: str,
    party_key: str,
    body: PartyBody,
) -> dict[str, object]:
    """Ajoute une partie (`create`) ou change son nom ; sa clé est figée."""
    party = Party(key=party_key, name=body.name.strip())
    return await _write_spec(
        conn, crypto, workdir, space_id, branch_id, user,
        f"partie {party_key} du contrat {key}", key, name,
        lambda spec: put_party(spec, party, create=body.create),
    )  # fmt: skip


@router.delete("/{key}/versions/{name}/parties/{party_key}")
async def drop_party_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    name: str,
    party_key: str,
) -> dict[str, object]:
    """Retire une partie ; refusé tant qu'un fichier ou une règle la cite."""
    return await _write_spec(
        conn, crypto, workdir, space_id, branch_id, user,
        f"retire la partie {party_key} du contrat {key}", key, name,
        lambda spec: drop_party(spec, party_key),
    )  # fmt: skip


@router.put("/{key}/versions/{name}/fichiers/{file_key}")
async def put_file_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    name: str,
    file_key: str,
    body: FileBody,
) -> dict[str, object]:
    """Ajoute un fichier (`create`, sans colonne) ou change son en-tête (nom, description,
    parties émettrices, modèle du nom, forme) ; ses colonnes et ses règles ne bougent pas."""
    data_file = _data_file(file_key, body)
    return await _write_spec(
        conn, crypto, workdir, space_id, branch_id, user,
        f"fichier {file_key} du contrat {key}", key, name,
        lambda spec: put_file_header(spec, data_file, create=body.create),
    )  # fmt: skip


@router.delete("/{key}/versions/{name}/fichiers/{file_key}")
async def drop_file_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    name: str,
    file_key: str,
) -> dict[str, object]:
    """Retire un fichier, ses colonnes et ses règles."""
    return await _write_spec(
        conn, crypto, workdir, space_id, branch_id, user,
        f"retire le fichier {file_key} du contrat {key}", key, name,
        lambda spec: drop_file(spec, file_key),
    )  # fmt: skip


@router.put("/{key}/versions/{name}/fichiers/{file_key}/colonnes")
async def put_column_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    name: str,
    file_key: str,
    body: PutColumnBody,
) -> dict[str, object]:
    """Ajoute une colonne (à la fin ou au rang `position`), ou modifie la colonne
    `previous` (renommage compris : la colonne qui commande, les règles et les métadonnées
    suivent). `metadata` : les métadonnées de la colonne, écrites dans la même écriture."""
    column = _column(body.column)
    previous = body.previous.strip()
    items = (
        None
        if body.metadata is None
        else [Metadata(m.type.strip(), m.target.strip(), m.ref.strip()) for m in body.metadata]
    )

    def metadata(current: ColumnMetadata) -> ColumnMetadata:
        moved = current.renamed(name, file_key, previous, column.name) if previous else current
        if items is None:
            return moved
        # Contrôlées dans l'écriture : une métadonnée mal formée y est refusée comme toute
        # autre (« contract_metadata_invalid », 422), rien n'est écrit.
        checked = checked_items(items, f"{file_key} · {column.name}")
        return moved.put(name, file_key, column.name, checked)

    return await _write_spec(
        conn, crypto, workdir, space_id, branch_id, user,
        f"colonne {column.name} du fichier {file_key} du contrat {key}", key, name,
        lambda spec: put_column(
            spec, file_key, column, previous=previous, position=body.position
        ),
        metadata if previous not in ("", column.name) or items is not None else None,
    )  # fmt: skip


@router.post("/{key}/versions/{name}/fichiers/{file_key}/colonnes/ajouter")
async def add_columns_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    name: str,
    file_key: str,
    body: AddColumnsBody,
) -> dict[str, object]:
    """Ajoute plusieurs colonnes à la fin du fichier, dans l'ordre, en une écriture : toutes
    ou aucune (coller le tableau des colonnes d'une spécification depuis un tableur). Mêmes
    contrôles qu'une colonne ajoutée seule : un nom déjà pris, dans le fichier ou deux fois
    dans l'appel, est refusé (« contract_files_duplicate »). `lists` : des listes de valeurs
    créées avant les colonnes, dans la même écriture (importer depuis un schéma) ; une clé
    déjà prise est refusée, comme à la création d'une liste."""
    columns = [_column(c) for c in body.columns]
    value_lists = [_value_list(item.key.strip(), item) for item in body.lists]

    def change(spec: FilesSpec) -> FilesSpec:
        for value_list in value_lists:
            spec = put_list(spec, value_list, create=True)
        for column in columns:
            spec = put_column(spec, file_key, column)
        return spec

    return await _write_spec(
        conn, crypto, workdir, space_id, branch_id, user,
        f"ajoute {len(columns)} colonnes au fichier {file_key} du contrat {key}", key, name,
        change,
    )  # fmt: skip


@router.post("/{key}/versions/{name}/fichiers/{file_key}/colonnes/deplacer")
async def move_column_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    name: str,
    file_key: str,
    body: MoveColumnBody,
) -> dict[str, object]:
    """Déplace une colonne au rang `position` ; les numéros suivent l'ordre."""
    return await _write_spec(
        conn, crypto, workdir, space_id, branch_id, user,
        f"déplace la colonne {body.column} du fichier {file_key} du contrat {key}", key, name,
        lambda spec: move_column(spec, file_key, body.column, body.position),
    )  # fmt: skip


@router.delete("/{key}/versions/{name}/fichiers/{file_key}/colonnes")
async def drop_column_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    name: str,
    file_key: str,
    colonne: str,
) -> dict[str, object]:
    """Retire la colonne `colonne` et ses cases de règles."""
    return await _write_spec(
        conn, crypto, workdir, space_id, branch_id, user,
        f"retire la colonne {colonne} du fichier {file_key} du contrat {key}", key, name,
        lambda spec: drop_column(spec, file_key, colonne),
    )  # fmt: skip


@router.put("/{key}/versions/{name}/fichiers/{file_key}/commande")
async def set_control_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    name: str,
    file_key: str,
    body: ControlBody,
) -> dict[str, object]:
    """Choisit la colonne qui commande (une colonne qui a une liste de valeurs) ; vide :
    aucune, elle est facultative. En changer, ou la retirer, supprime les règles, qui
    portaient sur ses valeurs."""
    column = body.column.strip()
    return await _write_spec(
        conn, crypto, workdir, space_id, branch_id, user,
        f"colonne qui commande du fichier {file_key} du contrat {key} : {column or 'aucune'}",
        key, name, lambda spec: set_control(spec, file_key, column),
    )  # fmt: skip


@router.put("/{key}/versions/{name}/fichiers/{file_key}/regles")
async def put_rule_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    name: str,
    file_key: str,
    body: RuleBody,
) -> dict[str, object]:
    """Règle une valeur de la colonne qui commande : partie émettrice, description et
    cases (remplacées en entier ; une colonne sans case garde son défaut)."""
    rule = _rule(body)
    return await _write_spec(
        conn, crypto, workdir, space_id, branch_id, user,
        f"règles de {rule.value} du fichier {file_key} du contrat {key}", key, name,
        lambda spec: put_rule(spec, file_key, rule),
    )  # fmt: skip


@router.delete("/{key}/versions/{name}/fichiers/{file_key}/regles")
async def drop_rule_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    name: str,
    file_key: str,
    valeur: str,
) -> dict[str, object]:
    """Efface les règles de la valeur `valeur` : elle revient aux obligations par défaut,
    sans partie émettrice. La valeur reste dans sa liste."""
    return await _write_spec(
        conn, crypto, workdir, space_id, branch_id, user,
        f"efface les règles de {valeur} du fichier {file_key} du contrat {key}", key, name,
        lambda spec: drop_rule(spec, file_key, valeur),
    )  # fmt: skip


@router.post("/{key}/versions/{name}/fichiers/{file_key}/regles/copier")
async def copy_rule_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    name: str,
    file_key: str,
    body: CopyRuleBody,
) -> dict[str, object]:
    """Copie les cases de la valeur `source` vers chacune des valeurs `targets`, en une
    écriture (leur partie émettrice et leur description sont gardées) : ne pas saisir des
    centaines de cases une à une. Chaque copie est indépendante ensuite."""
    source = body.source.strip()
    targets = [t.strip() for t in body.targets if t.strip() != source]

    def change(spec: FilesSpec) -> FilesSpec:
        for target in targets:
            spec = copy_rule(spec, file_key, source, target)
        return spec

    return await _write_spec(
        conn, crypto, workdir, space_id, branch_id, user,
        f"copie les règles de {source} du fichier {file_key} du contrat {key}", key, name,
        change,
    )  # fmt: skip


@router.put("/{key}/versions/{name}/listes/{list_key}")
async def put_list_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    name: str,
    list_key: str,
    body: ListBody,
) -> dict[str, object]:
    """Ajoute une liste de valeurs (`create`) ou la remplace (nom, description, valeurs) ;
    une valeur retirée l'est aussi des règles, une valeur renommée (`renames`) les garde."""
    value_list = _value_list(list_key, body)
    olds = [r.old.strip() for r in body.renames]
    if len(set(olds)) != len(olds):
        raise _error(ContractError("contract_files_rename_invalid", list_key))
    renames = {r.old.strip(): r.new.strip() for r in body.renames}
    return await _write_spec(
        conn, crypto, workdir, space_id, branch_id, user,
        f"liste {list_key} du contrat {key}", key, name,
        lambda spec: put_list(spec, value_list, create=body.create, renames=renames),
    )  # fmt: skip


@router.delete("/{key}/versions/{name}/listes/{list_key}")
async def drop_list_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ContratsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    name: str,
    list_key: str,
) -> dict[str, object]:
    """Retire une liste ; refusé tant qu'une colonne ou une clé la cite."""
    return await _write_spec(
        conn, crypto, workdir, space_id, branch_id, user,
        f"retire la liste {list_key} du contrat {key}", key, name,
        lambda spec: drop_list(spec, list_key),
    )  # fmt: skip
