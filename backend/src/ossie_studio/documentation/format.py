"""Format et rangement des documents de l'espace Documentation (enabler docflow e51e0eab,
epic « Documentation — un espace unique pour les documents » 7609b4d5).

Décisions de Gael (4 décembre 2026) :

- un répertoire dédié **`documentation/`** dans le dépôt de l'espace, où les utilisateurs
  créent leurs propres sous-répertoires ;
- trois **natures** de document : **local** (écrit par un utilisateur), **copie de raw**
  (copie en lecture seule d'un document trouvé dans une source, qui garde la liaison avec
  l'original), **lien externe** (un titre et une URL, rien d'autre) ;
- les métadonnées hors contenu suivent la convention des annexes `.extend.yaml` ;
- la documentation des contrats et des propriétés **reste où elle est** : rien n'est
  déplacé ni recopié ici.

```
documentation/<chemin>/
  repertoire.yaml           ← facultatif : le nom affiché du répertoire (`titre`)
  <slug>.md                 ← document local : du Markdown, rien d'autre
  <slug>.md                 ← copie de raw : le Markdown copié…
  <slug>.extend.yaml        ← … et son annexe : la liaison avec l'original
  <slug>.link.yaml          ← lien externe : `titre` et `url`
```

**La nature se lit dans les noms de fichiers**, sans ouvrir le contenu : un `.link.yaml`
est un lien externe ; un `.md` accompagné de son annexe est une copie de raw ; un `.md`
seul est un document local.

**Identité** : le chemin du document depuis `documentation/`, sans extension
(`architecture/guide`). Chaque segment est un slug (minuscules, chiffres, tirets) : le
nom du fichier et des répertoires sur le disque. Un répertoire garde son slug quand on
change son nom affiché ; dans un répertoire, un slug ne désigne qu'un document, quelle
que soit sa nature.

**Titre** : celui d'un lien est écrit dans son fichier ; celui d'un document Markdown est
son premier titre de niveau 1 (`# …`), à défaut son slug. Le fichier `.md` ne contient
rien de propre à Ossie et reste lisible par n'importe quel outil.

**Annexe d'une copie de raw** (`version: 1`) :

```
origine:
  source: <slug de la source>
  chemin: <chemin du Markdown dans le dépôt de la source>
  empreinte: <sha256 de la version copiée>
```

`source` et `chemin` désignent l'objet raw d'origine comme le fait un document de contrat
marqué depuis raw (`contrats/format.py`) ; raw vit en base, par espace
(`raw_objects`, epic « Raw hors du dépôt de travail ») : la liaison se vérifie contre le
catalogue `RawContracts` (`origin_state`). L'original a **changé** quand son empreinte en
base n'est plus celle de la copie ; il a **disparu** quand l'objet n'est plus dans raw ou
que la source n'est plus dans la vue. La copie reste lisible dans tous les cas. Sans
catalogue (hors portée), l'état est **inconnu**, jamais « disparu ».

Les contrôles se font à la lecture, chacun avec le fichier en cause (`Tree.problems`) ;
un fichier que rien ne reconnaît est signalé, jamais supprimé. Les fonctions prennent le
répertoire de base (`base`) : les documents locaux à un thème (epic « Thèmes ») reprennent
ce format sous `themes/<slug>/`.

Écriture déterministe : même document, mêmes octets.
"""

from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import urlsplit

import yaml

from ossie_studio.contrats.format import source_known
from ossie_studio.contrats.raw import RawContracts
from ossie_studio.parsers.markdown import DOCS_DIR
from ossie_studio.referentiels.model import dump_model
from ossie_studio.slugs import is_valid_slug
from ossie_studio.sources.paths import is_valid_source_slug
from ossie_studio.tree_guard import (
    crosses_link,
    is_plain_dir,
    is_plain_file,
    read_plain_text,
)

DOCUMENTATION_DIR = "documentation"
DOC_SUFFIX = ".md"
ANNEX_SUFFIX = ".extend.yaml"
LINK_SUFFIX = ".link.yaml"
DIRECTORY_MANIFEST = "repertoire.yaml"
ANNEX_VERSION = 1
# Répertoires imbriqués, au plus : un garde-fou, pas une limite d'usage.
MAX_DEPTH = 8
TITLE_MAX_LENGTH = 200
URL_MAX_LENGTH = 2048

