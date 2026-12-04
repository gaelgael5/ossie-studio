"""Le type de document de l'espace Documentation dans les primitives communes (ticket docflow
e00feca5, epic « Documentation — un espace unique pour les documents » 7609b4d5).

Décision de Gael : les trois natures sont exposées aux agents ; une copie de raw reste en
lecture seule, pour un agent comme pour un humain ; un agent écrit dans le brouillon de la
personne, jamais en publication (comme toute écriture des primitives communes).

Un type, `documentation`, d'identité `{path}` : le chemin du document dans l'arborescence,
sans extension (`architecture/guide`), celui de l'écran. Le validateur est le service de
l'écran (`documentation.format`) : mêmes contrôles, mêmes refus nommés. Le contenu dit la
nature du document :

- `local` : `{nature, title, markdown}` — le Markdown tel quel ; le titre est son premier
  titre de niveau 1 (le slug à défaut), il ne s'écrit pas à part ;
- `link` : `{nature, title, url}` — un lien externe ;
- `raw_copy` : `{nature, title, markdown, origin, original}` — la copie d'un Markdown de
  raw, sa liaison avec l'original (`origin` : source, chemin, empreinte ; null si l'annexe
  ne se lit pas) et l'état de cet original (`original` : current, changed, missing ou
  unknown), lu en base dans la portée raw que pose chaque primitive
  (`contrats.raw.db_raw_scope`).

Un agent crée un document `local` ou un lien `link`. Créer ou rafraîchir une copie de raw
reste un geste de l'écran (depuis l'explorateur raw) : toute écriture qui changerait une
copie est refusée (`documentation_readonly`), créer un document de nature `raw_copy` aussi.
Supprimer une copie reste permis, comme à l'écran : raw n'est pas touché.

La liste (`list_documents`) donne, pour chaque document, son chemin, sa nature, son titre,
son répertoire et le nom affiché de chacun des répertoires qui y mènent : un agent y lit
l'arborescence. Elle se lit dans l'index des documents (`documentation.indexed`), ou sur
les fichiers : mêmes éléments.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from ossie_studio.contrats.raw import scoped_raw
from ossie_studio.doc_index.search import Snapshot
from ossie_studio.documentation.format import (
    NATURE_LINK,
    NATURE_LOCAL,
    NATURE_RAW_COPY,
    NATURES,
    ORIGIN_PATH,
    ORIGIN_SOURCE,
    DocumentationError,
    Tree,
    delete_document,
    find_document,
    is_valid_id,
    markdown_title,
    origin_state,
    read_tree,
    save_link,
    save_local,
)
from ossie_studio.documentation.format import Document as DocFile
from ossie_studio.documentation.indexed import tree_from_index
from ossie_studio.drafts.store import git_blob_sha
from ossie_studio.mcp_surface.document_type_base import (
    Document,
    DocumentError,
    Item,
    ListFilter,
    ListQuery,
    Location,
)

DOCUMENT_TYPE = "documentation"
STANDARD = "documentation"
# Ce qu'un agent peut créer : une copie de raw se crée à l'écran, depuis l'explorateur raw.
WRITABLE_NATURES = (NATURE_LOCAL, NATURE_LINK)

NATURE: ListFilter = ListFilter(
    "nature",
    "Nature of the document: 'local' (Markdown written here), 'raw_copy' (read-only copy of a "
    "Markdown collected from a source) or 'link' (external link).",
    choices=NATURES,
)
DIRECTORY: ListFilter = ListFilter(
    "directory",
    "Directory of the tree, e.g. 'architecture' or 'architecture/guides': its documents, those "
    "of its sub-directories included.",
)

_LOCAL_FIELDS = frozenset({"nature", "title", "markdown"})
_LINK_FIELDS = frozenset({"nature", "title", "url"})


# --- Refus ----------------------------------------------------------------------------------

_MESSAGES = {
    "documentation_not_found": "Le document {id} n'existe pas (list_documents).",
    "documentation_unreadable": "Le Markdown du document {id} n'est pas en UTF-8.",
    "documentation_id_invalid": "Chemin de document invalide : {id}.",
    "documentation_document_exists": (
        "Un document porte déjà le chemin {id} (ou une annexe y est restée seule) : choisir "
        "un autre chemin."
    ),
    "documentation_readonly": (
        "Le document {id} est la copie d'un document de raw : il est en lecture seule. Il se "
        "rafraîchit depuis son original, à l'écran ; il peut seulement être supprimé."
    ),
    "documentation_nature_mismatch": (
        "La nature d'un document ne change pas : supprimer le document {id} et le recréer "
        "dans l'autre nature."
    ),
    "documentation_link_title_missing": "Un lien externe doit avoir un titre (`title`).",
    "documentation_link_url_invalid": (
        "L'adresse du lien n'est pas valide : une URL `http://` ou `https://` avec un hôte "
        "est attendue."
    ),
    "documentation_title_too_long": "Le titre du lien est trop long.",
}
# Le champ du contenu que vise un refus du service ; `$` à défaut (le document entier).
_FIELDS = {
    "documentation_link_title_missing": "$.title",
    "documentation_link_url_invalid": "$.url",
    "documentation_title_too_long": "$.title",
}


def _refusal(exc: DocumentationError) -> DocumentError:
    """Un refus du service, tel que les primitives le rendent : même code, le champ du
    contenu en cause et un message en clair."""
    args = {"id": "", **exc.args_dict}
    message = _MESSAGES.get(exc.code, "Refus de l'espace Documentation : " + exc.code + ".")
    extra = {"received": args["url"]} if "url" in args else {}
    return DocumentError(exc.code, _FIELDS.get(exc.code, "$"), message.format(**args), **extra)


def _invalid(field: str, message: str, **extra: Any) -> DocumentError:
    return DocumentError("write_content_invalid", field, message, **extra)


# --- Localisation ---------------------------------------------------------------------------


def locate(root: Path | None, identity: Mapping[str, Any]) -> Location:
    """L'emplacement d'un document : son identité est son chemin dans l'arborescence, sans
    extension. Son fichier dépend de sa nature (le Markdown, ou le fichier du lien) : c'est
    celui du document s'il existe, aucun pour un document à créer (le service le nomme)."""
    doc_id = identity.get("path")
    if not isinstance(doc_id, str) or not is_valid_id(doc_id):
        raise DocumentError(
            "write_identity_invalid",
            "path",
            "« path » invalide pour le type de document documentation : le chemin du document "
            "dans l'arborescence, sans extension, fait de slugs (minuscules, chiffres, tirets) "
            f"séparés par « / », ex. « architecture/guide » ; reçu « {doc_id} ».",
            received=doc_id,
        )
    found = find_document(root, doc_id) if root is not None else None
    return Location(DOCUMENT_TYPE, {"path": doc_id}, found.file if found is not None else None)


