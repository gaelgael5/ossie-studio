"""Contrats d'import (ticket docflow 7b164d3f, epic « Imports par API »).

Gael : « Il ne faut pas le mettre avec les autres contrats, on va le placer dans un
répertoire qui soit dédié aux contrats pour les flux d'imports. Pour aller voir la liste
complète des contrats d'import on peut aussi passer par le menu Réglages et aller dans
le sous-menu Connecteurs Imports. »

Les contrats des API dont Ossie-studio lit des données pour ses imports : OpenAPI (3.x
ou Swagger 2.0) pour REST, SDL ou introspection JSON pour GraphQL. Ils sont rangés dans
un répertoire dédié, **distinct de `contrats/`** : l'espace Contrats, raw et l'index des
contrats exposés ne le parcourent jamais. La forme reprend celle de `contrats/`
(`contrats/format.py` : même manifeste, mêmes noms de version, mêmes fichiers déposés
tels quels), sans les documents ni les versions marquées depuis raw :

    contrats-imports/<clé en minuscules>/
      contrat.yaml                  ← clé, nom, format (openapi | graphql), versions
      versions/<version>.<ext>      ← fichiers déposés, tels quels

Un fichier est analysé avant d'être enregistré : un fichier qui n'est ni OpenAPI ni
GraphQL est refusé, rien n'est écrit. Un import désigne son contrat par sa clé
(`ImportDeclaration.contract`) ; un contrat qu'un import utilise ne se supprime pas.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from ossie_studio.cartographie.model import is_valid_key
from ossie_studio.contrats.format import (
    FORMAT_GRAPHQL,
    FORMAT_OPENAPI,
    Contract,
    ContractError,
    ContractVersion,
    deposit_extension,
    dump_contract,
    is_valid_version_name,
    parse_contract,
    version_file,
)
from ossie_studio.imports.declaration import parse_declaration
from ossie_studio.imports.errors import ImportsError
from ossie_studio.parsers import graphql, openapi
from ossie_studio.problems import Problem
from ossie_studio.referentiels.repo import imports_dir as referentiel_imports_dir
from ossie_studio.referentiels.repo import list_referentiels
from ossie_studio.slugs import is_valid_slug
from ossie_studio.tree_guard import plain_path

# Le rangement d'un contrat d'import : le répertoire dédié, puis le manifeste dans le
# répertoire du contrat (`{key}` : la clé en minuscules). PROPOSITION en attente de
# validation par Gael (point « s'arrêter et demander » du ticket 7b164d3f) : changer le
# rangement ne touche que cette ligne (et les tests).
MANIFEST_LAYOUT = "contrats-imports/{key}/contrat.yaml"
IMPORT_CONTRACTS_DIR, _, MANIFEST_NAME = MANIFEST_LAYOUT.partition("/{key}/")

# Les formats acceptés : pas de WSDL (on n'importe pas depuis un service SOAP).
FORMATS = (FORMAT_OPENAPI, FORMAT_GRAPHQL)

# Cibles d'import qui peuvent citer un contrat.
REFERENTIEL = "referentiel"
CARTOGRAPHIE = "cartographie"


# --- Chemins (toujours déduits de la clé, jamais choisis) --------------------------------


def contract_dir(key: str) -> str:
    return manifest_path(key).rsplit("/", 1)[0]


def manifest_path(key: str) -> str:
    return MANIFEST_LAYOUT.format(key=key.lower())


def version_path(contract: Contract, version: ContractVersion) -> str:
    """Le fichier déposé d'une version, relatif à la copie de travail."""
    return f"{contract_dir(contract.key)}/{version.file}"


def _well_placed(fmt: str, version: ContractVersion) -> bool:
    """Le fichier d'une version est-il à l'emplacement que son nom et le format
    désignent (`versions/<nom>.<ext>`) ?"""
    extension = deposit_extension(fmt, version.file)
    return extension is not None and version.file == version_file(version.name, extension)


def version_content_path(root: Path, contract: Contract, version: ContractVersion) -> str | None:
    """Le fichier déposé d'une version, s'il est à sa place et présent ; None sinon (un
    manifeste modifié à la main ne fait rien lire ailleurs)."""
    if not version.deposited or not _well_placed(contract.format, version):
        return None
    rel = version_path(contract, version)
    return rel if (root / rel).is_file() else None


# --- Analyse d'un fichier déposé ----------------------------------------------------------


