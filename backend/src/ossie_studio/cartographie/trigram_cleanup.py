"""Retrait de l'ancien trigramme des objets, `_key`, des fichiers de la cartographie (ticket
cbd86bc0, phase 3 de l'epic « Clé trigramme »).

Gael (10/12/2026) : « dans la phase 3 on supprimera le champs x-trigram dans les objets »,
et pour les valeurs déjà écrites : « nettoyage en une passe ». Le trigramme porte sur les
types (`x-trigram`) ; plus rien ne lit `_key` sur un objet.

Forme choisie : une migration au brouillon, comme celle du format (`format.py`). À la
première écriture dans un brouillon, tous les fichiers d'objets de la vue qui portent `_key`
le perdent d'un coup ; ce sont des changements du brouillon, publiés avec le reste. Écartées :
une migration au démarrage (elle écrirait dans la branche publiée sans brouillon, donc sans
relecture ni annulation possible) et une commande à lancer à la main (un espace oublié
garderait ses `_key`).

Idempotente : une vue sans `_key` n'est pas réécrite, et seule la ligne `_key` bouge dans un
fichier (aller-retour, `roundtrip.py`). Un fichier qui revient de Git avec un `_key` (écrit à
la main) le perd à l'écriture suivante.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import structlog

from ossie_studio.cartographie.model import (
    OBJECT_SUFFIX,
    OBJECTS_DIR,
    REMOVED_OBJECT_TRIGRAM_KEY,
)
from ossie_studio.drafts.migrations import migrating
from ossie_studio.parsers.conventions import SchemaReadError, load_schema
from ossie_studio.referentiels.model import dump_model
from ossie_studio.roundtrip import write_document
from ossie_studio.tree_guard import crosses_link

log = structlog.get_logger(__name__)


def _carrying(root: Path) -> list[tuple[Path, dict[str, Any]]]:
    """Les fichiers d'objets de la vue qui portent `_key`, lus tels quels."""
    objects_dir = root / OBJECTS_DIR
    found: list[tuple[Path, dict[str, Any]]] = []
    for file in sorted(objects_dir.rglob(f"*{OBJECT_SUFFIX}")) if objects_dir.is_dir() else []:
        # Un fichier lié n'est ni lu ni réécrit (tickets 280c9dc9, 15e80eea) : sa réécriture
        # serait refusée, et ce refus ferait échouer toute écriture de l'espace, puisque
        # cette migration précède chacune.
        if crosses_link(root, file) or not file.is_file():
            continue
        try:
            text = file.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        # Tri rapide avant de lire le YAML : la migration passe à chaque écriture du brouillon.
        if REMOVED_OBJECT_TRIGRAM_KEY not in text:
            continue
        # Un fichier illisible est sauté, jamais réécrit (même règle que `format.py`, bug
        # 29dcd999) : la lecture de la cartographie le signale, sa réparation se fait dans Git.
        try:
            data = load_schema(text)
        except SchemaReadError:
            continue
        if isinstance(data, dict) and REMOVED_OBJECT_TRIGRAM_KEY in data:
            found.append((file, data))
    return found


def remove_object_trigrams(root: Path) -> None:
    """Avant une écriture du brouillon : retire `_key` de tous les fichiers d'objets de la
    vue qui le portent. Sans tel fichier, rien n'est écrit."""
    carrying = _carrying(root)
    for file, data in carrying:
        data.pop(REMOVED_OBJECT_TRIGRAM_KEY)
        # Aller-retour : seule la ligne `_key` disparaît, les autres clés gardent leur ordre et
        # leurs octets (critère 5 du ticket). Un échec nomme ce fichier (refus nommé, ticket
        # 29dcd999, jamais une erreur 500).
        with migrating(root, file):
            write_document(file, data, dump_model)
    if carrying:
        log.info(
            "cartographie_object_trigrams_removed",
            files=[f.relative_to(root).as_posix() for f, _d in carrying],
        )


def register() -> None:
    """Ajoute le retrait aux écritures du brouillon (idempotent)."""
    from ossie_studio.drafts.migrations import BEFORE_WRITE

    if remove_object_trigrams not in BEFORE_WRITE:
        BEFORE_WRITE.append(remove_object_trigrams)


register()
