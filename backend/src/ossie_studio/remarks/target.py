"""L'objet de la cartographie que vise le chemin d'une remarque, déduit du chemin seul
(rien n'est lu) : le fichier de l'objet, son annexe de liens ou une de ses fiches
générées désignent tous l'objet, et son type."""

from __future__ import annotations

from ossie_studio.cartographie.gabarits import fiche_of_path
from ossie_studio.cartographie.model import OBJECT_SUFFIX, OBJECTS_DIR, object_path
from ossie_studio.cartographie.object_links import links_location


def object_type_of(path: str) -> str | None:
    """Le type de l'objet de la cartographie dont `path` fait partie ; None ailleurs."""
    folder, _, name = path.rpartition("/")
    parent, _, type_slug = folder.rpartition("/")
    if parent == OBJECTS_DIR and name.endswith(OBJECT_SUFFIX):
        return type_slug
    found = links_location(path) or fiche_of_path(path)
    return found[0] if found else None


def object_file_of(path: str) -> str | None:
    """Le fichier de l'objet de la cartographie dont `path` fait partie : le sien, son
    annexe de liens ou une de ses fiches générées ; None hors de la cartographie."""
    folder, _, name = path.rpartition("/")
    parent, _, _type = folder.rpartition("/")
    if parent == OBJECTS_DIR and name.endswith(OBJECT_SUFFIX):
        return path
    found = links_location(path) or fiche_of_path(path)
    return object_path(found[0], found[1]) if found else None
