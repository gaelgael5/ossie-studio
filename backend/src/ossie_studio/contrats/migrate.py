"""« Migrer dans l'espace Contrats » (ticket 8557af9d) : une version ou un document
« marqué depuis raw » devient une version déposée ou un document rédigé, avec le contenu
actuel du fichier raw. Gael : « il faut bloquer la publication ou proposer de migrer le
contrat dans la partie contrat » — la migration détache le contrat de la source, qui
peut alors être supprimée sans que la publication soit refusée.

Le contenu se lit en base (epic « Raw hors du dépôt de travail », ticket fe9b62bd) : raw
n'est plus versionné, il n'y a plus de tête publiée où le chercher, et la source n'a pas
besoin d'être encore dans la vue (suppression pas encore publiée). L'appelant charge
d'abord ce contenu (`version_object` ou `document_object`, puis `db_with_contents`), puis
écrit — lu avant d'écrire, pour ne pas tenir de verrou pendant la lecture en base.
Absent de la base : refus
`contract_migrate_content_missing` — il ne reste qu'à retirer la version.

Le format de `contrat.yaml` ne change pas : l'entrée passe de `{version, source,
chemin}` à `{version, fichier}` (ou un document perd `source` et `chemin`).
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path, PurePosixPath

from ossie_studio.contrats.format import (
    MANIFEST_NAME,
    Contract,
    ContractDocument,
    ContractError,
    ContractVersion,
    _write,
    check_deposit,
    contract_path,
    document_path,
    dump_contract,
    raw_document_rel,
    read_contract,
    version_file,
)
from ossie_studio.contrats.raw import RawContracts, RawKey, split_raw_path


def _contract(root: Path, key: str) -> Contract:
    contract = read_contract(root, key)
    if contract is None:
        raise ContractError("contract_not_found", key)
    return contract


Content = tuple[str, bytes]  # (nom du fichier, contenu)


def version_object(
    raw: RawContracts, contract: Contract, version: ContractVersion
) -> RawKey | None:
    """L'objet raw (source, copie) d'une version marquée depuis raw, s'il est en base —
    que la source soit encore dans la vue ou non."""
    if version.deposited:
        return None
    copy = raw.copy(contract.format, version.source, version.path)
    return (version.source, copy) if copy is not None else None


def document_object(document: ContractDocument) -> RawKey | None:
    """L'objet raw (source, `docs/<chemin>`) d'un document marqué depuis raw."""
    if document.written or document.attached:
        return None
    rel = raw_document_rel(document.source, document.path)
    return split_raw_path(rel) if rel is not None else None


def _content(raw: RawContracts, found: RawKey | None) -> Content | None:
    data = raw.content(*found) if found is not None else None
    return (PurePosixPath(found[1]).name, data) if found is not None and data is not None else None


def version_content(
    raw: RawContracts, contract: Contract, version: ContractVersion
) -> Content | None:
    """Le contenu en base (s'il est chargé) de la copie d'une version marquée depuis raw."""
    return _content(raw, version_object(raw, contract, version))


def document_content(raw: RawContracts, document: ContractDocument) -> Content | None:
    return _content(raw, document_object(document))


def migrate_version(root: Path, raw: RawContracts, key: str, name: str) -> Contract:
    """La version `name` marquée depuis raw devient une version déposée, au contenu de
    l'objet en base (chargé dans `raw`)."""
    contract = _contract(root, key)
    version = contract.version(name)
    if version is None:
        raise ContractError("contract_version_not_found", name)
    if version.deposited:
        raise ContractError("contract_migrate_not_raw", name)
    found = version_content(raw, contract, version)
    if found is None:
        raise ContractError("contract_migrate_content_missing", name)
    filename, data = found
    extension = check_deposit(contract.format, filename, data)
    # `name` est la référence : la version migrée garde sa vue (ticket 9cfc2116).
    deposited = ContractVersion(
        name=version.name, file=version_file(name, extension), view=version.view
    )
    updated = replace(
        contract, versions=tuple(deposited if v.ref == name else v for v in contract.versions)
    )
    _write(root, contract_path(contract, deposited.file), data)
    _write(root, contract_path(contract, MANIFEST_NAME), dump_contract(updated))
    return updated


def migrate_document(root: Path, raw: RawContracts, key: str, document_key: str) -> Contract:
    """Le document marqué depuis raw devient un document rédigé (`documents/<clé>.md`),
    au contenu de l'objet en base (chargé dans `raw`)."""
    contract = _contract(root, key)
    document = contract.document(document_key)
    if document is None:
        raise ContractError("contract_document_not_found", document_key)
    if document.written or document.attached:
        raise ContractError("contract_migrate_not_raw", document_key)
    found = document_content(raw, document)
    if found is None:
        raise ContractError("contract_migrate_content_missing", document_key)
    written = replace(document, source="", path="")
    updated = replace(
        contract,
        documents=tuple(written if d.key == document_key else d for d in contract.documents),
    )
    _write(root, document_path(contract.domain, contract.key, document_key), found[1])
    _write(root, contract_path(contract, MANIFEST_NAME), dump_contract(updated))
    return updated
