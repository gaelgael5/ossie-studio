"""Verrous d'un type de la cartographie (epic 34d2d753, ticket 77515264). Gael,
04/12/2026 : « il faut un paramètre dans la configuration du type qui permette de locker
les objets importés ; dans ce cas un objet importé est en lecture seule dans la fiche objet.
De plus il faut un paramètre qui permette de bloquer la création des objets sur le type. »

Rangés comme les autres réglages d'Ossie dans le fichier d'extension du type, section
`verrous` :

    verrous:
      objets_importes: true    # un objet créé par un import : lecture seule
      creation_bloquee: true   # pas de création d'objet de ce type (écran, API)

Les imports passent toujours (hypothèse de l'agent, à confirmer) : ils mettent à jour les
objets verrouillés et créent dans un type à création bloquée — sinon le type ne serait plus
alimenté. Les refus portent donc sur les routes de l'écran (création, modification,
suppression d'un objet).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ossie_studio.cartographie.errors import CartographieError

LOCKS_KEY = "verrous"
_IMPORTED = "objets_importes"
_CREATION = "creation_bloquee"


@dataclass(frozen=True)
class TypeLocks:
    imported: bool = False
    creation: bool = False

    def payload(self) -> dict[str, bool]:
        return {_IMPORTED: self.imported, _CREATION: self.creation}

    def section(self) -> dict[str, bool] | None:
        """Ce qui s'écrit dans le fichier ; rien de verrouillé : la section part."""
        out: dict[str, bool] = {k: v for k, v in self.payload().items() if v}
        return out or None


def parse_locks(data: dict[str, Any]) -> TypeLocks:
    """La section `verrous` (déjà lue) ; absente : rien de verrouillé."""
    raw = data.get(LOCKS_KEY)
    if raw is None:
        return TypeLocks()
    if not isinstance(raw, dict) or any(
        k not in (_IMPORTED, _CREATION) or not isinstance(v, bool) for k, v in raw.items()
    ):
        raise CartographieError(
            "type_extend_unreadable", detail=f"{LOCKS_KEY} : {_IMPORTED} / {_CREATION}, oui ou non"
        )
    return TypeLocks(imported=bool(raw.get(_IMPORTED)), creation=bool(raw.get(_CREATION)))
