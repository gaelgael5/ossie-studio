"""Tags gouvernés sur les objets de la cartographie (epic 34d2d753, ticket 77a27410).
Gael, 04/12/2026 : « il me faudrait un système de tag dans la partie carto ».

Décisions :
- **tags gouvernés** : le vocabulaire de la Gouvernance de la vue
  (`governance/repo.read_tags`), comme ceux des contrats (`contrats/tags.py`) ; pas
  d'étiquette libre ;
- rangés **dans le fichier de l'objet** (clé `tags`, liste) : brouillon, publication,
  historique Git ;
- un tag sorti du vocabulaire depuis est **signalé, pas supprimé** ;
- comparaison sans casse, forme normalisée (`normalize_tag_id`), pas de doublon.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace
from pathlib import Path
from typing import Any

from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.model import (
    CartoObject,
    is_valid_key,
    object_path,
    object_ref,
    parse_object,
)
from ossie_studio.cartographie.type_lock_rules import refuse_locked
from ossie_studio.governance.repo import read_tags
from ossie_studio.governance.tags import is_valid_tag_id, normalize_tag_id
from ossie_studio.referentiels.model import dump_model
from ossie_studio.roundtrip import write_document
from ossie_studio.slugs import is_valid_slug


def file_vocabulary(root: Path) -> list[str]:
    """Les tags du vocabulaire de la Gouvernance, dans la vue, triés."""
    return sorted(normalize_tag_id(t.id) for t in read_tags(root))


def resolve_tags(known: Iterable[str], wanted: Iterable[str]) -> tuple[str, ...]:
    """Les tags à ranger : normalisés, sans doublon, dans l'ordre saisi. Lève
    CartographieError `object_tag_invalid` ou `object_tag_unknown` (valeur citée)."""
    vocabulary = set(known)
    kept: list[str] = []
    for value in wanted:
        tag = normalize_tag_id(value)
        if not is_valid_tag_id(tag):
            raise CartographieError("object_tag_invalid", tag=value.strip())
        if tag not in vocabulary:
            raise CartographieError("object_tag_unknown", tag=tag)
        if tag not in kept:
            kept.append(tag)
    return tuple(kept)


def tags_payload(vocabulary: list[str], tags: Iterable[str]) -> dict[str, Any]:
    """Les tags posés, chacun avec `known` (faux s'il a quitté le vocabulaire), et le
    vocabulaire pour en ajouter."""
    known = set(vocabulary)
    return {
        "tags": [{"tag": tag, "known": normalize_tag_id(tag) in known} for tag in tags],
        "vocabulary": vocabulary,
    }


def file_read_object(root: Path, type_slug: str, key: str) -> CartoObject:
    """L'objet tel que son fichier l'écrit (chemin déduit du type et de la clé, jamais
    choisi : `object_path`). Lève `object_not_found`."""
    # La clé et le type viennent de l'URL : validés avant d'en faire un chemin.
    if not is_valid_slug(type_slug) or not is_valid_key(key):
        raise CartographieError("object_not_found", status=404, key=object_ref(type_slug, key))
    file = root / object_path(type_slug, key)
    if not file.is_file():
        raise CartographieError("object_not_found", status=404, key=object_ref(type_slug, key))
    try:
        text = file.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        # Ticket fdcd642c : un fichier non UTF-8 est illisible comme un YAML faux ; même
        # refus nommé, plutôt qu'une exception non rattrapée (500).
        raise CartographieError("object_unreadable", detail=str(exc)) from None
    return parse_object(text)


def file_object_tags(root: Path, type_slug: str, key: str) -> dict[str, Any]:
    """Les tags de l'objet et le vocabulaire (section « Tags » de la fiche)."""
    obj = file_read_object(root, type_slug, key)
    return tags_payload(file_vocabulary(root), obj.tags or ())


def file_save_object_tags(
    root: Path, type_slug: str, key: str, wanted: list[str]
) -> dict[str, Any]:
    """Remplace les tags de l'objet (liste entière ; vide : la clé disparaît du fichier).

    Écrit le seul fichier de l'objet, sans repasser par `space.save_object` : poser un tag
    ne doit pas être refusé parce qu'une autre valeur de l'objet est devenue invalide
    depuis (propriété retirée du type, référentiel changé) — ces problèmes restent signalés
    sur la fiche. Un objet importé que son type verrouille reste en lecture seule (ticket
    77515264) : les tags aussi."""
    refuse_locked(root, type_slug, key)
    obj = file_read_object(root, type_slug, key)
    vocabulary = file_vocabulary(root)
    updated = replace(obj, tags=resolve_tags(vocabulary, wanted))
    write_document(root / object_path(type_slug, key), updated.document(), dump_model)
    return tags_payload(vocabulary, updated.tags or ())
