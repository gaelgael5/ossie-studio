"""Le droit qu'il faut pour écrire un fichier de l'espace : celui de l'écran qui l'écrit.

Sert à la restauration d'une sauvegarde du brouillon (Gael, 2 décembre 2026) : si
l'archive touche un domaine où la personne n'a pas le droit d'écrire, la restauration
est refusée. Les domaines sont les dossiers de premier niveau du dépôt ; les sources
mêlent trois écrans (déclaration, collecte, curation).

Un référentiel **interne** demande en plus `referentiels:internal_write` : cela dépend
du contenu du modèle, que l'appelant lit (`referentiel_name` lui donne le référentiel
d'un chemin).
"""

from __future__ import annotations

REFERENTIEL_INTERNAL_WRITE = "referentiels:internal_write"

# Le dossier de premier niveau → la capacité de l'écran qui l'écrit.
_BY_DOMAIN: dict[str, str] = {
    "cartographie": "cartographie:write",
    "referentiels": "referentiels:write",
    "governance": "governance:write",
    "contrats": "contrats:write",
    # Les modèles (page « Modèles ») sont écrits par la curation.
    "domaines": "curation:write",
}

_SOURCE_DECLARE = "sources:declare"
_SOURCE_COLLECT = "sources:collect"
_CURATION = "curation:write"

# Toutes les capacités que `write_capability` peut demander.
WRITE_CAPABILITIES: frozenset[str] = frozenset(
    {*_BY_DOMAIN.values(), _SOURCE_DECLARE, _SOURCE_COLLECT, _CURATION}
)

_EXTEND_SUFFIX = ".extend.yaml"


def write_capability(path: str) -> str | None:
    """La capacité qu'il faut pour écrire `path` (chemin depuis la racine du dépôt) ;
    None : aucun écran n'écrit ce chemin."""
    top, _, rest = path.partition("/")
    if top != "sources":
        return _BY_DOMAIN.get(top) if rest else None
    source, _, inner = rest.partition("/")
    if not source or not inner:
        return None
    if inner == "manifest.yaml":
        return _SOURCE_DECLARE
    # Assets retenus et enrichissements des schémas bruts : la curation.
    if inner.startswith("assets/") or inner.endswith(_EXTEND_SUFFIX):
        return _CURATION
    # Ce que la collecte descend (schémas bruts, documents, vues de module…).
    return _SOURCE_COLLECT


def referentiel_name(path: str) -> str | None:
    """Le référentiel d'un chemin `referentiels/<nom>/…`, sinon None."""
    top, _, rest = path.partition("/")
    name, sep, inner = rest.partition("/")
    return name if top == "referentiels" and name and sep and inner else None
