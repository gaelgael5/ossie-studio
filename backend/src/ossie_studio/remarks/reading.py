"""Qui lit l'objet visé par une remarque (décision 2 de Gael, 21/12/2026) : une remarque
suit **exactement** les droits de lecture de l'objet qu'elle vise, droits par type
compris. Un type masqué à quelqu'un : il ne voit ni ne reçoit les remarques de ses
objets ; un référentiel interne, de même.

Aucune règle n'est refaite ici, chacune est celle de l'écran :
- le domaine du fichier : `policy.may_take_part` (droit « Remarques », vue de l'espace,
  lecture du domaine, `authz/paths.read_capabilities`) ;
- un objet de la cartographie (son fichier, son annexe de liens, ses fiches générées) :
  le droit « voir » par type de sa fiche, `cartographie/visibility.CartoVisibility` (une
  relation se voit dès qu'une de ses extrémités est visible) ;
- un référentiel interne : `referentiels:internal_read`, comme la lecture des
  référentiels (`api/referentiels.py`), son caractère interne lu dans le modèle
  (`IndexedReferentiels.internal`, comme la recherche et la surface MCP).

Les objets sont lus dans l'index des documents (cache de Git) de la vue publiée de la
branche de base de l'espace : une remarque vaut pour l'espace (décision 1). Rien n'est lu
quand la décision ne dépend que des capacités (aucun type réglé, référentiel lisible).
Un objet que l'index ne connaît plus (remarque orpheline) est décidé par les types
enregistrés avec la remarque à sa création (`remarks.object_kinds`, décision de Gael du
22/12/2026) : elle reste visible à qui pouvait voir l'objet. Sans type enregistré, elle est
refusée à qui a un type réglé, comme une extrémité pendante à l'écran : refus par défaut
plutôt que passe-droit.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable

import asyncpg

from ossie_studio.api.referentiels import INTERNAL_READ
from ossie_studio.authz.kind_rights import CARTO_OBJECT, VIEW, KindRights, carto_kind
from ossie_studio.authz.paths import referentiel_name
from ossie_studio.cartographie.indexed import IndexedCartographie
from ossie_studio.cartographie.indexed import load as load_indexed_cartographie
from ossie_studio.cartographie.visibility import CartoVisibility, Lookup, space_lookup
from ossie_studio.doc_index import search
from ossie_studio.doc_index.store import ViewKey
from ossie_studio.models import User
from ossie_studio.profiles.kind_rights import load_kind_rights
from ossie_studio.referentiels.indexed import IndexedReferentiels
from ossie_studio.referentiels.repo import REFERENTIELS_DIR
from ossie_studio.remarks.policy import may_take_part
from ossie_studio.remarks.target import object_file_of
from ossie_studio.spaces.branch_service import db_get_base

# Une relation peut avoir une relation pour extrémité : la remontée est bornée comme à
# l'écran (`cartographie/visibility`).
_MAX_DEPTH = 8


class SpaceReading:
    """Ce que la vue publiée de l'espace dit des objets visés, lu une fois et seulement
    quand une décision en dépend. Une instance par espace et par requête."""

    def __init__(self, conn: asyncpg.Connection, space_id: uuid.UUID) -> None:
        self._conn = conn
        self.space_id = space_id
        self._view: ViewKey | None = None
        self._view_read = False
        self._carto: IndexedCartographie | None = None
        self._by_path: dict[str, str] = {}
        self._internal: dict[str, bool] = {}
        self._rights: dict[uuid.UUID, KindRights] = {}
        self._stored: dict[str, list[str] | None] = {}

    async def _published(self) -> ViewKey | None:
        if not self._view_read:
            base = await db_get_base(self._conn, self.space_id)
            self._view = ViewKey(self.space_id, base.id) if base is not None else None
            self._view_read = True
        return self._view

    async def _cartographie(self) -> IndexedCartographie:
        if self._carto is None:
            view = await self._published()
            self._carto = (
                await load_indexed_cartographie(self._conn, view)
                if view is not None
                else IndexedCartographie(search.Snapshot())
            )
            self._by_path = {obj.path: ref for ref, obj in self._carto.objects.items()}
        return self._carto

    async def _is_internal(self, name: str) -> bool:
        if name not in self._internal:
            view = await self._published()
            snap = (
                await search.snapshot(
                    self._conn, view, (), facts_prefix=f"{REFERENTIELS_DIR}/{name}/"
                )
                if view is not None
                else search.Snapshot()
            )
            self._internal[name] = IndexedReferentiels(snap.files).internal(name)
        return self._internal[name]

    async def kind_rights(self, user: User) -> KindRights:
        if user.id not in self._rights:
            self._rights[user.id] = await load_kind_rights(self._conn, user, self.space_id)
        return self._rights[user.id]

    async def sees(self, user: User, capabilities: Iterable[str], path: str) -> bool:
        """La personne, qui tient ces capacités sur l'espace, lit-elle l'objet de `path`
        (et donc ses remarques) ? Voir l'en-tête du module."""
        held = set(capabilities)
        if not may_take_part(held, path):
            return False
        name = referentiel_name(path)
        if name is not None and INTERNAL_READ not in held and await self._is_internal(name):
            return False
        object_file = object_file_of(path)
        if object_file is None:
            return True
        rights = await self.kind_rights(user)
        # Sans réglage par type d'objet, « voir » suit la lecture de la cartographie, déjà
        # exigée par le domaine : rien à lire.
        if not rights.restricts(CARTO_OBJECT):
            return True
        carto = await self._cartographie()
        ref = self._by_path.get(object_file)
        if ref is not None:
            return CartoVisibility(rights, space_lookup(carto)).ref(ref)
        # L'objet n'est plus dans le contenu publié (remarque orpheline) : les types
        # enregistrés avec la remarque décident (décision de Gael, 22/12/2026). Aucun
        # type enregistré : refus par défaut.
        kinds = await self._stored_kinds(path)
        return kinds is not None and any(rights.allows(kind, VIEW) for kind in kinds)

    async def kinds(self, path: str) -> list[str] | None:
        """Les types d'objet dont le droit « voir » montre l'objet de `path`, lus dans le
        contenu publié : le sien pour un objet, ceux des objets au bout d'une relation
        (elle se voit dès qu'une extrémité est visible). None hors de la cartographie
        ou si l'objet n'est pas trouvé. Enregistrés avec la remarque à sa création."""
        object_file = object_file_of(path)
        if object_file is None:
            return None
        carto = await self._cartographie()
        ref = self._by_path.get(object_file)
        if ref is None:
            return None
        found: set[str] = set()
        _leaf_kinds(space_lookup(carto), ref, 0, frozenset(), found)
        return sorted(found)

    async def _stored_kinds(self, path: str) -> list[str] | None:
        """Les types enregistrés avec la remarque la plus récente de `path` qui en porte."""
        if path not in self._stored:
            self._stored[path] = await self._conn.fetchval(
                "SELECT object_kinds FROM remarks WHERE space_id = $1 AND path = $2 "
                "AND object_kinds IS NOT NULL ORDER BY created_at DESC LIMIT 1",
                self.space_id,
                path,
            )
        return self._stored[path]


def _leaf_kinds(
    lookup: Lookup, value: str | None, depth: int, seen: frozenset[str], found: set[str]
) -> None:
    """Les types des objets (pas des relations) que `value` désigne ou au bout duquel il
    mène, comme `CartoVisibility` les remonte."""
    item = lookup(value)
    if item is None or value is None or value in seen or depth > _MAX_DEPTH:
        return
    if not item.is_relation:
        found.add(carto_kind(item.type, False))
        return
    for end in (item.source, item.target):
        _leaf_kinds(lookup, end, depth + 1, seen | {value}, found)


async def db_users(conn: asyncpg.Connection, ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, User]:
    """Les comptes de ces identifiants (pour relire leurs droits par type)."""
    rows = await conn.fetch("SELECT * FROM users WHERE id = ANY($1::uuid[])", list(ids))
    return {row["id"]: User.from_row(row) for row in rows}
