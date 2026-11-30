"""Migrations de format appliquées dans la vue à chaque écriture du brouillon.

Un module qui fait évoluer le format de ses fichiers enregistre ici des fonctions
idempotentes `(vue) -> None` : `BEFORE_WRITE` avant l'écriture demandée, `AFTER_WRITE`
après. Leurs changements sont rangés dans le brouillon avec ceux de l'écriture, et
partent avec la prochaine publication. Une écriture refusée les abandonne avec elle
(la vue est reconstruite). Premier usage : `x-details` des types de la cartographie
(`cartographie/format.py`, ticket 2b16e67b).
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

ViewMigration = Callable[[Path], None]

BEFORE_WRITE: list[ViewMigration] = []
AFTER_WRITE: list[ViewMigration] = []


def apply_write(view: Path, write_fn: Callable[[Path], None]) -> None:
    """`write_fn` dans la vue, encadrée par les migrations enregistrées."""
    for migrate in BEFORE_WRITE:
        migrate(view)
    write_fn(view)
    for migrate in AFTER_WRITE:
        migrate(view)
