"""Le type de document `contrat_schema_version` des primitives communes (ticket docflow
61508122, epic « Contrats — version par URL et schémas complémentaires d'opération »).

Un schéma complémentaire se déclare dans le manifeste (`schemas` du type `contrat`, comme
la liste des documents) ; son fichier, version par version, se lit et s'écrit ici, avec
le même validateur que l'écran (`contrats/schemas.py`) : « reprendre ce qu'on a fait pour
le ticket Type de document contrat redéfini dans les primitives MCP ».
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ossie_studio.contrats.format import ContractError, contract_path, load_contracts, read_contract
from ossie_studio.contrats.schema_model import (
    SCHEMA_FORMATS,
    is_valid_schema_key,
    is_valid_schema_version,
)
from ossie_studio.contrats.schemas import (
    deposit_schema_version,
    remove_schema_version,
    schema_version_path,
)
from ossie_studio.contrats.url_fetch import masked_url
from ossie_studio.drafts.store import git_blob_sha
from ossie_studio.mcp_surface.contrat_documents import _bad, _key, _refusal
from ossie_studio.mcp_surface.document_type_base import (
    Document,
    DocumentError,
    Item,
    ListQuery,
    Location,
)

DOC_TYPE = "contrat_schema_version"


def locate_schema_version(root: Path | None, identity: Mapping[str, Any]) -> Location:
    key = _key(DOC_TYPE, identity)
    schema_key, name = identity.get("schema"), identity.get("version")
    if not isinstance(schema_key, str) or not is_valid_schema_key(schema_key):
        raise _bad(DOC_TYPE, "schema", schema_key, "une clé de schéma (ex. « commande-creee »)")
    if not isinstance(name, str) or not is_valid_schema_version(name):
        raise _bad(DOC_TYPE, "version", name, "un nom de version (ex. « 1.0 »)")
    path = None
    contract = read_contract(root, key) if root is not None else None
    schema = contract.schema(schema_key) if contract is not None else None
    version = schema.version(name) if schema is not None else None
    if root is not None and contract is not None and schema is not None and version is not None:
        path = schema_version_path(root, contract, schema, version)
    return Location(DOC_TYPE, {"key": key, "schema": schema_key, "version": name}, path)


class ContratSchemaVersionStore:
    """Le fichier d'une version de schéma : déposer (création) ou remplacer
    (modification), mêmes contrôles que l'écran (un JSON Schema invalide est refusé).
    Le schéma doit figurer dans le manifeste (type `contrat`)."""

    def read(self, root: Path, location: Location) -> Document | None:
        if location.path is None or not (root / location.path).is_file():
            return None
        data = (root / location.path).read_bytes()
        text = data.decode("utf-8-sig", errors="replace")
        return Document(text, git_blob_sha(data), location.path)

    def write(self, root: Path, location: Location, content: Any, *, create: bool) -> list[str]:
        if not isinstance(content, str):
            raise DocumentError(
                "write_content_invalid",
                "$",
                "Le contenu d'une version de schéma est son fichier, en texte.",
                received=type(content).__name__,
            )
        key = location.identity["key"]
        schema_key, name = location.identity["schema"], location.identity["version"]
        contract = read_contract(root, key)
        schema = contract.schema(schema_key) if contract is not None else None
        if schema is not None and create and schema.version(name) is not None:
            raise _refusal(ContractError("contract_schema_version_taken", name), "version")
        # L'extension du fichier est la première du format déclaré (`.json` pour JSON
        # Schema) : un agent donne le texte, pas un nom de fichier.
        extension = next(iter(SCHEMA_FORMATS.get(schema.format, {})), ".txt") if schema else ""
        try:
            deposit_schema_version(
                root, key, schema_key, name, f"schema{extension}", content.encode()
            )
        except ContractError as exc:
            raise _refusal(exc) from None
        return []

    def delete(self, root: Path, location: Location) -> None:
        identity = location.identity
        try:
            remove_schema_version(root, identity["key"], identity["schema"], identity["version"])
        except ContractError as exc:
            raise _refusal(exc, "version") from None


def contrat_schema_versions(root: Path, query: ListQuery) -> list[Item]:
    """Les versions des schémas complémentaires : opération, format, URL éventuelle."""
    wanted = query.identity.get("key")
    out: list[Item] = []
    for key, contract in sorted(load_contracts(root).items()):
        if isinstance(wanted, str) and wanted and key != wanted:
            continue
        for schema in contract.schemas:
            for version in schema.versions:
                path = contract_path(contract, version.file)
                summary: dict[str, Any] = {
                    "operation": schema.operation,
                    "format": schema.format,
                    "name": schema.name,
                }
                if version.url:
                    # Sans identifiant ni jeton, comme à l'écran (décision de Gael, ticket
                    # 3ca21178) ; rien n'est réécrit dans Git.
                    summary.update(url=masked_url(version.url), recupere_le=version.fetched_at)
                out.append(
                    Item(
                        {"key": key, "schema": schema.key, "version": version.name},
                        f"{key} {schema.key} {version.name}",
                        path,
                        summary,
                    )
                )
    return out