# Les natures d'un document. « Local au thème » viendra avec l'epic Thèmes.
NATURE_LOCAL = "local"
NATURE_RAW_COPY = "raw_copy"
NATURE_LINK = "link"
NATURES = (NATURE_LOCAL, NATURE_RAW_COPY, NATURE_LINK)

# L'état de l'original d'une copie de raw.
ORIGIN_CURRENT = "current"  # l'original est celui qu'on a copié
ORIGIN_CHANGED = "changed"  # l'original a changé depuis la copie
ORIGIN_MISSING = "missing"  # l'original n'existe plus (ou la liaison est illisible)
ORIGIN_UNKNOWN = "unknown"  # raw n'est pas connu ici : on ne dit rien

# Les clés des fichiers d'Ossie.
TITLE_KEY = "titre"
URL_KEY = "url"
VERSION_KEY = "version"
ORIGIN_KEY = "origine"
ORIGIN_SOURCE = "source"
ORIGIN_PATH = "chemin"
ORIGIN_CHECKSUM = "empreinte"

_H1 = re.compile(r"^#[ \t]+(.+?)[ \t]*#*[ \t]*$")
_FENCE = re.compile(r"^ {0,3}(```|~~~)")


# --- Modèle ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Origin:
    """La liaison d'une copie avec son original : la source, le chemin du Markdown dans
    le dépôt de la source et l'empreinte (sha256) de la version copiée."""

    source: str
    path: str
    checksum: str

    @property
    def raw_rel(self) -> str:
        """Le chemin de l'original dans le raw de la source (`docs/<chemin>`)."""
        return f"{DOCS_DIR}/{self.path}"

    def is_valid(self) -> bool:
        return (
            is_valid_source_slug(self.source)
            and bool(self.path)
            and not self.path.startswith("/")
            and ".." not in PurePosixPath(self.path).parts
            and bool(self.checksum)
        )

    def mapping(self) -> dict[str, str]:
        return {
            ORIGIN_SOURCE: self.source,
            ORIGIN_PATH: self.path,
            ORIGIN_CHECKSUM: self.checksum,
        }


@dataclass(frozen=True)
class Document:
    """Un document de l'arborescence : son identité (`<répertoire>/<slug>`), sa nature, son
    titre et ses fichiers (chemins depuis la racine du dépôt). `origin` : la liaison d'une
    copie de raw (None si son annexe ne se lit pas) ; `url` : l'adresse d'un lien."""

    id: str
    nature: str
    title: str
    file: str
    annex: str = ""
    origin: Origin | None = None
    url: str = ""

    @property
    def directory(self) -> str:
        return split_id(self.id)[0]

    @property
    def slug(self) -> str:
        return split_id(self.id)[1]

    @property
    def files(self) -> tuple[str, ...]:
        return (self.file, self.annex) if self.annex else (self.file,)

    @property
    def readonly(self) -> bool:
        """Une copie de raw ne s'édite pas : elle se rafraîchit depuis son original."""
        return self.nature == NATURE_RAW_COPY


@dataclass(frozen=True)
class Directory:
    """Un répertoire créé par un utilisateur : son chemin depuis la base, son nom affiché
    (son slug à défaut) et le fait qu'il porte un manifeste."""

    id: str
    title: str
    declared: bool = False

    @property
    def parent(self) -> str:
        return self.id.rpartition("/")[0]

    @property
    def slug(self) -> str:
        return self.id.rpartition("/")[2]


@dataclass(frozen=True)
class DocProblem:
    """Un problème vu à la lecture : le fichier en cause, un code stable et ses arguments,
    traduits par l'écran."""

    path: str
    code: str
    args: dict[str, str] = field(default_factory=dict)

    def payload(self) -> dict[str, object]:
        return {"path": self.path, "code": self.code, "args": dict(self.args)}


class DocumentationError(Exception):
    """Une écriture refusée, ou un document introuvable : un code stable et ses arguments."""

    def __init__(self, code: str, **args: str) -> None:
        super().__init__(code)
        self.code = code
        self.args_dict = args