# --- Validateur (le service de l'écran) -----------------------------------------------------


def copy_version(markdown_blob: str, annex_blob: str) -> str:
    """La version d'une copie de raw couvre ses deux fichiers (changer le Markdown ou la
    liaison la change) ; elle se calcule de leurs empreintes, que l'index garde."""
    return git_blob_sha(f"{markdown_blob} {annex_blob}".encode())


def _version(blobs: list[str]) -> str:
    return blobs[0] if len(blobs) == 1 else copy_version(blobs[0], blobs[1])


def _file_blob(root: Path, rel: str) -> str:
    return git_blob_sha((root / rel).read_bytes())


def _content(root: Path, document: DocFile) -> dict[str, Any]:
    if document.nature == NATURE_LINK:
        return {"nature": NATURE_LINK, "title": document.title, "url": document.url}
    # Un Markdown qui n'est pas en UTF-8 se lit quand même : il peut ainsi être remplacé.
    markdown = (root / document.file).read_bytes().decode("utf-8", errors="replace")
    content: dict[str, Any] = {
        "nature": document.nature,
        "title": document.title,
        "markdown": markdown,
    }
    if document.nature == NATURE_RAW_COPY:
        origin = document.origin
        content["origin"] = origin.mapping() if origin is not None else None
        content["original"] = origin_state(root, origin, scoped_raw())
    return content


class DocumentationStore:
    """Un document de l'espace Documentation, écrit par le service de l'écran
    (`save_local`, `save_link`, `delete_document`). Une copie de raw se lit et se supprime ;
    elle ne s'écrit pas."""

    def read(self, root: Path, location: Location) -> Document | None:
        document = find_document(root, location.identity["path"])
        if document is None:
            return None
        version = _version([_file_blob(root, rel) for rel in document.files])
        return Document(_content(root, document), version, document.file)

    def write(self, root: Path, location: Location, content: Any, *, create: bool) -> list[str]:
        doc_id = location.identity["path"]
        if not isinstance(content, Mapping):
            raise _invalid(
                "$",
                "Le contenu d'un document de l'espace Documentation est un objet : {nature: "
                "local, markdown} ou {nature: link, title, url}.",
                received=type(content).__name__,
            )
        current = find_document(root, doc_id)
        if current is not None and current.readonly:
            raise _refusal(DocumentationError("documentation_readonly", id=doc_id))
        nature = content.get("nature")
        try:
            if nature == NATURE_LOCAL:
                save_local(root, doc_id, _markdown(content, current), create=create)
            elif nature == NATURE_LINK:
                title, url = _link(content)
                save_link(root, doc_id, title, url, create=create)
            elif nature == NATURE_RAW_COPY:
                raise _invalid(
                    "$.nature",
                    "Une copie de raw se crée à l'écran, depuis l'explorateur raw : un agent "
                    "crée un document local (`local`) ou un lien externe (`link`).",
                    expected=list(WRITABLE_NATURES),
                    received=nature,
                )
            else:
                raise _invalid(
                    "$.nature",
                    "`nature` dit ce qu'est le document : `local` (un Markdown) ou `link` (un "
                    "lien externe).",
                    expected=list(WRITABLE_NATURES),
                    received=nature,
                )
        except DocumentationError as exc:
            raise _refusal(exc) from None
        return []

    def delete(self, root: Path, location: Location) -> None:
        try:
            delete_document(root, location.identity["path"])
        except DocumentationError as exc:
            raise _refusal(exc) from None


