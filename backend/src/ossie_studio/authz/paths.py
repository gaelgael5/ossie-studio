"""Le droit qu'il faut pour écrire un fichier de l'espace : celui de l'écran qui l'écrit.

Sert à la restauration d'une sauvegarde du brouillon (Gael, 2 décembre 2026) : si
l'archive touche un domaine où la personne n'a pas le droit d'écrire, la restauration
est refusée. Les domaines sont les dossiers de premier niveau du dépôt ; les sources
mêlent trois écrans (déclaration, collecte, curation).

Un référentiel **interne** demande en plus `referentiels:internal_write` : cela dépend
du contenu du modèle, que l'appelant lit (`referentiel_name` lui donne le référentiel
d'un chemin).

Un chemin peut accepter plusieurs capacités, **une seule suffit** : les contrats
d'import (ticket 7b164d3f) sont écrits par l'onglet Imports d'un référentiel comme par
celui d'un type de la cartographie, et par la page « Connecteurs Imports » (menu Réglages),
qui suit la capacité qui protège les imports (référentiels ou cartographie, en
modification).
"""

from __future__ import annotations

from ossie_studio.authz.catalog import ALL_CAPABILITIES
from ossie_studio.imports.contracts import IMPORT_CONTRACTS_DIR

REFERENTIEL_INTERNAL_WRITE = "referentiels:internal_write"

# Le dossier de premier niveau → la capacité de l'écran qui l'écrit.
_BY_DOMAIN: dict[str, str] = {
    "cartographie": "cartographie:write",
    "referentiels": "referentiels:write",
    "governance": "governance:write",
    "contrats": "contrats:write",
    # Le glossaire métier (section « Définitions », ticket 2b3be079).
    "definitions": "definitions:write",
    # L'espace Documentation (enabler e51e0eab) : `documentation/<chemin>/<slug>.md`.
    "documentation": "documentation:write",
    # Les thèmes (enabler c652580c) : `themes/<slug>/manifest.yaml` et ses documents locaux.
    "themes": "themes:write",
    # Les modèles (page « Modèles ») sont écrits par la curation.
    "domaines": "curation:write",
}

_SOURCE_DECLARE = "sources:declare"
_SOURCE_COLLECT = "sources:collect"
_CURATION = "curation:write"
_SETTINGS_WRITE = "settings:write"
# Contrats d'import : la capacité qui protège les imports, au choix.
IMPORTS_WRITE: tuple[str, ...] = ("referentiels:write", "cartographie:write")

# Toutes les capacités que `write_capabilities` peut demander.
WRITE_CAPABILITIES: frozenset[str] = frozenset(
    {
        *_BY_DOMAIN.values(),
        *IMPORTS_WRITE,
        _SOURCE_DECLARE,
        _SOURCE_COLLECT,
        _CURATION,
        _SETTINGS_WRITE,
    }
)

_EXTEND_SUFFIX = ".extend.yaml"

# Le modèle des définitions (ticket 9e8b6b9c) et la liste des cultures gérées, rangée à
# côté : Gael, 15/12/2026, modifier le modèle demande le droit des types de la
# cartographie. Sans cette règle, une sauvegarde restaurée par qui a `definitions:write`
# réécrirait le modèle que l'écran lui refuse.
_DEFINITIONS_MODEL = "definitions/_modele/"
# Les vues des contrats (ticket 9cfc2116) : la section des Réglages qui les écrit est
# réservée aux administrateurs. Sans cette règle, une sauvegarde restaurée par qui a
# `contrats:write` réécrirait le catalogue ; `settings:write` est le droit des réglages
# que les administrateurs tiennent.
_CONTRACT_VIEWS = "contrats/_reglages/"


def write_capabilities(path: str) -> tuple[str, ...]:
    """Les capacités dont **une** suffit pour écrire `path` (chemin depuis la racine du
    dépôt) ; vide : aucun écran n'écrit ce chemin."""
    prefix = f"{IMPORT_CONTRACTS_DIR}/"
    if path.startswith(prefix):
        return IMPORTS_WRITE if path != prefix else ()
    if path.startswith(_DEFINITIONS_MODEL):
        return ("cartographie:write",) if path != _DEFINITIONS_MODEL else ()
    if path.startswith(_CONTRACT_VIEWS):
        return (_SETTINGS_WRITE,) if path != _CONTRACT_VIEWS else ()
    top, _, rest = path.partition("/")
    if top != "sources":
        capability = _BY_DOMAIN.get(top) if rest else None
        return (capability,) if capability else ()
    source, _, inner = rest.partition("/")
    if not source or not inner:
        return ()
    if inner == "manifest.yaml":
        return (_SOURCE_DECLARE,)
    # Assets retenus et enrichissements des schémas bruts : la curation.
    if inner.startswith("assets/") or inner.endswith(_EXTEND_SUFFIX):
        return (_CURATION,)
    # Ce que la collecte descend (schémas bruts, documents, vues de module…).
    return (_SOURCE_COLLECT,)


def referentiel_name(path: str) -> str | None:
    """Le référentiel d'un chemin `referentiels/<nom>/…`, sinon None."""
    top, _, rest = path.partition("/")
    name, sep, inner = rest.partition("/")
    return name if top == "referentiels" and name and sep and inner else None


def read_capabilities(path: str) -> tuple[str, ...]:
    """Les capacités dont **une** suffit pour voir `path` : la lecture du domaine de chaque
    capacité qui l'écrit (`cartographie:write` → `cartographie:read`, `sources:collect` →
    `sources:read`). Vide : aucun écran n'écrit ce chemin, la lecture de l'espace suffit.
    Ne tient compte ni des droits par genre ni des référentiels internes : le contenu du
    modèle n'est pas lu ici."""
    found: list[str] = []
    for capability in write_capabilities(path):
        read = f"{capability.partition(':')[0]}:read"
        if read in ALL_CAPABILITIES and read not in found:
            found.append(read)
    return tuple(found)