@dataclass
class Tree:
    """L'arborescence lue : répertoires et documents triés par identité, et les problèmes
    vus à la lecture."""

    directories: list[Directory] = field(default_factory=list)
    documents: list[Document] = field(default_factory=list)
    problems: list[DocProblem] = field(default_factory=list)

    def get(self, doc_id: str) -> Document | None:
        return next((d for d in self.documents if d.id == doc_id), None)

    def directory(self, dir_id: str) -> Directory | None:
        return next((d for d in self.directories if d.id == dir_id), None)

    def problems_of(self, document: Document) -> list[DocProblem]:
        return [p for p in self.problems if p.path in document.files]


# --- Identités et chemins (toujours déduits de l'identité, jamais choisis) ---------------


def split_id(doc_id: str) -> tuple[str, str]:
    """(répertoire, slug) d'une identité `<répertoire>/<slug>` ; le répertoire est vide à
    la racine."""
    directory, _, slug = doc_id.rpartition("/")
    return directory, slug


def join_id(directory: str, slug: str) -> str:
    return f"{directory}/{slug}" if directory else slug


def is_valid_directory(directory: str) -> bool:
    """La racine (vide), ou des slugs séparés par `/`, sur `MAX_DEPTH` niveaux au plus."""
    if not directory:
        return True
    parts = directory.split("/")
    return len(parts) <= MAX_DEPTH and all(is_valid_slug(p) for p in parts)


def is_valid_id(doc_id: str) -> bool:
    directory, slug = split_id(doc_id)
    return (
        is_valid_slug(slug)
        and is_valid_directory(directory)
        and join_id(directory, slug) == doc_id  # « /guide » n'est pas « guide »
    )


def _join(base: str, rel: str) -> str:
    return f"{base}/{rel}" if rel else base


def document_file(doc_id: str, base: str = DOCUMENTATION_DIR) -> str:
    return f"{base}/{doc_id}{DOC_SUFFIX}"


def annex_file(doc_id: str, base: str = DOCUMENTATION_DIR) -> str:
    return f"{base}/{doc_id}{ANNEX_SUFFIX}"


def link_file(doc_id: str, base: str = DOCUMENTATION_DIR) -> str:
    return f"{base}/{doc_id}{LINK_SUFFIX}"


def directory_manifest(dir_id: str, base: str = DOCUMENTATION_DIR) -> str:
    return f"{_join(base, dir_id)}/{DIRECTORY_MANIFEST}"


def document_of_path(path: str, base: str = DOCUMENTATION_DIR) -> str | None:
    """L'identité du document dont `path` (depuis la racine du dépôt) est un fichier, ou
    None : un autre fichier, ou un nom qui n'est pas celui d'un document."""
    prefix = f"{base}/"
    if not path.startswith(prefix):
        return None
    rel = path[len(prefix) :]
    for suffix in (ANNEX_SUFFIX, LINK_SUFFIX, DOC_SUFFIX):
        if rel.endswith(suffix):
            doc_id = rel[: -len(suffix)]
            return doc_id if is_valid_id(doc_id) else None
    return None


# --- Titre et adresse ----------------------------------------------------------------------


def markdown_title(text: str) -> str:
    """Le premier titre de niveau 1 du Markdown (hors blocs de code), vide s'il n'y en a
    pas."""
    fenced = False
    for line in text.splitlines():
        if _FENCE.match(line):
            fenced = not fenced
            continue
        if fenced:
            continue
        found = _H1.match(line)
        if found:
            return found.group(1).strip()
    return ""


def is_valid_url(url: str) -> bool:
    """Une adresse `http(s)://` avec un hôte, sans blanc."""
    if not url or len(url) > URL_MAX_LENGTH or any(c.isspace() for c in url):
        return False
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and bool(host)


# --- Lecture des fichiers ---------------------------------------------------------------------


def _text(value: Any) -> str:
    if value is None or isinstance(value, (dict, list)):
        return ""
    return str(value)


def _mapping(text: str) -> dict[str, Any] | None:
    """Le YAML d'un fichier d'Ossie, s'il se lit et que c'est un objet (un fichier vide en
    est un, sans clé)."""
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError:
        return None
    if data is None:
        return {}
    return data if isinstance(data, dict) else None


