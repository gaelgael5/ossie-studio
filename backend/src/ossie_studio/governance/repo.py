"""Gouvernance d'un espace, dans son dépôt Git (par branche).

Décision (feature « Gouvernance dans le Git de l'espace ») : le travail vit dans
Git ; la gouvernance aussi. **Un fichier par objet**, pour que deux personnes qui
touchent deux tags différents ne se gênent pas à la fusion, et que le lien
« objet de gouvernance → assets qui l'utilisent » soit précis :

    governance/tags/<id du tag>.yaml          (l'id porte la hiérarchie « / »)
    governance/certifications/<id>.yaml
    governance/classifications/<id du schéma>.yaml   (niveaux dedans)

Format : celui de l'export/import YAML existant (yaml_io). Ce module ne fait
que des lectures et écritures de fichiers sous une racine donnée : il s'utilise
dans les `read_fn` / `write_fn` du brouillon. Les contraintes que garantissait
PostgreSQL (unicités) sont devenues des règles de validation."""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from ossie_studio.governance.tags import is_valid_tag_id
from ossie_studio.repo_files import DiskFiles, RepoFiles
from ossie_studio.roundtrip import write_document
from ossie_studio.tree_guard import is_plain_file, plain_path

GOVERNANCE_DIR = "governance"
TAGS_DIR = f"{GOVERNANCE_DIR}/tags"
CERTIFICATIONS_DIR = f"{GOVERNANCE_DIR}/certifications"
CLASSIFICATIONS_DIR = f"{GOVERNANCE_DIR}/classifications"


@dataclass
class Tag:
    id: str
    owner: str = ""
    description: str = ""
    links: dict[str, str] = field(default_factory=dict)
    properties: dict[str, object] = field(default_factory=dict)


@dataclass
class Cert:
    id: str
    name: str
    rank: int
    description: str = ""
    criteria: str = ""
    tag: str = ""
    icon: str = ""
    restricted: bool = False
    slug: str = ""


@dataclass
class Level:
    id: str
    scheme_id: str
    name: str
    label: str = ""
    short_name: str = ""
    rank: int = 0
    description: str = ""
    criteria: str = ""
    color: str = ""
    icon: str = ""
    position: int = 0


@dataclass
class Scheme:
    id: str
    name: str
    description: str = ""
    badge_prefix: str = ""
    multi_value: bool = False
    is_primary: bool = False
    display_order: int = 0
    levels: list[Level] = field(default_factory=list)


def new_id() -> str:
    return str(uuid.uuid4())


def _dump(data: Any) -> str:
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True, default_flow_style=False)


def _load(files: RepoFiles, rel: str) -> dict[str, Any]:
    # Un fichier non UTF-8 lève `UnicodeDecodeError` : ses lecteurs le rattrapent et
    # l'ignorent, comme un YAML faux (ticket cd2326e5) ; la règle « fichier lisible » le
    # nomme. Non rattrapé, il faisait échouer toute la règle de gouvernance.
    data = yaml.safe_load(files.read_text(rel))
    return data if isinstance(data, dict) else {}


# Champs d'un fichier écrit à la main lus avec un type attendu (défaut D4 de la campagne
# du 24/12/2026, cause commune 95c13cb5) : `links: [ … ]` ou `levels: 3` faisaient lever
# les lecteurs, donc la validation de tout l'espace et les écrans de gouvernance. Une
# valeur d'un autre type est lue comme vide, sans réparer le fichier (il se corrige dans
# Git, par son auteur) ; la règle de gouvernance le nomme (`misshapen_fields`).
_TAG_FIELDS: dict[str, type] = {"links": dict, "properties": dict}
_SCHEME_FIELDS: dict[str, type] = {"levels": list}


def _mapping(data: dict[str, Any], key: str) -> dict[Any, Any]:
    value = data.get(key)
    return dict(value) if isinstance(value, dict) else {}


def _sequence(data: dict[str, Any], key: str) -> list[Any]:
    value = data.get(key)
    return list(value) if isinstance(value, list) else []


