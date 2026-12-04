"""L'espace Documentation dans l'index des documents (ticket docflow e00feca5, epic
« Documentation — un espace unique pour les documents » 7609b4d5).

Un document de `documentation/` est fait d'un ou deux fichiers (`format.py`) : le Markdown
d'un document local, le Markdown et l'annexe d'une copie de raw, le fichier d'un lien
externe. Comme pour une séquence de la cartographie (ticket b81d7bf6), chaque fichier est
indexé comme le document `documentation` de son identité (`doc_index/extract.py`), et
l'index garde ce que la liste des documents lit de chaque fichier (`file_facts`), fonction
du seul fichier :

- le Markdown : son titre (premier titre de niveau 1) ;
- l'annexe d'une copie de raw : la liaison avec l'original (source, chemin, empreinte) ;
- un lien externe : son titre et son URL ;
- le manifeste d'un répertoire (`repertoire.yaml`) : son nom affiché.

Jamais le texte du Markdown : la liste n'en montre que le titre. La nature d'un Markdown
ne se lit pas dans son seul fichier (une copie de raw est un Markdown accompagné de son
annexe) : elle se calcule à la lecture, sur les fichiers de la vue (`tree_from_index`),
par la règle de `read_tree` — le Markdown l'emporte sur un lien de même slug, une annexe
seule n'est pas un document.
"""

from __future__ import annotations

from typing import Any

from ossie_studio.documentation.format import (
    ANNEX_SUFFIX,
    DIRECTORY_MANIFEST,
    DOC_SUFFIX,
    DOCUMENTATION_DIR,
    LINK_SUFFIX,
    MAX_DEPTH,
    NATURE_LINK,
    NATURE_LOCAL,
    NATURE_RAW_COPY,
    ORIGIN_CHECKSUM,
    ORIGIN_PATH,
    ORIGIN_SOURCE,
    Directory,
    Document,
    Origin,
    Tree,
    document_of_path,
    is_valid_directory,
    join_id,
    markdown_title,
    parse_annex,
    parse_directory,
    parse_link,
    split_id,
)
from ossie_studio.repo_files import Files
from ossie_studio.slugs import is_valid_slug

FACT = "documentation"
# La part d'un document (ou d'un répertoire) que porte un fichier.
PART_MARKDOWN = "markdown"
PART_ANNEX = "annex"
PART_LINK = "link"
PART_DIRECTORY = "directory"

_PREFIX = f"{DOCUMENTATION_DIR}/"
_PARTS = {DOC_SUFFIX: PART_MARKDOWN, ANNEX_SUFFIX: PART_ANNEX, LINK_SUFFIX: PART_LINK}


def _text(data: bytes) -> str | None:
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _directory_of_manifest(path: str) -> str | None:
    """Le répertoire dont `path` est le manifeste (jamais la racine, qui n'a pas de nom
    affiché), ou None."""
    folder, _, name = path[len(_PREFIX) :].rpartition("/")
    if name != DIRECTORY_MANIFEST or not folder or not is_valid_directory(folder):
        return None
    return folder


def file_part(path: str, data: bytes) -> dict[str, Any] | None:
    """Ce que l'index garde d'un fichier de `documentation/` (voir le module) : la part
    qu'il porte (`part`), l'identité du document ou du répertoire (`id`), s'il se lit
    (`readable`) et ce que la liste en montre. None pour un fichier qui n'est ni celui
    d'un document ni le manifeste d'un répertoire (un autre genre de fichier, un nom qui
    n'est pas un slug, un répertoire au nom invalide ou trop profond)."""
    if not path.startswith(_PREFIX):
        return None
    text = _text(data)
    directory = _directory_of_manifest(path)
    if directory is not None:
        title = parse_directory(text) if text is not None else None
        return {
            "part": PART_DIRECTORY,
            "id": directory,
            "readable": title is not None,
            "title": title or "",
        }
    doc_id = document_of_path(path)
    if doc_id is None:
        return None
    part = next(p for suffix, p in _PARTS.items() if path.endswith(suffix))
    found: dict[str, Any] = {"part": part, "id": doc_id, "readable": text is not None}
    if part == PART_MARKDOWN:
        found["title"] = markdown_title(text) if text is not None else ""
    elif part == PART_ANNEX:
        origin = parse_annex(text) if text is not None else None
        found.update(readable=origin is not None, origin=origin.mapping() if origin else None)
    else:
        link = parse_link(text) if text is not None else None
        title, url = link if link is not None else ("", "")
        found.update(readable=link is not None, title=title, url=url)
    return found