def _read(root: Path, rel: str) -> str | None:
    """Le texte d'un fichier, None s'il manque, n'est pas en UTF-8, ou n'est atteint
    qu'à travers un lien symbolique (jamais suivi, ticket 15e80eea : `tree_guard`)."""
    try:
        return read_plain_text(root, root / rel)
    except (OSError, UnicodeDecodeError):
        return None


def parse_annex(text: str) -> Origin | None:
    """La liaison écrite dans l'annexe d'une copie, None si elle ne s'y lit pas (YAML
    illisible, version inconnue, origine absente ou incomplète)."""
    data = _mapping(text)
    if data is None or data.get(VERSION_KEY, ANNEX_VERSION) != ANNEX_VERSION:
        return None
    raw = data.get(ORIGIN_KEY)
    if not isinstance(raw, dict):
        return None
    origin = Origin(
        source=_text(raw.get(ORIGIN_SOURCE)).strip(),
        path=_text(raw.get(ORIGIN_PATH)).strip(),
        checksum=_text(raw.get(ORIGIN_CHECKSUM)).strip(),
    )
    return origin if origin.is_valid() else None


def dump_annex(origin: Origin) -> str:
    return dump_model({VERSION_KEY: ANNEX_VERSION, ORIGIN_KEY: origin.mapping()})


def parse_link(text: str) -> tuple[str, str] | None:
    """(titre, url) d'un lien externe, sans les contrôler ; None pour un fichier illisible."""
    data = _mapping(text)
    if data is None:
        return None
    return _text(data.get(TITLE_KEY)).strip(), _text(data.get(URL_KEY)).strip()


def dump_link(title: str, url: str) -> str:
    return dump_model({TITLE_KEY: title, URL_KEY: url})


def dump_directory(title: str) -> str:
    return dump_model({TITLE_KEY: title})


def parse_directory(text: str) -> str | None:
    """Le nom affiché écrit dans le manifeste d'un répertoire (vide s'il n'en donne pas),
    None pour un manifeste illisible. Ce que l'index des documents en lit (ticket
    e00feca5), fonction du seul fichier."""
    data = _mapping(text)
    return None if data is None else _text(data.get(TITLE_KEY)).strip()


def _directory_title(root: Path, base: str, dir_id: str) -> tuple[str, bool, bool]:
    """(nom affiché, a un manifeste, manifeste lisible) d'un répertoire."""
    slug = dir_id.rpartition("/")[2]
    manifest = directory_manifest(dir_id, base)
    if not is_plain_file(root, root / manifest):
        return slug, False, True
    text = _read(root, manifest)
    data = _mapping(text) if text is not None else None
    if data is None:
        return slug, True, False
    return _text(data.get(TITLE_KEY)).strip() or slug, True, True


# --- Lecture de l'arborescence ------------------------------------------------------------


def _link_document(root: Path, doc_id: str, file: str, out: Tree) -> Document:
    slug = split_id(doc_id)[1]
    text = _read(root, file)
    found = parse_link(text) if text is not None else None
    if found is None:
        out.problems.append(DocProblem(file, "documentation_link_unreadable", {"id": doc_id}))
        return Document(doc_id, NATURE_LINK, slug, file)
    title, url = found
    if not title:
        out.problems.append(DocProblem(file, "documentation_link_title_missing", {"id": doc_id}))
    if not is_valid_url(url):
        out.problems.append(
            DocProblem(file, "documentation_link_url_invalid", {"id": doc_id, "url": url})
        )
    return Document(doc_id, NATURE_LINK, title or slug, file, url=url)


def _markdown_document(root: Path, doc_id: str, file: str, annex: str, out: Tree) -> Document:
    slug = split_id(doc_id)[1]
    text = _read(root, file)
    if text is None:
        out.problems.append(DocProblem(file, "documentation_unreadable", {"id": doc_id}))
    title = (markdown_title(text) if text is not None else "") or slug
    if not annex:
        return Document(doc_id, NATURE_LOCAL, title, file)
    annex_text = _read(root, annex)
    origin = parse_annex(annex_text) if annex_text is not None else None
    if origin is None:
        out.problems.append(DocProblem(annex, "documentation_annex_invalid", {"id": doc_id}))
    return Document(doc_id, NATURE_RAW_COPY, title, file, annex=annex, origin=origin)


