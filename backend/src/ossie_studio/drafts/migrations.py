"""Migrations de format appliquées dans la vue à chaque écriture du brouillon.

Un module qui fait évoluer le format de ses fichiers enregistre ici des fonctions
idempotentes `(vue) -> None` : `BEFORE_WRITE` avant l'écriture demandée, `AFTER_WRITE`
après. Leurs changements sont rangés dans le brouillon avec ceux de l'écriture, et
partent avec la prochaine publication. Une écriture refusée les abandonne avec elle
(la vue est reconstruite). Premier usage : `x-details` des types de la cartographie
(`cartographie/format.py`, ticket 2b16e67b).

Une migration qui échoue lève `DraftMigrationError`, qui nomme le fichier en cause ;
l'écriture du brouillon la rend en refus nommé `draft_migration_failed` (décision de Gael,
ticket 29dcd999).
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from ossie_studio.tree_guard import LinkedPathError

ViewMigration = Callable[[Path], None]

BEFORE_WRITE: list[ViewMigration] = []
AFTER_WRITE: list[ViewMigration] = []

# Le détail rendu à l'écran reste court : c'est un indice, pas une trace.
_DETAIL_MAX = 200


class DraftMigrationError(Exception):
    """Une migration de format a échoué. `path` : le fichier en cause, relatif à la vue
    (à défaut, le nom de la migration) ; `detail` : la raison, sans chemin du serveur."""

    def __init__(self, path: str, detail: str) -> None:
        super().__init__(path)
        self.path = path
        self.detail = detail


def _detail(exc: Exception) -> str:
    # `str()` d'une OSError contient le chemin absolu de la vue : seul son motif part.
    text = (exc.strerror or "") if isinstance(exc, OSError) else str(exc)
    return (text or type(exc).__name__)[:_DETAIL_MAX]


def _relative(view: Path, file: object) -> str | None:
    """Le fichier relatif à la vue, ou None s'il n'y est pas (jamais un chemin du serveur)."""
    if not isinstance(file, (str, Path)) or not str(file):
        return None
    try:
        return Path(file).resolve().relative_to(view.resolve()).as_posix()
    except ValueError:
        return None


@contextmanager
def migrating(view: Path, file: Path) -> Iterator[None]:
    """Autour du traitement d'un fichier par une migration : toute erreur devient un refus
    qui nomme ce fichier."""
    try:
        yield
    except (DraftMigrationError, LinkedPathError):
        raise
    except Exception as exc:
        raise DraftMigrationError(_relative(view, file) or file.name, _detail(exc)) from exc


def _run(migrate: ViewMigration, view: Path) -> None:
    # Décision de Gael (ticket 29dcd999) : une migration en échec refuse l'écriture par un
    # refus nommé qui désigne le fichier, au lieu d'une erreur 500 ; elle n'est pas sautée
    # en silence (un brouillon resterait dans un format mixte). Un lien refusé garde son
    # propre refus (`draft_path_invalid`). Repli si l'erreur ne porte aucun fichier de la
    # vue : le nom de la migration, seule désignation sûre.
    try:
        migrate(view)
    except (DraftMigrationError, LinkedPathError):
        raise
    except Exception as exc:
        filename = exc.filename if isinstance(exc, OSError) else None
        named = _relative(view, filename) or f"{migrate.__module__}.{migrate.__qualname__}"
        raise DraftMigrationError(named, _detail(exc)) from exc


def apply_write(view: Path, write_fn: Callable[[Path], None]) -> None:
    """`write_fn` dans la vue, encadrée par les migrations enregistrées. Seules les
    migrations sont enveloppées : les refus de `write_fn` restent les siens."""
    for migrate in BEFORE_WRITE:
        _run(migrate, view)
    write_fn(view)
    for migrate in AFTER_WRITE:
        _run(migrate, view)