def misshapen_fields(files: RepoFiles) -> list[tuple[str, str]]:
    """(fichier, champ) des tags et des classifications dont un champ n'a pas le type
    attendu (objet, liste) ; une valeur absente ou vide n'est pas fautive. Les lecteurs
    lisent ces champs comme vides ; la validation les signale ici. Un fichier illisible
    est passé : la règle « fichier lisible » le nomme."""
    out: list[tuple[str, str]] = []
    for directory, expected in ((TAGS_DIR, _TAG_FIELDS), (CLASSIFICATIONS_DIR, _SCHEME_FIELDS)):
        for rel in files.files_in(directory, ".yaml", recursive=True):
            try:
                data = _load(files, rel)
            except (OSError, UnicodeDecodeError, yaml.YAMLError):
                continue
            for key, kind in expected.items():
                value = data.get(key)
                if value is not None and value != "" and not isinstance(value, kind):
                    out.append((rel, key))
    return out


def _write(root: Path, rel: str, data: Any) -> None:
    # Aller-retour (14bb8eb8) : sur un fichier existant, seules les lignes changées.
    # `plain_path` : jamais à travers un lien symbolique du dépôt, dossiers parents
    # compris (tickets 280c9dc9, 15e80eea) — `LinkedPathError`, refus nommé plus haut.
    write_document(plain_path(root, root / rel), data, _dump)


def _remove(root: Path, rel: str) -> bool:
    target = root / rel
    # Un lien n'est pas un fichier de la gouvernance (15e80eea) : ni lu, ni supprimé.
    if not is_plain_file(root, target):
        return False
    target.unlink()
    return True


# --- Tags ----------------------------------------------------------------------


class InvalidGovernanceId(ValueError):
    """Identifiant qui ne peut pas devenir un nom de fichier sûr."""


def tag_path(tag_id: str) -> str:
    # Garde de sécurité : l'id porte la hiérarchie par « / » ; seul un id valide
    # (segments [a-z0-9_-], jamais « .. ») devient un chemin sous governance/tags.
    if not is_valid_tag_id(tag_id):
        raise InvalidGovernanceId(tag_id)
    return f"{TAGS_DIR}/{tag_id}.yaml"


def read_tags(root: Path) -> list[Tag]:
    return tags_from(DiskFiles(root))


def tags_from(files: RepoFiles) -> list[Tag]:
    """Les tags, lus par `files` (la copie de travail ou l'index des documents)."""
    tags: list[Tag] = []
    for rel in files.files_in(TAGS_DIR, ".yaml", recursive=True):
        try:
            data = _load(files, rel)
        except (OSError, UnicodeDecodeError, yaml.YAMLError):
            continue  # signalé par la validation (fichier illisible)
        info = data.get("info") if isinstance(data.get("info"), dict) else {}
        assert isinstance(info, dict)
        tags.append(
            Tag(
                id=str(data.get("id") or rel[len(TAGS_DIR) + 1 : -5]),
                owner=str(info.get("owner", "") or ""),
                description=str(info.get("description", "") or ""),
                links=_mapping(data, "links"),
                properties=_mapping(data, "properties"),
            )
        )
    return sorted(tags, key=lambda t: t.id)


def write_tag(root: Path, tag: Tag) -> None:
    doc: dict[str, Any] = {
        "id": tag.id,
        "info": {"owner": tag.owner, "description": tag.description},
    }
    if tag.links:
        doc["links"] = dict(tag.links)
    if tag.properties:
        doc["properties"] = dict(tag.properties)
    _write(root, tag_path(tag.id), doc)


def delete_tag(root: Path, tag_id: str) -> bool:
    return _remove(root, tag_path(tag_id))


# --- Certifications --------------------------------------------------------------


# Décision de Gael (ticket 3378fc8e) : ni espace ni caractère de contrôle (retour à la ligne,
# caractère nul, DEL…) dans un identifiant de gouvernance devenu nom de fichier — un tel nom
# casse les lectures ligne à ligne des sorties de Git et les affichages. Le code n'en produit
# jamais (slugs, UUID) ; un fichier écrit à la main fautif est signalé et écarté par les
# lecteurs (`path_or_none`, règle `governance_id_invalid`), le reste de l'espace fonctionne.
_UNSAFE_CHARS = re.compile(r"[\s\x00-\x1f\x7f-\x9f]")


def _safe_name(value: str) -> str:
    if (
        not value
        or "/" in value
        or "\\" in value
        or value.startswith(".")
        or _UNSAFE_CHARS.search(value)
    ):
        raise InvalidGovernanceId(value)
    return value


def path_or_none(path_of: Callable[[str], str], value: str) -> str | None:
    """Le chemin d'un identifiant LU dans un fichier, ou None s'il n'en peut pas faire un
    (ticket a1f86c01). À la lecture, un identifiant écrit à la main (`a/b`) est le défaut
    d'UN fichier : il est signalé et écarté, plutôt que de faire échouer la validation et
    les listes de tout l'espace. À l'écriture, `cert_path` et `scheme_path` refusent."""
    try:
        return path_of(value)
    except InvalidGovernanceId:
        return None