def _walk(root: Path, base: str, dir_id: str, reserved: frozenset[str], out: Tree) -> None:
    here = _join(base, dir_id)
    try:
        entries = sorted(root.joinpath(here).iterdir(), key=lambda p: p.name)
    except OSError:
        return
    depth = len(dir_id.split("/")) if dir_id else 0
    stems: dict[str, dict[str, str]] = {}
    for entry in entries:
        name = entry.name
        rel = f"{here}/{name}"
        if name.startswith(".") or entry.is_symlink():
            continue
        if entry.is_dir():
            if not is_valid_slug(name) or depth >= MAX_DEPTH:
                code = (
                    "documentation_directory_too_deep"
                    if is_valid_slug(name)
                    else "documentation_directory_name_invalid"
                )
                out.problems.append(DocProblem(rel, code, {"name": name}))
                continue
            child = join_id(dir_id, name)
            title, declared, readable = _directory_title(root, base, child)
            if not readable:
                out.problems.append(
                    DocProblem(
                        directory_manifest(child, base),
                        "documentation_directory_unreadable",
                        {"id": child},
                    )
                )
            out.directories.append(Directory(child, title, declared))
            _walk(root, base, child, frozenset(), out)
            continue
        if name == DIRECTORY_MANIFEST or name in reserved:
            continue
        suffix = next((s for s in (ANNEX_SUFFIX, LINK_SUFFIX, DOC_SUFFIX) if name.endswith(s)), "")
        stem = name[: -len(suffix)] if suffix else ""
        if not suffix:
            out.problems.append(DocProblem(rel, "documentation_file_unknown", {"name": name}))
        elif not is_valid_slug(stem):
            out.problems.append(DocProblem(rel, "documentation_name_invalid", {"name": name}))
        else:
            stems.setdefault(stem, {})[suffix] = rel
    for stem, files in stems.items():
        doc_id = join_id(dir_id, stem)
        markdown, annex, link = (files.get(s, "") for s in (DOC_SUFFIX, ANNEX_SUFFIX, LINK_SUFFIX))
        if markdown:
            out.documents.append(_markdown_document(root, doc_id, markdown, annex, out))
            if link:
                # Un slug ne désigne qu'un document : le Markdown l'emporte.
                out.problems.append(
                    DocProblem(link, "documentation_slug_duplicate", {"id": doc_id})
                )
            continue
        if annex:
            out.problems.append(DocProblem(annex, "documentation_annex_orphan", {"id": doc_id}))
        if link:
            out.documents.append(_link_document(root, doc_id, link, out))


def read_tree(
    root: Path, base: str = DOCUMENTATION_DIR, reserved: frozenset[str] = frozenset()
) -> Tree:
    """L'arborescence de `base` : répertoires, documents (nature, titre, liaison) et
    problèmes ; un répertoire absent rend une arborescence vide. `reserved` : des noms de
    fichiers de la racine de `base` qui ne sont pas des documents (le manifeste d'un
    thème)."""
    out = Tree()
    # Un `documentation` (ou un dossier de thème) qui est lui-même un lien n'est pas
    # parcouru : ses fichiers seraient ceux d'un dossier du serveur (ticket 15e80eea).
    if not is_plain_dir(root, root / base):
        return out
    _walk(root, base, "", reserved, out)
    out.directories.sort(key=lambda d: d.id.split("/"))
    out.documents.sort(key=lambda d: d.id.split("/"))
    return out


def find_document(root: Path, doc_id: str, base: str = DOCUMENTATION_DIR) -> Document | None:
    """Le document d'identité `doc_id`, lu seul (sans parcourir l'arborescence), ou None."""
    if not is_valid_id(doc_id):
        return None
    out = Tree()
    markdown, annex, link = (
        document_file(doc_id, base),
        annex_file(doc_id, base),
        link_file(doc_id, base),
    )
    # Lecture par identité, sans passer par `_walk` qui écarte les liens : la même règle
    # s'applique ici, répertoires parents compris (ticket 15e80eea).
    if is_plain_file(root, root / markdown):
        has_annex = is_plain_file(root, root / annex)
        return _markdown_document(root, doc_id, markdown, annex if has_annex else "", out)
    if is_plain_file(root, root / link):
        return _link_document(root, doc_id, link, out)
    return None


