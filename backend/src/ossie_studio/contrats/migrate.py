"""« Migrer dans l'espace Contrats » (ticket 8557af9d) : une version ou un document
« marqué depuis raw » devient une version déposée ou un document rédigé, avec le contenu
actuel du fichier raw. Gael : « il faut bloquer la publication ou proposer de migrer le
contrat dans la partie contrat » — la migration détache le contrat de la source, qui
peut alors être supprimée sans que la publication soit refusée.

Le contenu se lit dans la vue (branche + brouillon) ; si la source n'y est plus
(suppression pas encore publiée), dans la copie de lecture de la tête publiée : l'appelant
le lit d'abord (`version_content` / `document_content` sur la copie) et le passe en
`fallback` — lu avant d'écrire, pour ne pas tenir deux verrous à la fois. Introuvable des
deux côtés : refus `contract_migrate_content_missing` — il ne reste qu'à retirer la
version.

Le format de `contrat.yaml` ne change pas : l'entrée passe de `{version, source,
chemin}` à `{version, fichier}` (ou un document perd `source` et `chemin`).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path, PurePosixPath

from ossie_studio.contrats.format import (
    Contract,
    ContractDocument,
    ContractError,
    ContractVersion,
    _write,
    check_deposit,
    contract_dir,
    document_path,
    dump_contract,
    manifest_path,
    raw_contract_path,
    raw_document_path,
    read_contract,
    version_file,
)


def _contract(root: Path, key: str) -> Contract:
    contract = read_contract(root, key)
    if contract is None:
        raise ContractError("contract_not_found", key)
    return contract


Content = tuple[str, bytes]  # (nom du fichier, contenu)


def _at(root: Path, rel: str | None) -> Content | None:
    if rel and (root / rel).is_file():
        return PurePosixPath(rel).name, (root / rel).read_bytes()
    return None


def version_content(root: Path, contract: Contract, version: ContractVersion) -> Content | None:
    """Le fichier raw d'une version marquée depuis raw, dans cet arbre (vue ou copie)."""
    return _at(root, raw_contract_path(root, contract.format, version.source, version.path))


def document_content(root: Path, document: ContractDocument) -> Content | None:
    return _at(root, raw_document_path(root, document.source, document.path))


def _first(*found: Callable[[], Content | None]) -> Content | None:
    for get in found:
        content = get()
        if content is not None:
            return content
    return None


def migrate_version(root: Path, key: str, name: str, fallback: Content | None = None) -> Contract:
    """La version `name` marquée depuis raw devient une version déposée."""
    contract = _contract(root, key)
    version = contract.version(name)
    if version is None:
        raise ContractError("contract_version_not_found", name)
    if version.deposited:
        raise ContractError("contract_migrate_not_raw", name)
    found = _first(lambda: version_content(root, contract, version), lambda: fallback)
    if found is None:
        raise ContractError("contract_migrate_content_missing", name)
    filename, raw = found
    extension = check_deposit(contract.format, filename, raw)
    deposited = ContractVersion(name=name, file=version_file(name, extension))
    updated = replace(
        contract, versions=tuple(deposited if v.name == name else v for v in contract.versions)
    )
    _write(root, f"{contract_dir(key)}/{deposited.file}", raw)
    _write(root, manifest_path(key), dump_contract(updated))
    return updated


def migrate_document(
    root: Path, key: str, document_key: str, fallback: Content | None = None
) -> Contract:
    """Le document marqué depuis raw devient un document rédigé (`documents/<clé>.md`)."""
    contract = _contract(root, key)
    document = contract.document(document_key)
    if document is None:
        raise ContractError("contract_document_not_found", document_key)
    if document.written:
        raise ContractError("contract_migrate_not_raw", document_key)
    found = _first(lambda: document_content(root, document), lambda: fallback)
    if found is None:
        raise ContractError("contract_migrate_content_missing", document_key)
    written = replace(document, source="", path="")
    updated = replace(
        contract,
        documents=tuple(written if d.key == document_key else d for d in contract.documents),
    )
    _write(root, document_path(key, document_key), found[1])
    _write(root, manifest_path(key), dump_contract(updated))
    return updated
