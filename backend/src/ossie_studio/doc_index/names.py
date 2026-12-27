"""Le nom des fichiers que le registre des documents ne connaît pas (ticket 24e04c21, epic
« Publication compréhensible »).

Un contrat, un domaine de la cartographie, un domaine de contrats, un contrat d'import ou un
préréglage de nommage a un nom, mais n'est pas un document que l'index décrit. L'index garde
donc ce nom à part (`FACT`), pour que la page Publier le montre (`doc_index/labels.py`) sans
lire le fichier.

Écarté : en faire des types de documents du registre. Cela aurait changé la validation, la
recherche et les réponses des agents, pour un simple affichage.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

import yaml

from ossie_studio.cartographie.domains import DOMAINS_DIR as CARTO_DOMAINS_DIR
from ossie_studio.contrats.domains import is_domain_file
from ossie_studio.contrats.format import is_manifest_file
from ossie_studio.imports.contracts import IMPORT_CONTRACTS_DIR, MANIFEST_NAME
from ossie_studio.parsers.yaml_shape import safe_load
from ossie_studio.repo_files import decoded_text
from ossie_studio.slugs import is_valid_slug
from ossie_studio.sources.naming_presets import preset_slug_of

FACT = "display_name"


@dataclass(frozen=True)
class NamedFile:
    """`kind` : le genre du fichier, que l'écran traduit ; `key` : son champ qui porte le nom."""

    kind: str
    key: str


_CARTO_DOMAIN = re.compile(rf"{CARTO_DOMAINS_DIR}/([^/]+)\.yaml")
_IMPORT_CONTRACT = re.compile(rf"{IMPORT_CONTRACTS_DIR}/[^/]+/{re.escape(MANIFEST_NAME)}")


def _is_carto_domain(path: str) -> bool:
    match = _CARTO_DOMAIN.fullmatch(path)
    return match is not None and is_valid_slug(match[1])


_NAMED: tuple[tuple[Callable[[str], object], NamedFile], ...] = (
    (is_manifest_file, NamedFile("contrat", "nom")),
    (is_domain_file, NamedFile("contrat_domaine", "libelle")),
    (_is_carto_domain, NamedFile("carto_domaine", "libelle")),
    (_IMPORT_CONTRACT.fullmatch, NamedFile("contrat_import", "nom")),
    (preset_slug_of, NamedFile("prereglage_nommage", "label")),
)


def named_file(path: str) -> NamedFile | None:
    """Le genre du fichier et le champ qui porte son nom ; None pour les autres fichiers."""
    return next((named for matches, named in _NAMED if matches(path)), None)


# Ce que lève la lecture d'un YAML écrit à la main : une syntaxe ou une forme refusée, mais
# aussi une valeur que son type ne permet pas (une date impossible, un nombre annoncé qui n'en
# est pas un). Un tel fichier n'a pas de nom ; il ne doit faire échouer ni l'index ni la page.
_UNREADABLE = (
    yaml.YAMLError,
    ValueError,
    LookupError,
    TypeError,
    AttributeError,
    RecursionError,
)


def yaml_mapping(text: str) -> Mapping[str, Any] | None:
    """Le dictionnaire écrit en YAML dans `text` ; None s'il n'y en a pas de lisible."""
    try:
        data = safe_load(text)
    except _UNREADABLE:
        return None
    return data if isinstance(data, Mapping) else None


def file_facts(path: str, data: bytes) -> dict[str, Any] | None:
    """Le nom écrit dans le fichier, sur une ligne ; None s'il n'en a pas, ou si le fichier
    n'est pas de ceux que ce module nomme."""
    named = named_file(path)
    if named is None:
        return None
    try:
        name = (yaml_mapping(decoded_text(data)) or {}).get(named.key)
    except UnicodeDecodeError:
        return None
    shown = " ".join(name.split()) if isinstance(name, str) else ""
    return {FACT: shown} if shown else None