@dataclass(frozen=True)
class FileAnalysis:
    """Ce que l'analyse d'un fichier montre avant l'enregistrement."""

    format: str  # openapi | graphql
    extension: str  # extension rangée (yaml, json, graphql)
    spec: str  # openapi | swagger | graphql
    version: str = ""  # version d'OpenAPI ou de Swagger
    title: str = ""
    declared_version: str = ""  # info.version
    operations: int | None = None

    def payload(self) -> dict[str, Any]:
        out: dict[str, Any] = {"format": self.format, "spec": self.spec}
        if self.spec != FORMAT_GRAPHQL:
            out.update(
                openapi=self.version,
                title=self.title,
                declared_version=self.declared_version,
                operations=self.operations,
            )
        return out


def detect_format(filename: str, raw: bytes) -> str | None:
    """Le format d'un fichier d'après son contenu : `openapi` (3.x ou Swagger 2.0),
    `graphql` (SDL ou introspection JSON), None sinon."""
    if filename.lower().endswith((".yaml", ".yml", ".json")) and openapi.sniff_contract(
        filename, raw
    ) in (openapi.CONTRACT_OPENAPI, openapi.CONTRACT_SWAGGER):
        return FORMAT_OPENAPI
    if graphql.sniff_contract(filename, raw) is not None:
        return FORMAT_GRAPHQL
    return None


def analyze_file(filename: str, raw: bytes) -> FileAnalysis:
    """Analyse un fichier avant dépôt, avec les fonctions d'analyse des contrats
    (`parsers/openapi.py`, `parsers/graphql.py`). Lève ContractError :
    « import_contract_unrecognized » (ni OpenAPI ni GraphQL) ou
    « contract_version_malformed » (reconnu mais mal formé, le détail dit pourquoi)."""
    fmt = detect_format(filename, raw)
    extension = deposit_extension(fmt, filename) if fmt else None
    if fmt is None or extension is None:
        raise ContractError("import_contract_unrecognized")
    if fmt == FORMAT_OPENAPI:
        swagger = openapi.sniff_contract(filename, raw) == openapi.CONTRACT_SWAGGER
        try:
            found = openapi.analyze_swagger(raw) if swagger else openapi.analyze(raw)
        except openapi.OpenApiError as exc:
            raise ContractError("contract_version_malformed", exc.code) from None
        return FileAnalysis(
            format=fmt,
            extension=extension,
            spec="swagger" if swagger else FORMAT_OPENAPI,
            version=found.openapi,
            title=found.title,
            declared_version=found.declared_version,
            operations=found.operation_count,
        )
    inspected = graphql.inspect_contract(filename, raw)
    if inspected is None or inspected.status != "supported":
        raise ContractError("contract_version_malformed", inspected.error if inspected else "")
    return FileAnalysis(format=fmt, extension=extension, spec=FORMAT_GRAPHQL)


def suggest_version(contract: Contract | None, analysis: FileAnalysis) -> str:
    """Le nom de version proposé, règle de l'espace Contrats : la majeure de la version
    déclarée (`info.version` 4.0.0 → `v4`) ; à défaut, `v1` puis la suivante libre."""
    if analysis.declared_version.strip():
        return openapi.proposed_version_name(analysis.declared_version)
    taken = {v.name for v in contract.versions} if contract else set()
    rank = 1
    while f"v{rank}" in taken:
        rank += 1
    return f"v{rank}"


# --- Lecture et contrôles -----------------------------------------------------------------


def _version_problems(
    root: Path, contract: Contract, path: str, rank: int, version: ContractVersion
) -> list[Problem]:
    def problem(code: str, detail: str = version.name) -> Problem:
        return Problem(path, code, detail, index=rank, field=f"versions[{rank}]")

    if not is_valid_version_name(version.name):
        return [problem("contract_version_name_invalid")]
    if not version.deposited or version.source or version.path:
        return [problem("contract_version_origin_invalid")]
    if not _well_placed(contract.format, version):
        return [problem("contract_version_file_invalid", version.file)]
    target = root / version_path(contract, version)
    if not target.is_file():
        return [problem("contract_version_file_missing")]
    if detect_format(version.file, target.read_bytes()) != contract.format:
        return [problem("contract_version_format_mismatch")]
    return []


