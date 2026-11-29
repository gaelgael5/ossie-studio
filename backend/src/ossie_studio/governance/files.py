"""Les fichiers de `governance/`, lus sur le disque ou dans l'index des documents
(ticket bb279dd6, « Recherche par l'index (5/6) »).

Les lecteurs de la gouvernance (tags, classifications, certifications, règles, profils
de relation, état des règles fournies) lisent par un accès `RepoFiles`
(`ossie_studio/repo_files.py`) : une seule façon de lire, nourrie par les fichiers de la
copie (`DiskFiles`) ou par le texte que l'index garde de chaque fichier de gouvernance
que les listes et l'Explorateur lisent (`index_files`).
"""

from __future__ import annotations

import functools
from typing import Any

from ossie_studio.repo_files import Files, IndexTexts, text_facts

GOVERNANCE_PREFIX = "governance/"
TEXT_FACT = "governance_text"


@functools.cache
def _kept() -> tuple[tuple[str, ...], frozenset[str]]:
    """Ce que les listes et l'Explorateur lisent : les dossiers des objets et des règles,
    l'état des règles fournies, et les retraits de tags et de classifications (que
    l'Explorateur applique, ticket ae14a99b)."""
    from ossie_studio.governance import classification_rules, relation_profiles, repo, tag_rules

    folders = (
        repo.TAGS_DIR,
        repo.CERTIFICATIONS_DIR,
        repo.CLASSIFICATIONS_DIR,
        tag_rules.TAG_RULES_DIR,
        classification_rules.CLASSIFICATION_RULES_DIR,
        relation_profiles.RELATION_PROFILES_DIR,
    )
    states = frozenset(
        {
            tag_rules.BUILTIN_STATE_FILE,
            classification_rules.BUILTIN_STATE_FILE,
            tag_rules.TAG_REMOVALS_FILE,
            classification_rules.CLASSIFICATION_REMOVALS_FILE,
        }
    )
    return tuple(f"{folder}/" for folder in folders), states


def file_facts(path: str, data: bytes) -> dict[str, Any] | None:
    """Le texte d'un fichier de gouvernance que les listes ou l'Explorateur lisent (None
    s'il n'est pas en UTF-8) ; None pour les autres fichiers."""
    if not path.startswith(GOVERNANCE_PREFIX):
        return None
    folders, states = _kept()
    if path not in states and not (path.endswith(".yaml") and path.startswith(folders)):
        return None
    return text_facts(TEXT_FACT, data)


def index_files(files: Files) -> IndexTexts:
    """Les fichiers de gouvernance d'une vue de l'index."""
    return IndexTexts(files, TEXT_FACT)
