"""Verrou posé sur la fiche d'un objet de la cartographie (epic 0cbf1a62, ticket
fb3e6ee5). Gael, 06/12/2026 : « si un objet est locké dans le system par le flag dans sa
fiche […] les boutons de modifications sont désactivés […] la procédure d'import n'est pas
impactée ».

Décisions :
- le drapeau est rangé **dans le fichier de l'objet** (clé `locked: true`), comme les tags
  gouvernés (ticket 77a27410) : brouillon, publication et historique Git le suivent. Le
  fichier d'un objet est un document d'Ossie, pas un document standard : la règle « travail
  humain hors des documents standards » (`.extend.yaml`) ne s'y applique pas, et un fichier
  annexe par objet doublerait les fichiers de la cartographie pour un booléen ;
- il **s'ajoute** au verrou du type (`type_locks`, objets importés), sans le remplacer :
  le cumul est fait par `type_lock_rules.object_lock` ;
- poser ou lever le drapeau est le seul geste permis sur un objet verrouillé ; il est
  idempotent (même contenu, mêmes octets).
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.model import (
    CartoObject,
    is_valid_key,
    object_path,
    object_ref,
    parse_object,
)
from ossie_studio.referentiels.model import dump_model
from ossie_studio.roundtrip import write_document
from ossie_studio.slugs import is_valid_slug


def file_read_lockable(root: Path, type_slug: str, key: str) -> CartoObject | None:
    """L'objet tel que son fichier l'écrit ; None s'il n'existe pas ou si le type et la clé
    ne forment pas un chemin valide (ils viennent de l'URL : validés avant d'en faire un
    chemin, jamais concaténés tels quels)."""
    if not is_valid_slug(type_slug) or not is_valid_key(key):
        return None
    file = root / object_path(type_slug, key)
    if not file.is_file():
        return None
    try:
        return parse_object(file.read_text(encoding="utf-8"))
    except (CartographieError, OSError, UnicodeDecodeError):
        # Un fichier illisible n'est pas verrouillé par sa fiche : il est déjà signalé
        # (et refusé) par la lecture de la cartographie ; le verrou ne doit pas masquer ce
        # problème sous un 403.
        return None


def file_object_flag(root: Path, type_slug: str, key: str) -> bool:
    """Vrai si la fiche de l'objet porte le verrou."""
    obj = file_read_lockable(root, type_slug, key)
    return bool(obj is not None and obj.locked)


def file_set_object_lock(root: Path, type_slug: str, key: str, locked: bool) -> CartoObject:
    """Pose ou lève le verrou de fiche. Écrit le seul fichier de l'objet, sans repasser par
    `space.save_object` ni par les refus de verrou : lever le verrou doit rester possible sur
    un objet verrouillé, et ne doit pas échouer parce qu'une autre valeur est devenue
    invalide depuis (même raison que les tags). Lève `object_not_found`."""
    obj = file_read_lockable(root, type_slug, key)
    if obj is None:
        raise CartographieError("object_not_found", status=404, key=object_ref(type_slug, key))
    if bool(obj.locked) == locked:
        # Idempotent : poser deux fois, ou lever un verrou absent, ne réécrit rien.
        return obj
    updated = replace(obj, locked=locked)
    write_document(root / object_path(type_slug, key), updated.document(), dump_model)
    return updated