def read_document(root: Path, doc_id: str, base: str = DOCUMENTATION_DIR) -> tuple[Document, str]:
    """Le document et son texte Markdown (vide pour un lien externe). Lève
    DocumentationError « documentation_not_found », ou « documentation_unreadable » pour
    un Markdown qui n'est pas en UTF-8."""
    document = find_document(root, doc_id, base)
    if document is None:
        raise DocumentationError("documentation_not_found", id=doc_id)
    if document.nature == NATURE_LINK:
        return document, ""
    text = _read(root, document.file)
    if text is None:
        raise DocumentationError("documentation_unreadable", id=doc_id)
    return document, text


def origin_state(root: Path, origin: Origin | None, raw: RawContracts | None) -> str:
    """L'état de l'original d'une copie de raw : `current`, `changed`, `missing`, ou
    `unknown` quand raw n'est pas connu ici (`raw` None). Une liaison illisible
    (`origin` None) a perdu son original."""
    if origin is None:
        return ORIGIN_MISSING
    if raw is None:
        return ORIGIN_UNKNOWN
    # Une source en attente de publication (ticket 15183a72) n'a pas disparu : son raw
    # est en base, la copie se compare à lui.
    if not source_known(root, raw, origin.source):
        return ORIGIN_MISSING
    checksum = raw.checksum(origin.source, origin.raw_rel)
    if checksum is None:
        return ORIGIN_MISSING
    return ORIGIN_CURRENT if checksum == origin.checksum else ORIGIN_CHANGED


# --- Écritures (déterministes, dans la copie de travail du brouillon) ---------------------


def _plain(root: Path, rel: str) -> Path:
    """Le chemin à écrire ou à déplacer. Règle de sécurité (ticket 15e80eea) : un chemin
    qui passe par un lien symbolique du dépôt (le fichier, ou un répertoire parent) ferait
    écrire dans un dossier du serveur ; il est refusé, jamais suivi."""
    target = root / rel
    if crosses_link(root, target):
        raise DocumentationError("draft_path_invalid")
    return target


def _write(root: Path, rel: str, content: str) -> None:
    target = _plain(root, rel)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")


def _checked_id(doc_id: str) -> str:
    if not is_valid_id(doc_id):
        raise DocumentationError("documentation_id_invalid", id=doc_id)
    return doc_id


def _taken(root: Path, doc_id: str, base: str) -> bool:
    """Le slug est pris dans son répertoire, par un document de n'importe quelle nature
    (ou par une annexe restée seule, qui ferait d'un nouveau Markdown une copie)."""
    # Un lien n'occupe pas le slug : répondre « pris » dirait si sa cible existe sur le
    # serveur. L'écriture qui suit le refuse (`_plain`).
    return any(
        is_plain_file(root, root / f(doc_id, base))
        for f in (document_file, annex_file, link_file)
    )


def _existing(root: Path, doc_id: str, base: str) -> Document:
    document = find_document(root, _checked_id(doc_id), base)
    if document is None:
        raise DocumentationError("documentation_not_found", id=doc_id)
    return document


def _keep_directory(root: Path, base: str, dir_id: str) -> None:
    """Un répertoire vidé reste dans l'arborescence : Git ne garde pas un répertoire vide,
    son manifeste le fait exister."""
    if not dir_id:
        return
    folder = root / _join(base, dir_id)
    if is_plain_dir(root, folder) and not any(folder.iterdir()):
        _write(root, directory_manifest(dir_id, base), dump_directory(dir_id.rpartition("/")[2]))


def save_local(
    root: Path, doc_id: str, text: str, *, create: bool, base: str = DOCUMENTATION_DIR
) -> Document:
    """Écrit un document local (son Markdown) et rend le document écrit. Refuse
    (DocumentationError, rien d'écrit) une identité invalide, un slug déjà pris à la
    création, un document introuvable à la modification, une copie de raw (lecture seule)
    ou un lien externe (ce n'est pas du Markdown)."""
    _checked_id(doc_id)
    if create:
        if _taken(root, doc_id, base):
            raise DocumentationError("documentation_document_exists", id=doc_id)
    else:
        document = _existing(root, doc_id, base)
        if document.nature == NATURE_RAW_COPY:
            raise DocumentationError("documentation_readonly", id=doc_id)
        if document.nature != NATURE_LOCAL:
            raise DocumentationError("documentation_nature_mismatch", id=doc_id)
    _write(root, document_file(doc_id, base), text)
    return _existing(root, doc_id, base)


