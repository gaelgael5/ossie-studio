"""Depuis la cible d'un lien (ticket 0318d40d) : les objets de la cartographie qui citent un
dataset ou une page de l'espace Documentation, et le suivi d'un dataset renommé.

Le renommage d'un dataset fait suivre ses citations hors du domaine (ticket a35376b9,
`domains/citations.py`). Un lien d'objet suit de même, **y compris sur un objet verrouillé** :
seule son annexe est réécrite, jamais le fichier de l'objet, donc le verrou n'a rien à
protéger ici."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ossie_studio.cartographie.catalog import Catalog, catalog
from ossie_studio.cartographie.errors import CartographieError
from ossie_studio.cartographie.model import object_path, object_ref, parse_object
from ossie_studio.cartographie.object_links import (
    DATASET_DOMAIN,
    DATASET_NAME,
    DOCUMENT_ID,
    LINKS_DIR,
    ObjectLinks,
    parse_links,
    read_links_file,
    write_links_file,
)
from ossie_studio.cartographie.space import Cartographie, read_cartographie


def _cites_dataset(links: ObjectLinks, domain: str, dataset: str) -> bool:
    return any(
        i.get(DATASET_DOMAIN) == domain and i.get(DATASET_NAME) == dataset for i in links.datasets
    )


def _cites_document(links: ObjectLinks, doc_id: str) -> bool:
    return any(i.get(DOCUMENT_ID) == doc_id for i in links.documents)


def _datasets_of(links: ObjectLinks, domain: str) -> list[str]:
    names = (i.get(DATASET_NAME) for i in links.datasets if i.get(DATASET_DOMAIN) == domain)
    return sorted({n for n in names if isinstance(n, str)})


def citing_objects(
    space: Cartographie,
    *,
    dataset: tuple[str, str] | None = None,
    domain: str | None = None,
    document: str | None = None,
) -> list[dict[str, Any]]:
    """Les objets dont un lien cite `dataset` (domaine, dataset), un dataset quelconque de
    `domain`, ou `document`, triés par désignation : `{ref, type, type_title, key, name}`,
    et pour `domain` les datasets cités (`datasets`). Par domaine, la page d'un domaine
    retrouve les objets de tous ses datasets en une seule lecture, comme les définitions."""
    out: list[dict[str, Any]] = []
    for ref, links in sorted(space.object_links.items()):
        found = space.objects.get(ref)
        if found is None:
            continue
        if dataset is not None and not _cites_dataset(links, *dataset):
            continue
        cited = _datasets_of(links, domain) if domain is not None else []
        if domain is not None and not cited:
            continue
        if document is not None and not _cites_document(links, document):
            continue
        obj = found[1]
        ctype = space.types.get(obj.type)
        row: dict[str, Any] = {
            "ref": ref,
            "type": obj.type,
            "type_title": ctype.title if ctype is not None else obj.type,
            "key": obj.key,
            "name": obj.name,
        }
        if domain is not None:
            row["datasets"] = cited
        out.append(row)
    return out


def file_citing_objects(
    root: Path,
    *,
    dataset: tuple[str, str] | None = None,
    domain: str | None = None,
    document: str | None = None,
    cat: Catalog | None = None,
) -> list[dict[str, Any]]:
    space = read_cartographie(root, cat or catalog())
    return citing_objects(space, dataset=dataset, domain=domain, document=document)


@dataclass(frozen=True)
class CitingLinks:
    """L'annexe d'un objet qui cite un dataset renommé, déjà réécrite en mémoire : la
    désignation de l'objet (`type/CLÉ`, lue dans son fichier ; à défaut celle du nom de
    l'annexe), son type, le nom de l'annexe et ses liens."""

    ref: str
    type: str
    stem: str
    links: ObjectLinks


def _ref_of(root: Path, type_slug: str, stem: str) -> str:
    try:
        key = parse_object((root / object_path(type_slug, stem)).read_text(encoding="utf-8")).key
    except (CartographieError, OSError, UnicodeDecodeError):
        key = ""
    return object_ref(type_slug, key or stem)


def _renamed(links: ObjectLinks, domain: str, old: str, new: str) -> ObjectLinks | None:
    if not _cites_dataset(links, domain, old):
        return None
    datasets = tuple(
        {**i, DATASET_NAME: new}
        if i.get(DATASET_DOMAIN) == domain and i.get(DATASET_NAME) == old
        else i
        for i in links.datasets
    )
    return ObjectLinks(links.contracts, datasets, links.documents)


def file_links_citing_dataset(root: Path, domain: str, old: str, new: str) -> list[CitingLinks]:
    """Les annexes qui citent `domain/old`, réécrites en mémoire avec `new`. Lues fichier
    par fichier, sans relire toute la cartographie : un renommage passe ici à chaque
    enregistrement d'un dataset. Une annexe illisible est laissée telle quelle (elle est
    déjà signalée)."""
    links_dir = root / LINKS_DIR
    found: list[CitingLinks] = []
    for file in sorted(links_dir.glob("*/*.yaml")) if links_dir.is_dir() else []:
        try:
            links = parse_links(file.read_text(encoding="utf-8"))
        except (CartographieError, OSError, UnicodeDecodeError):
            # Illisible : déjà signalée à la lecture de la cartographie, pas suivie.
            continue
        renamed = _renamed(links, domain, old, new)
        if renamed is not None:
            type_slug = file.parent.name
            found.append(
                CitingLinks(_ref_of(root, type_slug, file.stem), type_slug, file.stem, renamed)
            )
    return found


def file_write_citing_links(root: Path, citing: list[CitingLinks]) -> None:
    """Réécrit les annexes trouvées par `file_links_citing_dataset` : leurs seuls
    datasets, le reste relu au moment d'écrire."""
    for item in citing:
        current = read_links_file(root, item.type, item.stem)
        renamed = ObjectLinks(current.contracts, item.links.datasets, current.documents)
        write_links_file(root, item.type, item.stem, renamed)