def file_facts(path: str, data: bytes) -> dict[str, Any] | None:
    """Le fait `documentation` d'un fichier de l'espace Documentation (`file_part`) ; None
    pour les autres fichiers."""
    part = file_part(path, data)
    return None if part is None else {FACT: part}


def _origin(value: Any) -> Origin | None:
    if not isinstance(value, dict):
        return None
    return Origin(
        source=str(value.get(ORIGIN_SOURCE) or ""),
        path=str(value.get(ORIGIN_PATH) or ""),
        checksum=str(value.get(ORIGIN_CHECKSUM) or ""),
    )


def _directories(files: Files) -> set[str]:
    """Les répertoires de l'arborescence : ceux qu'un parcours du disque atteint, de slug
    en slug, sur `MAX_DEPTH` niveaux au plus (un nom invalide arrête la descente)."""
    out: set[str] = set()
    for path in files:
        if not path.startswith(_PREFIX):
            continue
        here = ""
        for name in path[len(_PREFIX) :].split("/")[:-1][:MAX_DEPTH]:
            if not is_valid_slug(name):
                break
            here = join_id(here, name)
            out.add(here)
    return out


def tree_from_index(files: Files) -> Tree:
    """L'arborescence de `documentation/` telle que `read_tree` la lit sur le disque,
    reconstruite depuis l'index d'une vue (chemin → empreinte, faits) : mêmes répertoires,
    mêmes documents (nature, titre, liaison, URL), dans le même ordre. Les problèmes de
    lecture ne sont pas refaits ici : la validation avant publication les signale
    (`documentation/rules.py`)."""
    parts: dict[str, dict[str, tuple[str, dict[str, Any]]]] = {}
    titles: dict[str, str] = {}
    for path, (_blob, facts) in files.items():
        part = (facts or {}).get(FACT)
        if not isinstance(part, dict):
            continue
        if part.get("part") == PART_DIRECTORY:
            titles[str(part.get("id"))] = str(part.get("title") or "")
        else:
            parts.setdefault(str(part.get("id")), {})[str(part.get("part"))] = (path, part)
    tree = Tree()
    for dir_id in _directories(files):
        slug = dir_id.rpartition("/")[2]
        tree.directories.append(Directory(dir_id, titles.get(dir_id) or slug, dir_id in titles))
    for doc_id, found in parts.items():
        slug = split_id(doc_id)[1]
        markdown, annex, link = (found.get(p) for p in (PART_MARKDOWN, PART_ANNEX, PART_LINK))
        if markdown is not None:
            title = str(markdown[1].get("title") or "") or slug
            if annex is None:
                tree.documents.append(Document(doc_id, NATURE_LOCAL, title, markdown[0]))
                continue
            origin = _origin(annex[1].get("origin"))
            tree.documents.append(
                Document(doc_id, NATURE_RAW_COPY, title, markdown[0], annex=annex[0], origin=origin)
            )
        elif link is not None:
            title = str(link[1].get("title") or "") or slug
            url = str(link[1].get("url") or "")
            tree.documents.append(Document(doc_id, NATURE_LINK, title, link[0], url=url))
    tree.directories.sort(key=lambda d: d.id.split("/"))
    tree.documents.sort(key=lambda d: d.id.split("/"))
    return tree