def _unknown_fields(content: Mapping[str, Any], known: frozenset[str], shape: str) -> None:
    for name in content:
        if name not in known:
            raise _invalid(
                f"$.{name}",
                f"Champ inconnu : « {name} ». Le contenu attendu est {shape}.",
                expected=sorted(known),
                received=name,
            )


def _markdown(content: Mapping[str, Any], current: DocFile | None) -> str:
    """Le Markdown d'un document local à écrire. Son titre est son premier titre de niveau
    1 : un `title` donné est accepté s'il est ce titre, ou celui du document lu (un contenu
    relu puis modifié le porte encore) ; un autre est refusé, pour ne pas l'ignorer en
    silence."""
    _unknown_fields(content, _LOCAL_FIELDS, "{nature: local, markdown} (un document local)")
    markdown = content.get("markdown")
    if not isinstance(markdown, str):
        raise _invalid(
            "$.markdown",
            "`markdown` est le texte Markdown du document.",
            received=type(markdown).__name__,
        )
    title = content.get("title")
    if title is None:
        return markdown
    accepted = {markdown_title(markdown)}
    if current is not None:
        accepted.add(current.title)
    if not isinstance(title, str) or title.strip() not in accepted:
        raise _invalid(
            "$.title",
            "Le titre d'un document local est le premier titre de niveau 1 de son Markdown "
            "(« # Titre ») : le changer dans `markdown`, ou ne pas donner `title`.",
            expected=markdown_title(markdown),
            received=title,
        )
    return markdown


def _link(content: Mapping[str, Any]) -> tuple[str, str]:
    """Le titre et l'URL d'un lien à écrire ; le service contrôle leurs valeurs."""
    _unknown_fields(content, _LINK_FIELDS, "{nature: link, title, url} (un lien externe)")
    out = []
    for name in ("title", "url"):
        value = content.get(name)
        if value is not None and not isinstance(value, str):
            raise _invalid(f"$.{name}", f"`{name}` est un texte.", received=type(value).__name__)
        out.append(value or "")
    return out[0], out[1]


# --- Listes : fichiers ou index ------------------------------------------------------------


def _titles(tree: Tree, directory: str) -> list[str]:
    """Le nom affiché de chacun des répertoires qui mènent à `directory`, de la racine au
    plus profond (le slug pour un répertoire sans manifeste)."""
    out, here = [], ""
    for slug in directory.split("/") if directory else []:
        here = f"{here}/{slug}" if here else slug
        found = tree.directory(here)
        out.append(found.title if found is not None else slug)
    return out


def _items(tree: Tree, query: ListQuery, blob: Callable[[str], str | None]) -> list[Item]:
    """Les documents de l'arborescence : chemin, nature, titre, répertoire et noms affichés
    des répertoires. La recherche porte sur le titre, le chemin, les noms des répertoires,
    l'adresse d'un lien et l'original d'une copie. L'état de l'original d'une copie n'est
    pas dans la liste : il se lit avec le document."""
    wanted = query.identity.get("path")
    nature = query.filters.get("nature")
    under = query.filters.get("directory")
    out = []
    for document in tree.documents:
        directory = document.directory
        if wanted and document.id != wanted:
            continue
        if nature and document.nature != nature:
            continue
        if under and directory != under and not directory.startswith(f"{under}/"):
            continue
        titles = _titles(tree, directory)
        summary: dict[str, Any] = {
            "nature": document.nature,
            "directory": directory,
            "directory_titles": titles,
            "readonly": document.readonly,
        }
        text = list(titles)
        if document.nature == NATURE_LINK:
            summary["url"] = document.url
            text.append(document.url)
        origin = document.origin
        if document.nature == NATURE_RAW_COPY:
            summary["origin"] = (
                {ORIGIN_SOURCE: origin.source, ORIGIN_PATH: origin.path}
                if origin is not None
                else None
            )
            if origin is not None:
                text += [origin.source, origin.path]
        blobs = [blob(rel) for rel in document.files]
        version = _version([b for b in blobs if b is not None]) if all(blobs) else None
        out.append(
            Item(
                {"path": document.id},
                document.title,
                document.file,
                summary,
                text=" ".join(text),
                version=version,
                related=(document.annex,) if document.annex else (),
            )
        )
    return out


def documents(root: Path, query: ListQuery) -> list[Item]:
    """Les documents d'une copie de travail (le service de l'écran, `read_tree`)."""
    return _items(read_tree(root), query, lambda rel: _file_blob(root, rel))


def documents_indexed(snap: Snapshot, query: ListQuery) -> list[Item]:
    """Les mêmes, lus dans l'index des documents (`documentation.indexed`) : l'arborescence
    se reconstruit des faits de chaque fichier, la version de leurs empreintes."""
    files = snap.files

    def blob(rel: str) -> str | None:
        found = files.get(rel)
        return found[0] if found is not None else None

    return _items(tree_from_index(files), query, blob)