def save_link(
    root: Path,
    doc_id: str,
    title: str,
    url: str,
    *,
    create: bool,
    base: str = DOCUMENTATION_DIR,
) -> Document:
    """Écrit un lien externe (titre et URL) et rend le document écrit. Refuse un titre
    vide ou trop long, une URL vide ou invalide (`http(s)://` avec un hôte), un slug déjà
    pris à la création, un document qui n'est pas un lien à la modification."""
    _checked_id(doc_id)
    title, url = title.strip(), url.strip()
    if not title:
        raise DocumentationError("documentation_link_title_missing", id=doc_id)
    if len(title) > TITLE_MAX_LENGTH:
        raise DocumentationError("documentation_title_too_long", id=doc_id)
    if not is_valid_url(url):
        raise DocumentationError("documentation_link_url_invalid", id=doc_id, url=url)
    if create:
        if _taken(root, doc_id, base):
            raise DocumentationError("documentation_document_exists", id=doc_id)
    elif _existing(root, doc_id, base).nature != NATURE_LINK:
        raise DocumentationError("documentation_nature_mismatch", id=doc_id)
    _write(root, link_file(doc_id, base), dump_link(title, url))
    return _existing(root, doc_id, base)


def save_raw_copy(
    root: Path,
    doc_id: str,
    origin: Origin,
    text: str,
    *,
    create: bool,
    base: str = DOCUMENTATION_DIR,
) -> Document:
    """Écrit une copie de raw : le Markdown copié et l'annexe qui garde la liaison
    (source, chemin, empreinte de la version copiée). `create` faux : rafraîchit une copie
    existante depuis son original (contenu et liaison remplacés). Refuse une liaison
    incomplète, un slug déjà pris à la création, un document qui n'est pas une copie au
    rafraîchissement."""
    _checked_id(doc_id)
    if not origin.is_valid():
        raise DocumentationError("documentation_origin_invalid", id=doc_id)
    if create:
        if _taken(root, doc_id, base):
            raise DocumentationError("documentation_document_exists", id=doc_id)
    elif _existing(root, doc_id, base).nature != NATURE_RAW_COPY:
        raise DocumentationError("documentation_not_raw_copy", id=doc_id)
    _write(root, document_file(doc_id, base), text)
    _write(root, annex_file(doc_id, base), dump_annex(origin))
    return _existing(root, doc_id, base)


def delete_document(root: Path, doc_id: str, base: str = DOCUMENTATION_DIR) -> None:
    """Supprime le document : tous ses fichiers (marqués supprimés dans le brouillon). Le
    répertoire qu'il laisse vide reste."""
    document = _existing(root, doc_id, base)
    for rel in document.files:
        (root / rel).unlink()
    _keep_directory(root, base, document.directory)


def move_document(
    root: Path, doc_id: str, directory: str, base: str = DOCUMENTATION_DIR
) -> Document:
    """Déplace le document dans un autre répertoire (vide : la racine) et rend le document
    déplacé : même slug, même nature, même liaison. Refuse un répertoire invalide ou
    absent, ou un slug déjà pris à l'arrivée."""
    document = _existing(root, doc_id, base)
    if not is_valid_directory(directory):
        raise DocumentationError("documentation_directory_invalid", directory=directory)
    if directory and not is_plain_dir(root, root / _join(base, directory)):
        raise DocumentationError("documentation_directory_not_found", directory=directory)
    if directory == document.directory:
        return document
    moved = join_id(directory, document.slug)
    if _taken(root, moved, base):
        raise DocumentationError("documentation_document_exists", id=moved)
    for rel in document.files:
        target = _plain(root, f"{_join(base, directory)}/{PurePosixPath(rel).name}")
        target.parent.mkdir(parents=True, exist_ok=True)
        (root / rel).rename(target)
    _keep_directory(root, base, document.directory)
    return _existing(root, moved, base)


# --- Répertoires ---------------------------------------------------------------------------


def _checked_directory(dir_id: str) -> str:
    if not dir_id or not is_valid_directory(dir_id):
        raise DocumentationError("documentation_directory_invalid", directory=dir_id)
    return dir_id


