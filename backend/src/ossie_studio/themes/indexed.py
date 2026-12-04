"""Les thèmes dans l'index des documents (ticket docflow 12843b76, epic « Thèmes — des
répertoires thématiques de raccourcis vers la cartographie et la documentation »).

Le répertoire d'un thème (`themes/<slug>/`, `format.py`) range deux genres de fichiers,
chacun indexé comme un document (`doc_index/extract.py`) :

- son **manifeste** (`manifest.yaml`) : le document `theme` de son slug ;
- un **document local** (`<document>.md`) : le document `theme_document` du thème et de
  son slug dans le thème.

Comme pour l'espace Documentation (ticket e00feca5), l'index garde ce que la liste des
documents lit de chaque fichier (`file_facts`), fonction du seul fichier :

- le manifeste : le thème tel que le service le lit (`parse_manifest`) — label,
  description et références, dans l'ordre du format ;
- un document local : son titre (premier titre de niveau 1), jamais son texte.

Ce qui ne se lit pas dans un seul fichier se calcule à la lecture, sur les fichiers de la
vue : un Markdown accompagné d'une annexe (`<document>.extend.yaml`) est une copie de raw,
pas un document local d'un thème (`format._local`). L'existence d'un élément référencé non
plus : une référence cassée se lit avec le thème, et la validation avant publication la
signale (`rules.py`).
"""

from __future__ import annotations

from typing import Any

from ossie_studio.documentation.format import (
    ANNEX_SUFFIX,
    DOC_SUFFIX,
    NATURE_LOCAL,
    Document,
    annex_file,
    markdown_title,
)
from ossie_studio.repo_files import Files
from ossie_studio.slugs import is_valid_slug
from ossie_studio.themes.format import (
    ID_KEY,
    MANIFEST,
    THEMES_DIR,
    TYPE_KEY,
    Reference,
    Theme,
    ThemeError,
    _sort_key,
    parse_manifest,
    theme_dir,
)

FACT = "theme"
# La part d'un thème que porte un fichier.
PART_MANIFEST = "manifest"
PART_DOCUMENT = "document"

_PREFIX = f"{THEMES_DIR}/"


def _text(data: bytes) -> str | None:
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _manifest_part(slug: str, data: bytes) -> dict[str, Any]:
    text = _text(data)
    try:
        if text is None:
            raise ThemeError("theme_unreadable", slug=slug)
        theme, _problems = parse_manifest(slug, text)
    except ThemeError:
        return {"part": PART_MANIFEST, "slug": slug, "readable": False}
    return {
        "part": PART_MANIFEST,
        "slug": slug,
        "readable": True,
        "label": theme.label,
        "description": theme.description,
        "references": [r.mapping() for r in theme.references],
    }


def file_part(path: str, data: bytes) -> dict[str, Any] | None:
    """Ce que l'index garde d'un fichier du répertoire d'un thème (voir le module) : la
    part qu'il porte (`part`), le slug du thème (`slug`), s'il se lit (`readable`) et ce
    que la liste en montre. None pour un fichier qui n'est ni le manifeste d'un thème ni
    un Markdown à plat dans son répertoire (un répertoire qui n'est pas un slug, un
    sous-répertoire, un fichier d'un autre genre ou au nom invalide)."""
    if not path.startswith(_PREFIX):
        return None
    slug, _sep, name = path[len(_PREFIX) :].partition("/")
    if not is_valid_slug(slug) or not name or "/" in name:
        return None
    if name == MANIFEST:
        return _manifest_part(slug, data)
    if name.endswith(ANNEX_SUFFIX) or not name.endswith(DOC_SUFFIX):
        return None
    document = name[: -len(DOC_SUFFIX)]
    if not is_valid_slug(document):
        return None
    text = _text(data)
    return {
        "part": PART_DOCUMENT,
        "slug": slug,
        "document": document,
        "readable": text is not None,
        "title": markdown_title(text) if text is not None else "",
    }


def file_facts(path: str, data: bytes) -> dict[str, Any] | None:
    """Le fait `theme` d'un fichier du répertoire d'un thème (`file_part`) ; None pour les
    autres fichiers."""
    part = file_part(path, data)
    return None if part is None else {FACT: part}


def references_of(part: dict[str, Any]) -> tuple[Reference, ...]:
    """Les références que garde le fait d'un manifeste, dans l'ordre du format."""
    found = part.get("references")
    return tuple(
        Reference(str(r.get(TYPE_KEY) or ""), str(r.get(ID_KEY) or ""))
        for r in (found if isinstance(found, list) else [])
        if isinstance(r, dict)
    )


def _parts(files: Files, wanted: str) -> list[tuple[str, dict[str, Any]]]:
    out = []
    for path, (_blob, facts) in files.items():
        part = (facts or {}).get(FACT)
        if isinstance(part, dict) and part.get("part") == wanted:
            out.append((path, part))
    return out


def themes_from_index(files: Files) -> list[Theme]:
    """Les thèmes tels que `read_themes` les lit sur le disque, reconstruits depuis l'index
    d'une vue (chemin → empreinte, faits) : mêmes thèmes, dans le même ordre. Un manifeste
    illisible n'est pas un thème. Les problèmes de lecture ne sont pas refaits ici : la
    validation avant publication les signale (`themes/rules.py`)."""
    out = [
        Theme(
            slug=str(part.get("slug")),
            label=str(part.get("label") or "") or str(part.get("slug")),
            description=str(part.get("description") or ""),
            references=references_of(part),
        )
        for _path, part in _parts(files, PART_MANIFEST)
        if part.get("readable")
    ]
    return sorted(out, key=_sort_key)


def local_documents_from_index(files: Files) -> dict[str, list[Document]]:
    """Par thème, ses documents locaux tels que `local_documents` les lit sur le disque
    (identité : le slug dans le thème ; titre ; fichier), triés par slug. Un Markdown
    accompagné d'une annexe est une copie de raw : pas un document local d'un thème. Un
    répertoire sans manifeste n'est pas écarté ici : c'est à qui lit de dire si le thème
    existe."""
    out: dict[str, list[Document]] = {}
    for path, part in _parts(files, PART_DOCUMENT):
        slug, document = str(part.get("slug")), str(part.get("document"))
        if annex_file(document, theme_dir(slug)) in files:
            continue
        title = str(part.get("title") or "") or document
        out.setdefault(slug, []).append(Document(document, NATURE_LOCAL, title, path))
    for found in out.values():
        found.sort(key=lambda d: d.id)
    return out
