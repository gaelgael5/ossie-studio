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

**Après** l'écriture (`AFTER_WRITE`), pas avant : un agent écrit un objet avec la version
qu'il a lue (empreinte du fichier, `document_writes._stale`). Nettoyé avant, le fichier
aurait déjà changé au moment de comparer : écriture refusée « version périmée », nettoyage
abandonné avec elle, et l'agent relirait la même version sans fin.

Idempotente : une vue sans `_key` n'est pas réécrite. Un fichier qui revient de Git avec un
`_key` (écrit à la main) le perd à l'écriture suivante.
"""

from __future__ import annotations

import re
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
from ossie_studio.roundtrip import render
from ossie_studio.tree_guard import check_write_target, crosses_link

log = structlog.get_logger(__name__)

# La ligne `_key: …` à la racine du fichier, fin de ligne comprise (CRLF aussi). En colonne 0,
# c'est forcément une clé du document : les clés imbriquées et la suite d'un texte sont
# indentées.
_KEY_LINE = re.compile(
    rf"^{re.escape(REMOVED_OBJECT_TRIGRAM_KEY)}[ \t]*:[^\r\n]*(?:\r\n|\n|\r|\Z)", re.MULTILINE
)


def _load(text: str) -> Any:
    try:
        return load_schema(text)
    except SchemaReadError:
        return None


def without_object_trigram(name: str, text: str) -> str | None:
    """Le texte du fichier d'objet sans `_key` ; None s'il n'en porte pas (ou s'il est
    illisible : jamais réécrit, la lecture de la cartographie le signale).

    Critère 5 du ticket : rien d'autre ne change. D'où le retrait de la seule ligne, octets
    du reste intacts. Une réécriture par relecture complète (`roundtrip.render` sur le
    contenu lu) changeait des valeurs : `yes` devenait `true`, `010` devenait `8` (deux
    lecteurs YAML qui ne lisent pas pareil). Le retrait est vérifié en relisant ; une forme
    qu'il ne couvre pas (valeur sur plusieurs lignes, document en `{…}`) retombe sur la
    réécriture habituelle, moins fidèle mais juste."""
    if REMOVED_OBJECT_TRIGRAM_KEY not in text:
        return None
    data = _load(text)
    if not isinstance(data, dict) or REMOVED_OBJECT_TRIGRAM_KEY not in data:
        return None
    wanted = {k: v for k, v in data.items() if k != REMOVED_OBJECT_TRIGRAM_KEY}
    cut = _KEY_LINE.sub("", text, count=1)
    if _load(cut) == wanted:
        return cut
    return render(name, text, wanted, dump_model)


def _carrying(root: Path) -> list[tuple[Path, str]]:
    """Les fichiers d'objets de la vue qui portent `_key`, avec leur texte nettoyé."""
    objects_dir = root / OBJECTS_DIR
    found: list[tuple[Path, str]] = []
    for file in sorted(objects_dir.rglob(f"*{OBJECT_SUFFIX}")) if objects_dir.is_dir() else []:
        # Un fichier lié n'est ni lu ni réécrit (tickets 280c9dc9, 15e80eea) : sa réécriture
        # serait refusée, et ce refus ferait échouer toute écriture de l'espace, puisque
        # cette migration suit chacune.
        if crosses_link(root, file) or not file.is_file():
            continue
        try:
            # Octets décodés tels quels : `read_text` changerait les fins de ligne CRLF.
            text = file.read_bytes().decode("utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        cleaned = without_object_trigram(file.name, text)
        if cleaned is not None:
            found.append((file, cleaned))
    return found


def remove_object_trigrams(root: Path) -> None:
    """Après une écriture du brouillon : retire `_key` de tous les fichiers d'objets de la
    vue qui le portent. Sans tel fichier, rien n'est écrit."""
    carrying = _carrying(root)
    for file, cleaned in carrying:
        # Un échec nomme ce fichier (refus nommé, ticket 29dcd999, jamais une erreur 500).
        with migrating(root, file):
            # Règle de sécurité commune à tous les écrivains (`roundtrip.write_document`) :
            # jamais à travers un lien, même posé entre la lecture et l'écriture.
            check_write_target(file)
            file.write_bytes(cleaned.encode("utf-8"))
    if carrying:
        log.info(
            "cartographie_object_trigrams_removed",
            files=[f.relative_to(root).as_posix() for f, _t in carrying],
        )


def register() -> None:
    """Ajoute le retrait aux écritures du brouillon (idempotent)."""
    from ossie_studio.drafts.migrations import AFTER_WRITE

    if remove_object_trigrams not in AFTER_WRITE:
        AFTER_WRITE.append(remove_object_trigrams)


register()