def check_contract(root: Path, contract: Contract, path: str = "") -> list[Problem]:
    """Les problèmes d'un contrat d'import (clé, nom, format, versions), chacun avec la
    clé en cause ; une clé en double se voit dans `read_contracts`."""
    path = path or manifest_path(contract.key)
    problems: list[Problem] = []
    if not is_valid_key(contract.key):
        problems.append(Problem(path, "contract_key_invalid", contract.key))
    if not contract.name.strip():
        problems.append(Problem(path, "contract_name_missing", contract.key))
    if contract.format not in FORMATS:
        problems.append(Problem(path, "import_contract_format_unknown", contract.format))
        return problems
    seen: set[str] = set()
    for rank, version in enumerate(contract.versions):
        if version.name in seen:
            problems.append(
                Problem(path, "contract_version_duplicate", version.name, rank, f"versions[{rank}]")
            )
            continue
        seen.add(version.name)
        problems.extend(_version_problems(root, contract, path, rank, version))
    return problems


@dataclass
class ContractsRead:
    """Les contrats d'import lus : par clé, leur manifeste et les problèmes."""

    contracts: list[Contract] = field(default_factory=list)
    paths: dict[str, str] = field(default_factory=dict)
    problems: list[Problem] = field(default_factory=list)


def contract_manifests(root: Path) -> list[str]:
    """Les manifestes des contrats d'import (chemins relatifs), triés."""
    base = root / IMPORT_CONTRACTS_DIR
    if not base.is_dir():
        return []
    return sorted(
        f"{IMPORT_CONTRACTS_DIR}/{d.name}/{MANIFEST_NAME}"
        for d in base.iterdir()
        if d.is_dir() and (d / MANIFEST_NAME).is_file()
    )


def read_contracts(root: Path) -> ContractsRead:
    """Lit les contrats d'import et les contrôle ; un manifeste illisible est signalé,
    les autres restent lus."""
    out = ContractsRead()
    for path in contract_manifests(root):
        try:
            contract = parse_contract((root / path).read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError) as exc:
            out.problems.append(Problem(path, "contract_unreadable", str(exc)))
            continue
        except ContractError as exc:
            out.problems.append(Problem(path, exc.code, exc.detail))
            continue
        out.problems.extend(check_contract(root, contract, path))
        if contract.key in out.paths:
            out.problems.append(Problem(path, "contract_key_duplicate", contract.key))
            continue
        if is_valid_key(contract.key) and path != manifest_path(contract.key):
            out.problems.append(Problem(path, "contract_dir_mismatch", contract.key))
        out.contracts.append(contract)
        out.paths[contract.key] = path
    out.contracts.sort(key=lambda c: c.key)
    return out


def read_contract(root: Path, key: str) -> Contract | None:
    target = root / manifest_path(key)
    if not is_valid_key(key) or not target.is_file():
        return None
    return parse_contract(target.read_text(encoding="utf-8"))


def require_contract(root: Path, key: str) -> Contract:
    contract = read_contract(root, key)
    if contract is None:
        raise ContractError("import_contract_not_found", key)
    return contract


# --- Les imports qui utilisent un contrat -------------------------------------------------


@dataclass(frozen=True)
class ContractUse:
    """Un import qui cite un contrat : sa cible (`referentiel`, `cartographie`), ce qui
    le porte (le nom du référentiel, le slug du type), son slug et son libellé."""

    target: str
    owner: str
    slug: str
    label: str

    def payload(self) -> dict[str, str]:
        return {"target": self.target, "owner": self.owner, "slug": self.slug, "label": self.label}


def import_folders(root: Path) -> list[tuple[str, str, str]]:
    """Les dossiers d'imports de l'espace : (cible, propriétaire, dossier). Ceux des
    référentiels (`referentiels/<nom>/imports/`) et des types de la cartographie
    (`cartographie/imports/<slug du type>/`)."""
    # Import local : la cible « cartographie » tire tout le service de la cartographie.
    from ossie_studio.cartographie.import_target import IMPORTS_DIR as CARTO_IMPORTS_DIR

    out = [(REFERENTIEL, name, referentiel_imports_dir(name)) for name in list_referentiels(root)]
    base = root / CARTO_IMPORTS_DIR
    if base.is_dir():
        out += [
            (CARTOGRAPHIE, d.name, f"{CARTO_IMPORTS_DIR}/{d.name}")
            for d in sorted(base.iterdir())
            if d.is_dir() and is_valid_slug(d.name)
        ]
    return out


