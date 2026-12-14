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

Fonctions pures : l'API lit les capacités de la personne et les passe ici.
"""

from __future__ import annotations

from dataclasses import dataclass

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

    @classmethod
    def of(cls, capabilities: set[str] | frozenset[str]) -> CitationRights:
        return cls(
            DEFINITIONS_READ in capabilities,
            DEFINITIONS_WRITE in capabilities,
            CARTO_READ in capabilities,
            CARTO_WRITE in capabilities,
        )


class RenameRefused(Exception):
    """Renommage refusé avant toute écriture ; `impacts` : tout ce qu'il toucherait,
    les citations bloquantes marquées, pour que l'écran les montre."""

    def __init__(self, code: str, impacts: list[Impact], **args: int) -> None:
        super().__init__(code)
        self.code, self.impacts, self.details = code, impacts, args


def _shown(kind: str, items: list[tuple[str, str]], readable: bool) -> list[Impact]:
    """(nom, effet) → impacts ; illisible : un compte par effet, sans les noms."""
    if readable:
        return [Impact(kind, name, effect) for name, effect in items]
    counts: dict[str, int] = {}
    for _name, effect in items:
        counts[effect] = counts.get(effect, 0) + 1
    return [Impact(kind, "", effect, count=n) for effect, n in counts.items()]


def citation_impacts(citations: Citations, rights: CitationRights) -> list[Impact]:
    """Les impacts hors du domaine, tels que la personne peut les voir."""
    definition_effect = FOLLOWS if rights.definitions_write else FORBIDDEN
    definitions = [(d.key, definition_effect) for d in citations.definitions]
    objects = [
        (c.obj.ref, FORBIDDEN if not rights.carto_write else LOCKED if c.locked else FOLLOWS)
        for c in citations.objects
    ]
    # Un lien d'objet vers le dataset (ticket 0318d40d) suit même sur un objet verrouillé :
    # seule son annexe est réécrite. Le droit d'écrire la cartographie reste exigé.
    linked = {c.obj.ref for c in citations.objects}
    objects += [
        (c.ref, FOLLOWS if rights.carto_write else FORBIDDEN)
        for c in citations.links
        if c.ref not in linked
    ]
    return [
        *_shown(DEFINITION, definitions, rights.definitions_read),
        *_shown(CARTO_OBJECT, objects, rights.carto_read),
    ]


def check_citations(
    citations: Citations, rights: CitationRights, domain_impacts: list[Impact]
) -> list[Impact]:
    """Les impacts hors du domaine ; lève `RenameRefused` si l'un d'eux bloque. Les
    droits passent avant les verrous : sans droit d'écrire la cartographie, la personne
    n'a pas à apprendre qu'un objet est verrouillé, elle doit passer la main."""
    outside = citation_impacts(citations, rights)
    every = domain_impacts + outside
    forbidden_definitions = 0 if rights.definitions_write else len(citations.definitions)
    forbidden_objects = 0 if rights.carto_write else len(citations.objects) + len(citations.links)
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
