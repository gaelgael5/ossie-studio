"""Version du format de la cartographie et migration au brouillon (ticket 2b16e67b,
epic « Cartographie — décisions DMN »).

Avant ce ticket, un type qui repose sur `BusinessProcess` se détaillait implicitement
en BPMN. Le standard de détail est désormais déclaré par `x-details` dans le type.
Décision de Gael (30/11) : **migration explicite**. À la première écriture dans un
brouillon, Ossie écrit `x-details: bpmn` dans ces types et pose le repère
`cartographie/format.yaml`. Ce sont des changements du brouillon, publiés avec le
reste.

- Une vue **sans repère** (branche pas encore migrée) se lit comme avant : un type sur
  `BusinessProcess` sans `x-details` vaut `bpmn`.
- Une vue **avec repère** : seul `x-details` compte. Absent veut dire « pas de document
  de détail ».

Le repère n'est posé que quand il change la lecture, c'est-à-dire quand un type sur
`BusinessProcess` n'a pas `x-details` : avant l'écriture, ce sont des types d'avant
(migrés en `bpmn`) ; après, c'est un type que l'écriture vient de créer sans document
de détail (« Aucun »), ou dont on vient de retirer tous les standards (ticket 2e089666).
Une vue sans tel type se lit pareil avec ou sans repère.

Le passage à une liste de standards (ticket 2e089666) ne change pas la version : une
valeur seule s'écrit et se lit comme avant, une liste n'apparaît que sur un type qui en
accepte plusieurs.
"""

from __future__ import annotations

from pathlib import Path

import structlog

from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.model import (
    BPMN,
    BUSINESS_PROCESS,
    CARTO_DIR,
    DETAIL_BASES,
    DETAIL_STANDARDS,
    TYPE_SUFFIX,
    TYPES_DIR,
    CartoType,
    parse_type,
)
from ossie_studio.drafts.migrations import migrating
from ossie_studio.referentiels.model import dump_model
from ossie_studio.roundtrip import write_document
from ossie_studio.tree_guard import crosses_link, is_plain_file

log = structlog.get_logger(__name__)

FORMAT_PATH = f"{CARTO_DIR}/format.yaml"
FORMAT_VERSION = 2
_FORMAT_TEXT = (
    "# Version du format de la cartographie, lue par Ossie-studio. Ne pas modifier.\n"
    "# 2 : le document de détail d'un type est déclaré par x-details (bpmn, dmn, sequence).\n"
    f"version: {FORMAT_VERSION}\n"
)


def is_migrated(root: Path) -> bool:
    """La vue porte le repère : seul `x-details` dit le standard de détail."""
    # Un repère lié n'en est pas un (ticket 15e80eea) : il désignerait un fichier du serveur.
    return is_plain_file(root, root / FORMAT_PATH)


def effective_details(
    archimate: str, declared: tuple[str, ...] | None, migrated: bool
) -> tuple[str, ...]:
    """Les standards de détail effectifs d'un type (`bpmn`, `dmn`, `sequence` ; vide :
    aucun), dans l'ordre de la liste fermée (ticket 2e089666 : un type peut en accepter
    plusieurs). Une valeur hors liste, ou portée par un type ArchiMate sur lequel elle
    n'est pas permise, ne vaut rien (elle est signalée par `check_type`). Seul un type sur
    `BusinessProcess` sans la clé (`declared` None) a une lecture d'avant le repère :
    `bpmn`."""
    if declared is not None:
        return tuple(s for s in DETAIL_STANDARDS if s in declared and archimate in DETAIL_BASES[s])
    if archimate != BUSINESS_PROCESS:
        return ()
    return () if migrated else (BPMN,)


def _legacy_types(root: Path) -> list[tuple[Path, CartoType]]:
    types_dir = root / TYPES_DIR
    out: list[tuple[Path, CartoType]] = []
    for file in sorted(types_dir.glob(f"*{TYPE_SUFFIX}")) if types_dir.is_dir() else []:
        # Un type lié n'est ni lu ni migré (tickets 280c9dc9, 15e80eea) : sa réécriture
        # serait refusée (`write_document`), et ce refus ferait échouer toute écriture
        # de l'espace, puisque cette migration précède chacune.
        if crosses_link(root, file):
            continue
        try:
            ctype = parse_type(file.name[: -len(TYPE_SUFFIX)], file.read_text(encoding="utf-8"))
        # Bug 29dcd999 : `parse_type` lève `CartographieError` (« type_unreadable »), qui
        # n'est pas une `ValueError`. Sans elle ici, un seul type abîmé dans Git (YAML
        # cassé, marqueurs de fusion) faisait échouer toute écriture du brouillon, dans
        # tous les domaines. Le fichier est sauté, jamais réécrit : la lecture de la
        # cartographie le signale, sa réparation se fait dans Git.
        except (CartographieError, OSError, UnicodeDecodeError, ValueError):
            continue
        if ctype.archimate == BUSINESS_PROCESS and ctype.details is None:
            out.append((file, ctype))
    return out


def _stamp(root: Path) -> None:
    target = root / FORMAT_PATH
    # Jamais à travers un lien (ticket 280c9dc9). Le repère manque alors : la migration
    # se rejoue à chaque écriture, sans effet, plutôt que de bloquer l'espace.
    if crosses_link(root, target):
        log.warning("cartographie_format_stamp_skipped_link")
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(_FORMAT_TEXT, encoding="utf-8")


def migrate_before_write(root: Path) -> None:
    """Avant une écriture du brouillon : dans une vue non migrée, les types sur
    `BusinessProcess` sans `x-details` reçoivent `x-details: bpmn`, puis le repère.
    Sans tel type, rien n'est écrit : la lecture est la même avec ou sans repère."""
    if is_migrated(root):
        return
    legacy = _legacy_types(root)
    if not legacy:
        return
    for file, ctype in legacy:
        ctype.details = (BPMN,)
        # Aller-retour (14bb8eb8) : seule la ligne ajoutée bouge. Un échec nomme ce type
        # (décision de Gael, ticket 29dcd999 : refus nommé, jamais une erreur 500).
        with migrating(root, file):
            write_document(file, ctype.document(), dump_model)
    _stamp(root)
    log.info("cartographie_format_migrated", types=[c.slug for _f, c in legacy])


def stamp_after_write(root: Path) -> None:
    """Après une écriture du brouillon : un type sur `BusinessProcess` sans `x-details`
    qui reste dans une vue non migrée vient d'être créé, sans document de détail
    (« Aucun ») ; le repère le dit, sinon il serait lu comme `bpmn`."""
    if not is_migrated(root) and _legacy_types(root):
        _stamp(root)


def register() -> None:
    """Ajoute la migration aux écritures du brouillon (idempotent)."""
    from ossie_studio.drafts.migrations import AFTER_WRITE, BEFORE_WRITE

    if migrate_before_write not in BEFORE_WRITE:
        BEFORE_WRITE.append(migrate_before_write)
    if stamp_after_write not in AFTER_WRITE:
        AFTER_WRITE.append(stamp_after_write)


register()
