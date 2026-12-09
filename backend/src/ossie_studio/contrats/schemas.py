"""Schémas complémentaires d'une opération : les écritures (ticket docflow 937bfcea).

Le modèle, le format YAML, les décisions de Gael et les contrôles à la lecture sont dans
`contrats/schema_model.py`. Ici : ajouter, modifier, retirer un schéma et ses versions,
dans la copie de travail du brouillon, de façon déterministe (même contrat, mêmes
octets) ; le commit local est fait par l'appelant, comme pour le reste de `contrat.yaml`.

Supprimer un schéma supprime **ses fichiers**, rien d'autre (critère 4 ; avant les
domaines du 07/12/2026, son répertoire). Rien n'est jamais écrit dans raw.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from ossie_studio.contrats.format import (
    MANIFEST_NAME,
    Contract,
    ContractError,
    ContractVersion,
    contract_path,
    dump_contract,
    is_http_url,
    next_version_name,
    plain_target,
    read_contract,
    unlink_own_file,
)
from ossie_studio.contrats.operations import FlowUse
from ossie_studio.contrats.schema_model import (
    SCHEMA_FORMATS,
    OperationSchema,
    SchemaVersion,
    check_schema_content,
    expected_schema_files,
    is_valid_schema_key,
    is_valid_schema_version,
    schema_extension,
    schema_version_file,
)
from ossie_studio.contrats.url_fetch import masked_url
from ossie_studio.problems import Problem
from ossie_studio.tree_guard import is_plain_file


def _write(root: Path, rel: str, content: str | bytes) -> None:
    # Jamais à travers un lien symbolique du dépôt (ticket 15e80eea) : `plain_target`.
    target = plain_target(root, rel)
    target.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        target.write_bytes(content)
    else:
        target.write_text(content, encoding="utf-8")


def _contract(root: Path, key: str) -> Contract:
    contract = read_contract(root, key)
    if contract is None:
        raise ContractError("contract_not_found", key)
    return contract


def _schema(contract: Contract, schema_key: str) -> OperationSchema:
    schema = contract.schema(schema_key)
    if schema is None:
        raise ContractError("contract_schema_not_found", schema_key)
    return schema


def _save(root: Path, contract: Contract, schemas: tuple[OperationSchema, ...]) -> Contract:
    updated = replace(contract, schemas=schemas)
    _write(root, contract_path(contract, MANIFEST_NAME), dump_contract(updated))
    return updated


def _replaced(contract: Contract, schema: OperationSchema) -> tuple[OperationSchema, ...]:
    return tuple(schema if s.key == schema.key else s for s in contract.schemas)


def add_schema(
    root: Path, key: str, schema: OperationSchema, operations: set[str] | None
) -> Contract:
    """Ajoute un schéma, sans version. `operations` : celles du contrat (None si elles
    ne sont pas vérifiables ici). Lève ContractError : clé invalide ou déjà prise, nom
    vide, format inconnu, opération absente du contrat — refusée à l'écriture, alors
    qu'à la lecture une opération disparue est seulement signalée (le schéma reste)."""
    contract = _contract(root, key)
    if not is_valid_schema_key(schema.key):
        raise ContractError("contract_schema_key_invalid", schema.key)
    if contract.schema(schema.key) is not None:
        raise ContractError("contract_schema_duplicate", schema.key)
    if not schema.name.strip():
        raise ContractError("contract_schema_name_missing", schema.key)
    if schema.format not in SCHEMA_FORMATS:
        raise ContractError("contract_schema_format_unknown", f"{schema.key} · {schema.format}")
    if not schema.operation.strip():
        raise ContractError("contract_schema_operation_required", schema.key)
    if operations is not None and schema.operation not in operations:
        raise ContractError(
            "contract_schema_operation_unknown", f"{schema.key} · {schema.operation}"
        )
    return _save(root, contract, (*contract.schemas, replace(schema, versions=())))


def update_schema(root: Path, key: str, schema_key: str, name: str, recognition: str) -> Contract:
    """Change le nom et le texte de reconnaissance (la clé, l'opération et le format
    sont figés : les fichiers et les flux en dépendent)."""
    contract = _contract(root, key)
    schema = _schema(contract, schema_key)
    if not name.strip():
        raise ContractError("contract_schema_name_missing", schema_key)
    updated = replace(schema, name=name.strip(), recognition=recognition.strip())
    return _save(root, contract, _replaced(contract, updated))


def remove_schema(root: Path, key: str, schema_key: str) -> Contract:
    """Retire le schéma du manifeste et supprime les fichiers de ses versions, rien
    d'autre."""
    contract = _contract(root, key)
    schema = _schema(contract, schema_key)
    if is_valid_schema_key(schema_key):
        for version in schema.versions:
            _unlink(root, contract, schema, version)
    return _save(root, contract, tuple(s for s in contract.schemas if s.key != schema_key))


def check_schema_file(schema: OperationSchema, version: str, filename: str, raw: bytes) -> str:
    """L'extension rangée d'un fichier déposé dans ce schéma. Lève ContractError
    « contract_schema_content_invalid » : extension étrangère au format, ou contenu qui
    ne correspond pas au format déclaré (JSON Schema seulement est analysé)."""
    label = f"{schema.key} · {version}"
    extension = schema_extension(schema.format, filename)
    if extension is None:
        raise ContractError("contract_schema_content_invalid", f"{label} : {filename}")
    why = check_schema_content(schema.format, filename, raw)
    if why is not None:
        raise ContractError("contract_schema_content_invalid", f"{label} : {why}")
    return extension


