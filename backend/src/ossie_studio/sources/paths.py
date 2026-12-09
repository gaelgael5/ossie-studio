from __future__ import annotations

import re
from pathlib import Path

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
    traversée, même si le slug a échappé à la validation en amont."""
    base = (workdir / SOURCES_DIR).resolve()
    target = (workdir / SOURCES_DIR / slug).resolve()
    if target != base and base not in target.parents:
        raise ValueError("path_escape")
    if target == base:
        raise ValueError("slug_invalid")
    return target


def safe_assets_path(workdir: Path, slug: str) -> Path:
    """Répertoire `assets/` d'une source, sous `sources/<slug>/` (garde de
    traversée héritée de safe_source_path)."""
    return safe_source_path(workdir, slug) / ASSETS_DIR
