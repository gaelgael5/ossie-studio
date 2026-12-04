"""Marque « importé » des objets de la cartographie (epic 34d2d753, ticket 3a6ab906).
Gael, 04/12/2026 : « quand on fait des imports, il faut que les types importés soient
marqués importé » — précisé : **les objets créés par un import**.

Source de vérité : la **provenance** que chaque import tient déjà
(`cartographie/imports/<type>/<import>.provenance.yaml`, clé `created`, voir
`imports/provenance.py`). L'objet n'est jamais réécrit pour porter la marque (« les
documents des éléments ne sont pas touchés »). Un objet seulement modifié par un import
n'est pas listé par sa provenance : il n'est pas marqué.

Lecture sans matérialiser la vue : les chemins viennent de l'index des documents, chaque
fichier est lu dans le brouillon ou les objets Git (`DraftWorkdir.read_file`). Les imports
d'un espace sont peu nombreux : quelques lectures par liste.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable
from pathlib import Path
from typing import Any

import structlog
import yaml

from ossie_studio.cartographie.import_target import IMPORTS_DIR
from ossie_studio.imports.declaration import parse_declaration
from ossie_studio.imports.errors import ImportsError
from ossie_studio.imports.provenance import CREATED_KEY, SUFFIX

log = structlog.get_logger(__name__)

ReadFile = Callable[[str], Awaitable[str | None]]


def provenance_files(paths: Iterable[str]) -> list[tuple[str, str, str]]:
    """(chemin, type, slug de l'import) des fichiers de provenance parmi `paths`."""
    out: list[tuple[str, str, str]] = []
    prefix = f"{IMPORTS_DIR}/"
    for path in sorted(paths):
        if not path.startswith(prefix) or not path.endswith(SUFFIX):
            continue
        rest = path[len(prefix) : -len(SUFFIX)]
        if rest.count("/") != 1:
            continue
        type_slug, slug = rest.split("/")
        out.append((path, type_slug, slug))
    return out


def created_keys(text: str | None) -> list[str]:
    """Les clés d'objets qu'une provenance liste ; illisible ou vide : aucune."""
    if not text:
        return []
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError:
        return []
    keys = data.get(CREATED_KEY) if isinstance(data, dict) else None
    return [k for k in keys if isinstance(k, str)] if isinstance(keys, list) else []


async def resolve_imported_by(
    paths: Iterable[str], read: ReadFile
) -> dict[str, list[dict[str, Any]]]:
    """Pour chaque objet créé par un import (`type/CLÉ`), les imports qui l'ont créé :
    `{slug, label, type}` (le libellé de la déclaration, à défaut le slug)."""
    out: dict[str, list[dict[str, Any]]] = {}
    for path, type_slug, slug in provenance_files(paths):
        keys = created_keys(await read(path))
        if not keys:
            continue
        label = await _label(read, f"{IMPORTS_DIR}/{type_slug}/{slug}.yaml", slug)
        for key in keys:
            out.setdefault(f"{type_slug}/{key}", []).append(
                {"slug": slug, "label": label, "type": type_slug}
            )
    return out


async def _label(read: ReadFile, path: str, slug: str) -> str:
    text = await read(path)
    if not text:
        return slug
    try:
        return parse_declaration(slug, text).label or slug
    except ImportsError as exc:
        # Une déclaration illisible n'empêche pas la marque : le slug en tient lieu.
        log.info("import_label_unreadable", slug=slug, code=exc.code)
        return slug


def imported_by_on_disk(root: Path, type_slug: str, key: str) -> list[dict[str, Any]]:
    """Les imports qui ont créé l'objet `type_slug/key`, lus dans une vue matérialisée
    (la fiche la lit déjà) : seules les provenances de son type sont ouvertes."""
    folder = root / IMPORTS_DIR / type_slug
    if not folder.is_dir():
        return []
    found: list[dict[str, Any]] = []
    for file in sorted(folder.glob(f"*{SUFFIX}")):
        if key not in created_keys(file.read_text(encoding="utf-8")):
            continue
        slug = file.name[: -len(SUFFIX)]
        declaration = folder / f"{slug}.yaml"
        label = slug
        if declaration.is_file():
            try:
                label = (
                    parse_declaration(slug, declaration.read_text(encoding="utf-8")).label or slug
                )
            except ImportsError:
                label = slug
        found.append({"slug": slug, "label": label, "type": type_slug})
    return found