def deposit_schema_version(
    root: Path,
    key: str,
    schema_key: str,
    version: str,
    filename: str,
    raw: bytes,
    *,
    url: str | None = None,
    fetched_at: str = "",
) -> tuple[Contract, bool]:
    """Dépose un fichier comme version du schéma (la remplace si elle existe). `url` :
    version par URL (même mécanisme que pour un contrat) ; None garde celle de la
    version remplacée. Rend le contrat écrit et vrai si la version existait."""
    contract = _contract(root, key)
    schema = _schema(contract, schema_key)
    if not is_valid_schema_version(version):
        raise ContractError("contract_schema_version_name_invalid", f"{schema_key} · {version}")
    extension = check_schema_file(schema, version, filename, raw)
    existing = schema.version(version)
    kept = url if url is not None else (existing.url if existing is not None else "")
    if kept and not is_http_url(kept):
        # Détail rendu à l'écran : sans l'identifiant refusé (ticket 3ca21178).
        raise ContractError("contract_version_url_invalid", masked_url(kept)[:200])
    entry = SchemaVersion(
        version,
        schema_version_file(schema_key, version, extension),
        url=kept,
        fetched_at=fetched_at if kept else "",
    )
    if existing is not None and existing.file != entry.file:
        _unlink(root, contract, schema, existing)
    versions = [entry if v.name == version else v for v in schema.versions]
    if existing is None:
        versions.append(entry)
    _write(root, contract_path(contract, entry.file), raw)
    updated = _save(root, contract, _replaced(contract, replace(schema, versions=tuple(versions))))
    return updated, existing is not None


def _unlink(
    root: Path, contract: Contract, schema: OperationSchema, version: SchemaVersion
) -> None:
    """Supprime le fichier d'une version — seulement à l'emplacement que son nom désigne
    (un manifeste modifié à la main ne fait rien supprimer ailleurs)."""
    if version.file in expected_schema_files(schema, version.name):
        unlink_own_file(root, contract_path(contract, version.file))


def remove_schema_version(root: Path, key: str, schema_key: str, version: str) -> Contract:
    contract = _contract(root, key)
    schema = _schema(contract, schema_key)
    found = schema.version(version)
    if found is None:
        raise ContractError("contract_schema_version_not_found", f"{schema_key} · {version}")
    _unlink(root, contract, schema, found)
    kept = tuple(v for v in schema.versions if v.name != version)
    return _save(root, contract, _replaced(contract, replace(schema, versions=kept)))


def next_schema_version(schema: OperationSchema) -> str:
    """La version proposée pour un nouveau dépôt : la suivante de la dernière (même règle
    que les versions d'un contrat : `1.0` → `1.1`, `v2` → `v3`, aucune → `v1`)."""
    names = tuple(ContractVersion(v.name) for v in schema.versions)
    return next_version_name(Contract(key="", name="", format="", versions=names))


def schemas_payload(
    root: Path, contract: Contract, problems: list[Problem], flows: list[FlowUse]
) -> list[dict[str, object]]:
    """Les schémas tels que la fiche du contrat les reçoit (ticket 91d29a37) : chacun avec
    ses versions, ses problèmes et les relations Flux qui le citent (ticket 3d6e0c06)."""
    out: list[dict[str, object]] = []
    for rank, schema in enumerate(contract.schemas):
        out.append(
            {
                "key": schema.key,
                "name": schema.name,
                "operation": schema.operation,
                "format": schema.format,
                "recognition": schema.recognition,
                "versions": [
                    {
                        "name": v.name,
                        "file": v.file,
                        # Une URL à identifiant écrite à la main n'arrive pas telle
                        # quelle à l'écran (ticket 3ca21178).
                        "url": masked_url(v.url),
                        "fetched_at": v.fetched_at,
                        "available": schema_version_path(root, contract, schema, v) is not None,
                    }
                    for v in schema.versions
                ],
                "next_version": next_schema_version(schema),
                "problems": [p.payload() for p in problems if p.field == f"schemas[{rank}]"],
                "flows": [flow_payload(u) for u in flows if u.schema == schema.key],
            }
        )
    return out


def flow_payload(use: FlowUse) -> dict[str, object]:
    return {
        "ref": use.ref,
        "name": use.name,
        "path": use.path,
        "operation": use.operation,
        "schema": use.schema,
        "version": use.version,
        # Le fichier cité d'un contrat de fichiers (ticket 9d0054a7), vide sinon.
        "fichier": use.fichier,
        "broken": use.broken,
    }


def schema_version_path(
    root: Path, contract: Contract, schema: OperationSchema, version: SchemaVersion
) -> str | None:
    """Le fichier d'une version (relatif à la copie de travail), s'il est là. Un lien
    symbolique n'est pas ce fichier (ticket 15e80eea) : l'appelant lit ce chemin et le
    rend dans sa réponse."""
    if version.file not in expected_schema_files(schema, version.name):
        return None
    rel = contract_path(contract, version.file)
    return rel if is_plain_file(root, root / rel) else None
