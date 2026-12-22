"""Les règles des remarques (epic « Remarques ») : qui prend part, qui voit, qui est
proposé, qui résout.

Trois règles posées au cadrage, confirmées par Gael le 21/12/2026, sont tenues ici,
chacune en un seul endroit, pour qu'un changement ne touche que cette fonction :

1. `REMARKS` : **un seul droit** pour créer une remarque, la lire, y répondre et être
   tagué (`remarks:use`).
2. `may_resolve` : **résout** l'auteur de la remarque ou une personne taguée.
3. `default_recipient_emails` : le **créateur de l'objet** est l'auteur du premier commit
   du fichier dans l'espace (renommages suivis).

Les autres règles viennent des décisions de Gael (epic, 14 et 20/12/2026).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

import asyncpg

from ossie_studio.authz.paths import read_capabilities
from ossie_studio.spaces.workdir import PathAuthors

# Décision 1 : un seul droit, « Remarques ». Déclinable par espace (`SPACE_SCOPED`) : une
# équipe rattachée à un espace peut le donner sur cet espace seulement.
REMARKS = "remarks:use"
SPACE_READ = "spaces:read"

PUBLIC = "public"
PRIVATE = "private"
VISIBILITIES = (PUBLIC, PRIVATE)

# Les messages système de la conversation (ticket 3) : la remarque résolue, rouverte.
RESOLVED = "resolved"
REOPENED = "reopened"
# Ticket 5 : résolue parce que la publication a supprimé l'objet, ou la propriété visée.
OBJECT_DELETED = "object_deleted"
PROPERTY_DELETED = "property_deleted"

# L'état d'une remarque, tel que l'écran et les primitives le montrent.
STATE_OPEN = "open"
STATE_RESOLVED = "resolved"
STATE_ORPHAN = "orphan"


def remark_state(row: asyncpg.Record | Mapping[str, Any]) -> str:
    """Ouverte, résolue (ticket 3), ou orpheline (ticket 5 : son chemin ne mène plus à
    rien dans le contenu publié, `orphaned_at`). Une remarque résolue l'est d'abord, même
    orpheline. Même règle que `STATE_SQL` (`remarks/service.py`) dans les lectures."""
    if row["resolved_at"] is not None:
        return STATE_RESOLVED
    if row.get("orphaned_at") is not None:
        return STATE_ORPHAN
    return STATE_OPEN


def may_take_part(capabilities: Iterable[str], path: str) -> bool:
    """La personne peut-elle lire, poser et recevoir des remarques sur `path` ? Il lui
    faut le droit « Remarques » sur l'espace, voir l'espace, et voir le domaine du fichier
    (la lecture de la cartographie pour un objet de la cartographie…) : une remarque ne
    montre rien de ce que la personne ne voit pas déjà. Les droits par genre (un type de
    la cartographie masqué) et les référentiels internes demandent de lire l'objet : ils
    s'ajoutent dans `remarks/reading.py` (`SpaceReading.sees`), que tous les appelants
    utilisent ; cette fonction n'en est que la première marche."""
    held = set(capabilities)
    if REMARKS not in held or SPACE_READ not in held:
        return False
    domain = read_capabilities(path)
    return not domain or any(cap in held for cap in domain)


def visible_to(
    visibility: str,
    author_id: uuid.UUID | None,
    recipients: Iterable[uuid.UUID],
    user_id: uuid.UUID,
) -> bool:
    """Décision de Gael : une remarque **publique** est vue par tous ceux qui prennent
    part (`may_take_part`) ; une remarque **privée** par son auteur et ses destinataires.
    Même règle que `VISIBLE_SQL`, qui la porte dans les lectures en base."""
    return visibility == PUBLIC or user_id == author_id or user_id in set(recipients)


# La règle de `visible_to` dans une requête : `r` est la remarque, `$1` la personne.
VISIBLE_SQL = (
    "(r.visibility = 'public' OR r.author_id = $1 OR EXISTS ("
    "SELECT 1 FROM remark_recipients rr WHERE rr.remark_id = r.id AND rr.user_id = $1))"
)


def default_recipient_emails(authors: PathAuthors) -> list[str]:
    """Décision 3 : les destinataires proposés à la création sont le créateur de l'objet
    (auteur du premier commit du fichier, renommages suivis) et l'auteur du dernier commit,
    sur la branche publiée. Adresses en minuscules, sans doublon, dans cet ordre."""
    emails: list[str] = []
    for email in (authors.first_email, authors.last_email):
        if email and email.lower() not in emails:
            emails.append(email.lower())
    return emails


@dataclass(frozen=True)
class RemarkParties:
    author_id: uuid.UUID | None
    recipients: frozenset[uuid.UUID]


def may_resolve(remark: RemarkParties, user_id: uuid.UUID) -> bool:
    """Décision 2 : résout (et rouvre) l'auteur de la remarque ou une personne taguée.
    Un autre participant qui voit une remarque publique la lit et y répond, sans la
    résoudre. Il faut en plus prendre part (`may_take_part`), vérifié par l'API."""
    return user_id == remark.author_id or user_id in remark.recipients