def cert_path(cert_id: str) -> str:
    return f"{CERTIFICATIONS_DIR}/{_safe_name(cert_id)}.yaml"


def read_certs(root: Path) -> list[Cert]:
    return certs_from(DiskFiles(root))


def certs_from(files: RepoFiles) -> list[Cert]:
    certs: list[Cert] = []
    for rel in files.files_in(CERTIFICATIONS_DIR, ".yaml", recursive=True):
        try:
            data = _load(files, rel)
        except (OSError, UnicodeDecodeError, yaml.YAMLError):
            continue
        rank = data.get("rank", 1)
        certs.append(
            Cert(
                id=str(data.get("id") or PurePosixPath(rel).stem),
                name=str(data.get("name", "") or ""),
                rank=rank if isinstance(rank, int) and not isinstance(rank, bool) else 1,
                description=str(data.get("description", "") or ""),
                criteria=str(data.get("criteria", "") or ""),
                tag=str(data.get("tag", "") or ""),
                icon=str(data.get("icon", "") or ""),
                restricted=bool(data.get("restricted", False)),
                slug=str(data.get("slug", "") or ""),
            )
        )
    return sorted(certs, key=lambda c: (c.rank, c.name))


def write_cert(root: Path, cert: Cert) -> None:
    _write(root, cert_path(cert.id), asdict(cert))


def delete_cert(root: Path, cert_id: str) -> bool:
    return _remove(root, cert_path(cert_id))


# --- Classifications ---------------------------------------------------------------


def scheme_path(scheme_id: str) -> str:
    return f"{CLASSIFICATIONS_DIR}/{_safe_name(scheme_id)}.yaml"


def _level(scheme_id: str, item: dict[str, Any], position: int) -> Level:
    rank = item.get("rank", 0)
    return Level(
        id=str(item.get("id") or new_id()),
        scheme_id=scheme_id,
        name=str(item.get("name", "") or ""),
        label=str(item.get("label", "") or item.get("name", "") or ""),
        short_name=str(item.get("short_name", "") or ""),
        rank=rank if isinstance(rank, int) and not isinstance(rank, bool) else 0,
        description=str(item.get("description", "") or ""),
        criteria=str(item.get("criteria", "") or ""),
        color=str(item.get("color", "") or ""),
        icon=str(item.get("icon", "") or ""),
        position=position,
    )


def read_schemes(root: Path) -> list[Scheme]:
    return schemes_from(DiskFiles(root))


def schemes_from(files: RepoFiles) -> list[Scheme]:
    schemes: list[Scheme] = []
    for rel in files.files_in(CLASSIFICATIONS_DIR, ".yaml", recursive=True):
        try:
            data = _load(files, rel)
        except (OSError, UnicodeDecodeError, yaml.YAMLError):
            continue
        scheme_id = str(data.get("id") or PurePosixPath(rel).stem)
        order = data.get("display_order", 0)
        schemes.append(
            Scheme(
                id=scheme_id,
                name=str(data.get("name", "") or ""),
                description=str(data.get("description", "") or ""),
                badge_prefix=str(data.get("badge_prefix", "") or ""),
                multi_value=bool(data.get("multi_value", False)),
                is_primary=bool(data.get("is_primary", False)),
                display_order=order if isinstance(order, int) else 0,
                levels=[
                    _level(scheme_id, item, i)
                    for i, item in enumerate(_sequence(data, "levels"))
                    if isinstance(item, dict)
                ],
            )
        )
    return sorted(schemes, key=lambda s: (s.display_order, s.name))


def write_scheme(root: Path, scheme: Scheme) -> None:
    doc = {
        "id": scheme.id,
        "name": scheme.name,
        "description": scheme.description,
        "badge_prefix": scheme.badge_prefix,
        "multi_value": scheme.multi_value,
        "is_primary": scheme.is_primary,
        "display_order": scheme.display_order,
        "levels": [
            {k: v for k, v in asdict(lv).items() if k not in ("scheme_id", "position")}
            for lv in scheme.levels
        ],
    }
    _write(root, scheme_path(scheme.id), doc)


def delete_scheme(root: Path, scheme_id: str) -> bool:
    return _remove(root, scheme_path(scheme_id))
