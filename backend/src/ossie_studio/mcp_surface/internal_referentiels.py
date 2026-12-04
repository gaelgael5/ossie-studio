"""Garde des référentiels à usage interne sur la surface MCP (ticket a1a25b99, suite de
46a4c5cb).

Un référentiel marqué `x-interne: true` dans son modèle est réservé à l'application. Gael :
« quand le paramètre est à usage interne, les droits pour le voir sont à usage restreint et
pour le modifier encore plus ». L'écran, les imports et l'API de lecture publiée le gardent
déjà (`referentiels:internal_read` pour le voir, `referentiels:internal_write` pour le
modifier) ; la surface MCP le fait ici, avec le même comportement que l'API publiée :

- **Lire** (`list_documents`, `read_document`, `read_schema`) : un agent ne voit pas un
  référentiel interne — absent des listes, introuvable en lecture (on ne révèle pas son
  existence).
- **Écrire** (`write_documents`, `patch_document`) : refusé, que l'écriture vise un
  référentiel déjà interne ou qu'elle le rende interne (`x-interne: true` dans le modèle).

**Aucun appelant MCP n'y a accès aujourd'hui** — clé d'API, connexion OAuth d'agent ou
compagnon : les profils agents n'ont pas d'équivalent de `internal_read` /
`internal_write`, et la personne derrière une connexion OAuth n'étend pas ses droits à
l'agent sur ce point. Question laissée à Gael dans le ticket : faut-il qu'un profil agent
puisse recevoir cet accès (primitive dédiée) ? Si oui, c'est `agents_may_see_internal` qui
changera.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ossie_studio.mcp_surface.caller import McpCaller
from ossie_studio.mcp_surface.write_errors import Refusal, jsonpath
from ossie_studio.referentiels.indexed import Files, IndexedReferentiels
from ossie_studio.referentiels.model import INTERNAL_KEYWORD
from ossie_studio.referentiels.repo import is_internal, list_referentiels

REFERENTIEL_TYPES = frozenset({"referentiel_modele", "referentiel_valeur"})
REFERENTIEL_MODEL = "referentiel_modele"
CODE = "referentiel_internal_forbidden"


def agents_may_see_internal(_caller: McpCaller) -> bool:
    """Un appelant MCP peut-il voir ou écrire un référentiel interne ? Jamais, pour
    l'instant (voir l'en-tête du module)."""
    return False


def guarded(doc_type: str) -> bool:
    return doc_type in REFERENTIEL_TYPES


def internal_names(root: Path) -> set[str]:
    """Les référentiels internes de la vue (lecture du seul modèle de chacun)."""
    return {name for name in list_referentiels(root) if is_internal(root, name)}


def internal_names_indexed(files: Files) -> set[str]:
    """Les mêmes, lus dans l'index des documents : la liste par l'index ne relit aucun
    fichier de `referentiels/` (ticket c854ad1e)."""
    refs = IndexedReferentiels(files)
    return {name for name in refs.names() if refs.internal(name)}


def hidden(root: Path, doc_type: str, identity: dict[str, Any]) -> bool:
    """Le document vise-t-il un référentiel interne ?"""
    name = identity.get("referentiel")
    return guarded(doc_type) and isinstance(name, str) and is_internal(root, name)


def makes_internal(doc_type: str, content: Any) -> bool:
    """Le contenu écrit marque-t-il le référentiel « à usage interne » ?"""
    return (
        doc_type == REFERENTIEL_MODEL
        and isinstance(content, dict)
        and content.get(INTERNAL_KEYWORD) is True
    )


def refusal(base: str, doc_type: str, identity: dict[str, Any]) -> Refusal:
    name = identity.get("referentiel", "")
    return Refusal(
        jsonpath(base, "identity"),
        CODE,
        f"Le référentiel « {name} » est à usage interne de l'application : il ne s'écrit "
        "pas par un agent (ni ne se marque interne). Faites la modification à l'écran, avec "
        "le droit « Référentiels — Modifier les référentiels internes ».",
        extra={"document_type": doc_type, "referentiel": name},
    )
