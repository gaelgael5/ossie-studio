"""Ce que la page Historique montre à une personne (ticket F5).

Décision de Gael du 27/12/2026 : l'historique suit les droits des modules. `audit:read`
n'est pas un droit de contrôle qui voit tous les noms : un événement qui porte sur un objet
que la personne ne peut pas voir par l'écran de son module est caché en entier, sans nom
de remplacement (un événement sans nom dirait encore qu'un objet caché existe).

- un référentiel (commits publiés, lignes d'import en base) : `referentiels:read`, plus,
  pour un référentiel à usage interne, la règle du ticket 46a4c5cb reprise par F2
  (`referentiels:internal_read`, lue par `is_internal`). Un référentiel qui n'est plus
  publié ne dit plus s'il était interne : il n'est montré qu'avec le droit interne ;
- un objet de la cartographie : « voir » sur son type (`KindRights.allows`) ;
- une ligne d'import en base : la lecture de son espace (`spaces:read`), puis le droit du
  module de l'écran d'import (`referentiels:read` et la règle interne ;
  `cartographie:read`). Une ligne dont la branche a disparu n'a plus d'espace : cachée.

Un administrateur voit tout, comme avant. Le filtre est appliqué avant la mise en pages
(en SQL pour les lignes en base) : une page n'est jamais raccourcie par des lignes cachées.
Les événements de gouvernance, les autres objets de la cartographie (types, modèles,
processus) et les autres lignes en base ne changent pas.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from pathlib import Path

import asyncpg

from ossie_studio.referentiels.repo import is_internal, list_referentiels

SPACES_READ = "spaces:read"
REFERENTIELS_READ = "referentiels:read"
INTERNAL_READ = "referentiels:internal_read"
CARTOGRAPHIE_READ = "cartographie:read"
REFERENTIEL_IMPORT = "referentiel_import"
CARTO_IMPORT = "carto_import"


def shown_referentiels(root: Path) -> set[str]:
    """Les référentiels publiés qu'une personne sans `referentiels:internal_read` peut
    voir : présents et pas à usage interne."""
    return {name for name in list_referentiels(root) if not is_internal(root, name)}


@dataclass
class ImportScope:
    """Les lignes d'import en base qu'une personne (pas administratrice) peut voir.

    - `carto_spaces` : espaces dont toutes les lignes `carto_import` sont visibles ;
    - `referentiel_spaces` : espaces dont toutes les lignes `referentiel_import` le sont ;
    - `referentiels` : `<espace>/<référentiel>` visibles dans les autres espaces lus."""

    carto_spaces: list[uuid.UUID] = field(default_factory=list)
    referentiel_spaces: list[uuid.UUID] = field(default_factory=list)
    referentiels: list[str] = field(default_factory=list)


async def db_spaces_with_referentiel_imports(conn: asyncpg.Connection) -> set[uuid.UUID]:
    """Les espaces qui ont au moins une ligne d'import de référentiel au journal."""
    rows = await conn.fetch(
        "SELECT DISTINCT b.space_id FROM audit_log a"
        " JOIN space_branches b ON b.id::text = split_part(a.object_id, '/', 1)"
        " WHERE a.object_type = $1",
        REFERENTIEL_IMPORT,
    )
    return {row["space_id"] for row in rows}