def _checked_title(title: str, dir_id: str) -> str:
    title = title.strip()
    if len(title) > TITLE_MAX_LENGTH:
        raise DocumentationError("documentation_title_too_long", directory=dir_id)
    return title or dir_id.rpartition("/")[2]


def create_directory(
    root: Path, dir_id: str, title: str = "", base: str = DOCUMENTATION_DIR
) -> Directory:
    """Crée un répertoire (ses parents avec lui) et son manifeste, qui porte son nom
    affiché et le fait exister dans Git tant qu'il est vide. Refuse un chemin invalide ou
    un répertoire qui existe déjà."""
    _checked_directory(dir_id)
    if _plain(root, _join(base, dir_id)).exists():
        raise DocumentationError("documentation_directory_exists", directory=dir_id)
    shown = _checked_title(title, dir_id)
    _write(root, directory_manifest(dir_id, base), dump_directory(shown))
    return Directory(dir_id, shown, True)


def rename_directory(
    root: Path, dir_id: str, title: str, base: str = DOCUMENTATION_DIR
) -> Directory:
    """Change le nom affiché d'un répertoire ; son slug, donc le chemin de ses documents,
    ne change pas."""
    _checked_directory(dir_id)
    if not is_plain_dir(root, root / _join(base, dir_id)):
        raise DocumentationError("documentation_directory_not_found", directory=dir_id)
    shown = _checked_title(title, dir_id)
    _write(root, directory_manifest(dir_id, base), dump_directory(shown))
    return Directory(dir_id, shown, True)


def directory_content(root: Path, dir_id: str, base: str = DOCUMENTATION_DIR) -> int:
    """Le nombre d'éléments que la suppression du répertoire effacerait, à tous les
    niveaux : ses documents et sous-répertoires, plus chaque fichier ou dossier que rien
    ne reconnaît (ticket 56d1bf8f). Sans ces derniers, un répertoire d'images ou de
    fichiers mal nommés comptait 0 et partait sans confirmation, alors qu'un fichier non
    reconnu est signalé, jamais supprimé en silence."""
    tree = read_tree(root, base)
    prefix = f"{dir_id}/"
    documents = [d for d in tree.documents if d.id.startswith(prefix)]
    directories = [d for d in tree.directories if d.id.startswith(prefix)]
    known = {f for d in documents for f in (d.file, d.annex) if f}
    known |= {directory_manifest(d.id, base) for d in directories}
    known |= {_join(base, d.id) for d in directories}
    known.add(directory_manifest(dir_id, base))
    return len(documents) + len(directories) + _unknown_entries(root, base, dir_id, known)


def _unknown_entries(root: Path, base: str, dir_id: str, known: set[str]) -> int:
    """Les fichiers et dossiers sous le répertoire qui ne sont pas dans `known` (chemins
    depuis la racine du dépôt). Un lien symbolique compte pour lui-même, sans être suivi."""
    count = 0
    for folder, dirs, files in os.walk(root / _join(base, dir_id)):
        rel = Path(folder).relative_to(root).as_posix()
        count += sum(1 for name in (*dirs, *files) if f"{rel}/{name}" not in known)
    return count


def delete_directory(
    root: Path, dir_id: str, *, recursive: bool = False, base: str = DOCUMENTATION_DIR
) -> None:
    """Supprime un répertoire. Non vide, il n'est supprimé qu'avec `recursive` (l'écran
    demande confirmation) : sinon « documentation_directory_not_empty », avec le nombre
    d'éléments qu'il contient."""
    _checked_directory(dir_id)
    folder = root / _join(base, dir_id)
    # Un répertoire lié n'est pas un répertoire de l'espace : introuvable, jamais
    # supprimé (`shutil.rmtree` lève d'ailleurs sur un lien : c'était une erreur 500).
    if not is_plain_dir(root, folder):
        raise DocumentationError("documentation_directory_not_found", directory=dir_id)
    count = directory_content(root, dir_id, base)
    if count and not recursive:
        raise DocumentationError(
            "documentation_directory_not_empty", directory=dir_id, count=str(count)
        )
    shutil.rmtree(folder)
    _keep_directory(root, base, dir_id.rpartition("/")[0])
