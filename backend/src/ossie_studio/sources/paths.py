from __future__ import annotations

import re
from pathlib import Path

from ossie_studio.tree_guard import LinkedPathError, crosses_link, is_plain_file, plain_path

# Toutes les sources vivent sous ce répertoire de la copie de travail.
SOURCES_DIR = "sources"
MANIFEST_FILENAME = "manifest.yaml"
# Assets curés : copie choisie des schémas de raw/, enrichie par l'humain.
ASSETS_DIR = "assets"
# Ancres choisies à l'écran pour les liens des modules (vue « Application ») : travail
# humain, hors de raw/ (ticket 1e5b3664, voir `sources/module_views.py`).
VIEWS_DIR = "views"

# Un slug de source : minuscules, chiffres et tirets, sans tiret en bord ni
# double tiret. Volontairement strict : il devient un nom de répertoire.
_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


def is_valid_source_slug(slug: str) -> bool:
    if not slug or len(slug) > 64:
        return False
    if ".." in slug or "/" in slug or "\\" in slug:
        return False
    # `fullmatch`, pas `match` (ticket 9f2c134d, comme 8f1b381c pour les domaines) : le
    # `$` accepte un saut de ligne final, « crm\n » deviendrait un nom de dossier.
    return bool(_SLUG_RE.fullmatch(slug))


# Ce que la collecte écrivait sous `sources/<slug>/raw/` du dépôt de travail avant
# l'epic « Raw hors du dépôt de travail » : raw vit en base (ticket 1e5b3664). Un
# `raw/` resté dans un dépôt n'est plus lu par rien (index, validation, publication)
# et la page Publier propose de le retirer (`sources/leftover_raw.py`).
LEFTOVER_RAW_DIR = "raw"


def is_raw_path(path: str) -> bool:
    """Un fichier (chemin relatif au dépôt) sous `sources/<slug>/raw/` : raw resté
    dans un dépôt d'avant l'epic, ignoré partout (voir `LEFTOVER_RAW_DIR`)."""
    parts = path.split("/", 3)
    return len(parts) == 4 and parts[0] == SOURCES_DIR and parts[2] == LEFTOVER_RAW_DIR


def source_rel_dir(slug: str) -> str:
    """Chemin relatif du répertoire d'une source, validé. Lève ValueError si le
    slug est invalide — aucun chemin n'est jamais construit depuis une saisie
    non validée."""
    if not is_valid_source_slug(slug):
        raise ValueError("slug_invalid")
    return f"{SOURCES_DIR}/{slug}"


def safe_source_path(workdir: Path, slug: str) -> Path:
    """Chemin absolu du répertoire d'une source dans une copie de travail, avec
    garantie qu'il reste **sous `sources/`** : défense en profondeur contre une
    traversée, même si le slug a échappé à la validation en amont. Un `sources/` ou
    `sources/<slug>/` du dépôt qui est un lien symbolique lève `LinkedPathError`."""
    unresolved = workdir / SOURCES_DIR / slug
    # Règle de sécurité (ticket 2d2b77d2, règle de `tree_guard`) : le lien se contrôle sur
    # le chemin NON résolu, avant `resolve()`. Résoudre d'abord masquait un `sources/` lié
    # hors de la vue (l'écriture de curation y aboutissait) ; un `sources/<slug>/` lié
    # n'était arrêté que par un `path_escape` anonyme (erreur 500). `LinkedPathError` est
    # rendue `draft_path_invalid` par `commit_to_branch`. Une traversée (`..`) garde son
    # refus `path_escape` ci-dessous.
    if ".." not in Path(slug).parts and crosses_link(workdir, unresolved):
        raise LinkedPathError(unresolved)
    base = (workdir / SOURCES_DIR).resolve()
    target = unresolved.resolve()
    if target != base and base not in target.parents:
        raise ValueError("path_escape")
    if target == base:
        raise ValueError("slug_invalid")
    return target


def safe_assets_path(workdir: Path, slug: str) -> Path:
    """Répertoire `assets/` d'une source, sous `sources/<slug>/` (garde de
    traversée héritée de safe_source_path). Un `assets/` lié lève `LinkedPathError`."""
    source = safe_source_path(workdir, slug)
    # Ticket 2d2b77d2 : `write_document` refusait déjà un `assets/` lié, mais pas
    # `remove_asset` (un `unlink` à travers le lien supprimait le fichier visé) ; le
    # dossier se contrôle donc ici, pour tous les écrivains à la fois.
    plain_path(workdir, workdir / SOURCES_DIR / slug / ASSETS_DIR)
    return source / ASSETS_DIR


# Ticket e0083d39 (règle de `tree_guard`, 15e80eea) : le dossier `assets/` d'une source et
# ses fichiers se contrôlent sur le chemin NON résolu. `safe_source_path` rend un chemin
# résolu (et lève `LinkedPathError` sur un dossier lié depuis 2d2b77d2, ce qu'un lecteur
# lit comme « absent ») ; comparer un chemin résolu à une racine qui ne l'est pas rendrait
# tous les assets absents.


def plain_assets_dir(workdir: Path, slug: str) -> Path | None:
    """`sources/<slug>/assets/` de la vue, atteint sans aucun lien symbolique (le dossier
    peut ne pas exister) ; None si le slug est refusé par `safe_source_path` ou si le
    chemin passe par un lien : les lecteurs le traitent comme une source sans asset."""
    # Même acceptation du slug qu'avant ce ticket (`safe_source_path`, pas
    # `is_valid_source_slug`) : un dossier de source au nom hors règle, poussé à la main,
    # reste listé par la page Curation et les règles d'assets.
    try:
        safe_source_path(workdir, slug)
    except (ValueError, LinkedPathError):
        return None
    directory = workdir / SOURCES_DIR / slug / ASSETS_DIR
    return None if crosses_link(workdir, directory) else directory


def plain_asset_file(workdir: Path, slug: str, path: str) -> Path | None:
    """Le fichier `assets/<path>` de la source, s'il existe et est atteint sans lien
    symbolique (ni lui ni un dossier parent) ; sinon None, lu comme un asset absent."""
    directory = plain_assets_dir(workdir, slug)
    if directory is None:
        return None
    file = directory / path
    return file if is_plain_file(workdir, file) else None


def asset_to_rewrite(workdir: Path, slug: str, path: str) -> Path | None:
    """Le fichier `assets/<path>` qu'un écrivain va lire puis réécrire (enrichir, classer,
    certifier, lier). Un chemin qui passe par un lien (le fichier ou un dossier parent)
    lève `LinkedPathError` **avant** toute lecture (ticket 2850728e : `is_file()` suivait le
    lien, et l'asset visé était lu jusqu'au refus de l'écriture) ; None si l'asset n'existe
    pas."""
    safe_assets_path(workdir, slug)
    file = plain_path(workdir, workdir / SOURCES_DIR / slug / ASSETS_DIR / path)
    return file if file.is_file() else None