def contract_uses(root: Path) -> dict[str, list[ContractUse]]:
    """Les imports qui citent chaque contrat (par clé), lus dans les déclarations
    (`contract`) ; une déclaration illisible est passée."""
    out: dict[str, list[ContractUse]] = {}
    for target, owner, folder in import_folders(root):
        directory = root / folder
        if not directory.is_dir():
            continue
        for file in sorted(directory.glob("*.yaml")):
            slug = file.stem
            if not is_valid_slug(slug):
                continue  # `<slug>.provenance.yaml`, fichier étranger
            try:
                decl = parse_declaration(slug, file.read_text(encoding="utf-8"))
            except (ImportsError, OSError, UnicodeDecodeError):
                continue
            if decl.contract:
                use = ContractUse(target, owner, slug, decl.label.strip() or slug)
                out.setdefault(decl.contract, []).append(use)
    return out


class ContractInUse(ContractError):
    """Suppression refusée : des imports utilisent le contrat."""

    def __init__(self, key: str, uses: list[ContractUse]) -> None:
        super().__init__("import_contract_in_use", key)
        self.uses = uses


# --- Écritures (déterministes, dans la copie de travail du brouillon) ---------------------


def _write(root: Path, rel: str, content: str | bytes) -> None:
    # Règle de sécurité (ticket bed6872e) : jamais d'écriture à travers un lien symbolique.
    target = plain_path(root, root / rel)
    target.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        target.write_bytes(content)
    else:
        target.write_text(content, encoding="utf-8")


def create_contract(
    root: Path, key: str, name: str, version: str, filename: str, raw: bytes
) -> Contract:
    """Crée un contrat d'import avec sa première version, le fichier déposé ; son
    format est celui du fichier. Tout est vérifié avant d'écrire : fichier reconnu et
    bien formé, clé valide et libre, nom, nom de version."""
    analysis = analyze_file(filename, raw)
    contract = Contract(key=key, name=name, format=analysis.format)
    problems = check_contract(root, contract)
    if problems:
        raise ContractError(problems[0].code, problems[0].detail)
    if (root / contract_dir(key)).exists():
        raise ContractError("contract_key_duplicate", key)
    if not is_valid_version_name(version):
        raise ContractError("contract_version_name_invalid", version)
    stored = ContractVersion(name=version, file=version_file(version, analysis.extension))
    created = replace(contract, versions=(stored,))
    _write(root, version_path(created, stored), raw)
    _write(root, manifest_path(key), dump_contract(created))
    return created


def deposit_version(
    root: Path, key: str, name: str, filename: str, raw: bytes, *, replace_existing: bool
) -> tuple[Contract, bool]:
    """Dépose un fichier comme version `name` du contrat (remplacement d'une version
    existante : `replace_existing`). Rend le contrat écrit et vrai si la version
    existait. Lève ContractError : contrat introuvable, nom invalide, version déjà là
    sans remplacement demandé, fichier non reconnu, mal formé, ou d'un autre format."""
    contract = require_contract(root, key)
    if not is_valid_version_name(name):
        raise ContractError("contract_version_name_invalid", name)
    analysis = analyze_file(filename, raw)
    if analysis.format != contract.format:
        raise ContractError("contract_version_format_mismatch", analysis.format)
    existing = contract.version(name)
    if existing is not None and not replace_existing:
        raise ContractError("contract_version_taken", name)
    version = ContractVersion(name=name, file=version_file(name, analysis.extension))
    if (
        existing is not None
        and existing.file != version.file
        and _well_placed(contract.format, existing)
    ):
        plain_path(root, root / version_path(contract, existing)).unlink(missing_ok=True)
    versions = [version if v.name == name else v for v in contract.versions]
    if existing is None:
        versions.append(version)
    updated = replace(contract, versions=tuple(versions))
    _write(root, version_path(updated, version), raw)
    _write(root, manifest_path(key), dump_contract(updated))
    return updated, existing is not None


def delete_contract(root: Path, key: str) -> None:
    """Supprime le répertoire du contrat. Refusé (ContractInUse, avec les imports en
    cause) si un import l'utilise."""
    contract = require_contract(root, key)
    uses = contract_uses(root).get(contract.key, [])
    if uses:
        raise ContractInUse(contract.key, uses)
    # Règle de sécurité (ticket bed6872e) : un dossier lié n'est jamais vidé.
    shutil.rmtree(plain_path(root, root / contract_dir(key)))
