"""Qui peut faire suivre un renommage de dataset hors du domaine (ticket a35376b9,
corrections décidées par Gael le 05/12/2026).

Le renommage se fait avec le droit d'écrire un domaine (`curation:write`) ; les
citations vivent dans le glossaire et la cartographie, que d'autres droits protègent.
Les réécrire avec le seul droit de la curation contournerait ces droits. D'où :

- une citation dans un périmètre que la personne ne peut pas écrire (`definitions:write`,
  `cartographie:write`, les droits des routes d'écriture de ces modules) refuse tout le
  renommage (`dataset_rename_forbidden`) : rien n'est écrit, on demande à quelqu'un
  qui a les droits ;
- un objet importé verrouillé par son type (ticket 77515264) refuse aussi le renommage
  (`dataset_rename_locked`) : il ne se modifie que par son import ;
- les identifiants (clé de définition, `type/CLÉ`) ne sont montrés qu'à qui peut lire
  le périmètre (`definitions:read`, `cartographie:read`) ; sinon un simple compte.

Ticket F3 (45e2bc79) : pour un objet de cartographie, le droit est celui de la personne **sur
le type de cet objet** (`KindRights.allows`, comme sa fiche) : « modifier » pour le laisser
suivre, « voir » pour le nommer. Sans réglage par type, il se replie sur `cartographie:read`
et `cartographie:write`, comme avant.

Fonctions pures : l'API lit les droits de la personne et le genre de chaque type cité, et
les passe ici.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace

from ossie_studio.authz.kind_rights import UPDATE, VIEW, KindRights, carto_kind
from ossie_studio.domains.citations import Citations
from ossie_studio.domains.manual import Impact

DEFINITION = "definition"
CARTO_OBJECT = "carto_object"
FOLLOWS = "follows"
# Effets bloquants : l'écran les montre à part et ne propose pas de confirmer.
FORBIDDEN = "forbidden"
LOCKED = "locked"

DEFINITIONS_READ = "definitions:read"
DEFINITIONS_WRITE = "definitions:write"
CARTO_READ = "cartographie:read"
CARTO_WRITE = "cartographie:write"


@dataclass(frozen=True)
class CitationRights:
    definitions_read: bool
    definitions_write: bool
    carto_read: bool
    carto_write: bool
    # Droits par type de la personne (ticket F3) et genre de chaque type cité (objet ou
    # relation, `cartographie/rights.py`, `kinds_of`). Sans eux, les deux capacités.
    kinds: KindRights | None = None
    kind_of: Mapping[str, str] = field(default_factory=dict)

    @classmethod
    def of(
        cls, capabilities: set[str] | frozenset[str], kinds: KindRights | None = None
    ) -> CitationRights:
        return cls(
            DEFINITIONS_READ in capabilities,
            DEFINITIONS_WRITE in capabilities,
            CARTO_READ in capabilities,
            CARTO_WRITE in capabilities,
            kinds,
        )

    def with_types(self, kind_of: Mapping[str, str]) -> CitationRights:
        """Les mêmes droits, avec le genre de chaque type cité."""
        return replace(self, kind_of=dict(kind_of))

    def _carto(self, type_slug: str, action: str) -> bool:
        if self.kinds is None:
            return self.carto_read if action == VIEW else self.carto_write
        kind = self.kind_of.get(type_slug) or carto_kind(type_slug, False)
        return self.kinds.allows(kind, action)

    def carto_reads(self, type_slug: str) -> bool:
        """Peut voir les objets de ce type : leur désignation est nommée dans les impacts."""
        return self._carto(type_slug, VIEW)

    def carto_writes(self, type_slug: str) -> bool:
        """Peut modifier les objets de ce type : leur citation suit le renommage."""
        return self._carto(type_slug, UPDATE)


class RenameRefused(Exception):
    """Renommage refusé avant toute écriture ; `impacts` : tout ce qu'il toucherait,
    les citations bloquantes marquées, pour que l'écran les montre."""

    def __init__(self, code: str, impacts: list[Impact], **args: int) -> None:
        super().__init__(code)
        self.code, self.impacts, self.details = code, impacts, args


def _shown(kind: str, items: list[tuple[str, str, bool]]) -> list[Impact]:
    """(nom, effet, lisible) → impacts : le nom si la personne peut le lire, sinon un compte
    par effet, sans les noms."""
    shown = [Impact(kind, name, effect) for name, effect, readable in items if readable]
    counts: dict[str, int] = {}
    for _name, effect, readable in items:
        if not readable:
            counts[effect] = counts.get(effect, 0) + 1
    return [*shown, *(Impact(kind, "", effect, count=n) for effect, n in counts.items())]


def citation_impacts(citations: Citations, rights: CitationRights) -> list[Impact]:
    """Les impacts hors du domaine, tels que la personne peut les voir."""
    definition_effect = FOLLOWS if rights.definitions_write else FORBIDDEN
    definitions = [
        (d.key, definition_effect, rights.definitions_read) for d in citations.definitions
    ]
    objects = [
        (
            c.obj.ref,
            FORBIDDEN if not rights.carto_writes(c.obj.type) else LOCKED if c.locked else FOLLOWS,
            rights.carto_reads(c.obj.type),
        )
        for c in citations.objects
    ]
    # Un lien d'objet vers le dataset (ticket 0318d40d) suit même sur un objet verrouillé :
    # seule son annexe est réécrite. Le droit de modifier le type de l'objet reste exigé.
    linked = {c.obj.ref for c in citations.objects}
    objects += [
        (
            c.ref,
            FOLLOWS if rights.carto_writes(c.type) else FORBIDDEN,
            rights.carto_reads(c.type),
        )
        for c in citations.links
        if c.ref not in linked
    ]
    return [*_shown(DEFINITION, definitions), *_shown(CARTO_OBJECT, objects)]


def check_citations(
    citations: Citations, rights: CitationRights, domain_impacts: list[Impact]
) -> list[Impact]:
    """Les impacts hors du domaine ; lève `RenameRefused` si l'un d'eux bloque. Les
    droits passent avant les verrous : sans droit d'écrire la cartographie, la personne
    n'a pas à apprendre qu'un objet est verrouillé, elle doit passer la main. Un seul objet
    d'un type qu'elle ne peut pas modifier refuse tout le renommage (ticket F3)."""
    outside = citation_impacts(citations, rights)
    every = domain_impacts + outside
    forbidden_definitions = 0 if rights.definitions_write else len(citations.definitions)
    forbidden_objects = sum(1 for c in citations.objects if not rights.carto_writes(c.obj.type))
    forbidden_objects += sum(1 for c in citations.links if not rights.carto_writes(c.type))
    if forbidden_definitions or forbidden_objects:
        raise RenameRefused(
            "dataset_rename_forbidden",
            every,
            definitions=forbidden_definitions,
            carto_objects=forbidden_objects,
        )
    locked = sum(1 for c in citations.objects if c.locked)
    if locked:
        raise RenameRefused("dataset_rename_locked", every, count=locked)
    return outside
