"""Les types de document des thèmes dans les primitives communes (ticket docflow 12843b76,
epic « Thèmes — des répertoires thématiques de raccourcis vers la cartographie et la
documentation »).

Décision de Gael : lecture et écriture, comme pour les autres genres. Un agent liste les
thèmes, lit un thème, crée un thème, y ajoute ou en retire des références, crée un
document local au thème — dans le brouillon de la personne, jamais en publication (comme
toute écriture des primitives communes). Retirer une référence ne supprime jamais
l'original, pour un agent comme pour un humain.

Deux types, avec le même validateur que l'écran (`themes.format`) : mêmes contrôles, mêmes
refus nommés.

- `theme` (identité `{slug}`) : le manifeste du thème. Contenu `{label, description,
  references}` ; une référence est `{type, id}` : le type de document de l'élément et son
  identité, telle que `list_documents` la donne (champs dans l'ordre, séparés par `/`). À
  la lecture, une référence cassée — l'élément n'existe plus, ou la référence est mal
  formée — porte `broken: true` : c'est un état calculé, jamais écrit (une écriture
  l'accepte et n'en tient pas compte). Écrire remplace le thème entier (`save_theme`) :
  une référence nouvelle doit désigner un élément qui existe, une référence déjà là est
  gardée même cassée, une référence absente de la liste est retirée — le lien seulement.
- `theme_document` (identité `{theme, document}`) : un document local au thème, du
  Markdown. Contenu `{title, markdown}` ; le titre est le premier titre de niveau 1 du
  Markdown (le slug à défaut), il ne s'écrit pas à part (la règle des documents locaux de
  l'espace Documentation).

Les listes (`list_documents`) se lisent dans l'index des documents (`themes.indexed`), ou
sur les fichiers : mêmes éléments.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from ossie_studio.doc_index.search import Snapshot
from ossie_studio.documentation.format import NATURE_LOCAL, document_file, markdown_title
from ossie_studio.documentation.format import Document as DocFile
from ossie_studio.drafts.store import git_blob_sha
from ossie_studio.mcp_surface.document_type_base import (
    Document,
    DocumentError,
    Item,
    ListFilter,
    ListQuery,
    Location,
)
from ossie_studio.repo_files import Files
from ossie_studio.slugs import is_valid_slug
from ossie_studio.themes.format import (
    CARTO_MODEL,
    CARTO_OBJECT,
    DECISION,
    DOCUMENTATION,
    ID_KEY,
    LABEL_MAX_LENGTH,
    PROCESS,
    REFERENCE_TYPES,
    SEQUENCE,
    TYPE_KEY,
    Reference,
    Theme,
    ThemeError,
    broken_references,
    delete_local_document,
    delete_theme,
    local_documents,
    manifest_path,
    read_local_document,
    read_theme,
    read_themes,
    save_local_document,
    save_theme,
    theme_dir,
)
from ossie_studio.themes.indexed import local_documents_from_index, themes_from_index

DOCUMENT_TYPE = "theme"
LOCAL_DOCUMENT_TYPE = "theme_document"
STANDARD = "theme"

CONTAINS: ListFilter = ListFilter(
    "contains",
    "An element, as a reference {type, id} (e.g. {type: 'carto_objet', id: "
    "'application/APP-CRM'}): the themes that reference it.",
    type="object",
)

_SLUG = "un slug (minuscules, chiffres, tirets ; 64 caractères au plus)"
_THEME_FIELDS = frozenset({"label", "description", "references"})
_REFERENCE_FIELDS = frozenset({TYPE_KEY, ID_KEY, "broken"})
_DOCUMENT_FIELDS = frozenset({"title", "markdown"})
_THEME_SHAPE = "{label, description, references: [{type, id}]}"
# La forme de l'identité attendue par type d'élément : celle que donne list_documents.
_ID_FORMATS = {
    CARTO_OBJECT: "<type>/<CLÉ>, ex. « application/APP-CRM »",
    CARTO_MODEL: "le slug du modèle, ex. « vue-applicative »",
    SEQUENCE: "la clé de la séquence, ex. « SEQ-COMMANDE »",
    PROCESS: "la clé du processus, ex. « PRC-COMMANDE »",
    DECISION: "la clé de la décision, ex. « DEC-REMISE »",
    DOCUMENTATION: "le chemin du document sans extension, ex. « architecture/guide »",
}


# --- Refus ----------------------------------------------------------------------------------

_MESSAGES = {
    "theme_not_found": (
        "Le thème {slug} n'existe pas (list_documents, type de document « theme ») : le créer "
        "d'abord."
    ),
    "theme_manifest_missing": (
        "Le répertoire du thème {slug} n'a pas de manifeste (manifest.yaml) : ce n'est pas un "
        "thème lisible. Il se supprime depuis l'écran des thèmes."
    ),
    "theme_unreadable": (
        "Le manifeste du thème {slug} ne se lit pas (un objet YAML est attendu) : il n'est pas "
        "réécrit. Le thème se supprime depuis l'écran des thèmes."
    ),
    "theme_slug_invalid": "Slug de thème invalide : {slug} (minuscules, chiffres, tirets).",
    "theme_slug_taken": "Le répertoire themes/{slug} existe déjà : choisir un autre slug.",
    "theme_label_missing": "Un thème doit avoir un label (`label`).",
    "theme_label_too_long": (
        f"Le label du thème est trop long ({LABEL_MAX_LENGTH} caractères au plus, sur une ligne)."
    ),
    "theme_reference_type_unknown": (
        "« {type} » n'est pas un type d'élément qu'un thème référence."
    ),
    "theme_reference_id_invalid": (
        "« {id} » n'est pas l'identité d'un élément de type {type} : {format}."
    ),
    "theme_reference_unknown": (
        "L'élément {type} « {id} » n'existe pas dans le brouillon : on n'ajoute qu'une référence "
        "vers un élément qui existe (list_documents, type de document « {type} »)."
    ),
    "theme_document_slug_invalid": (
        "Slug de document invalide : {document} (minuscules, chiffres, tirets)."
    ),
    "theme_document_exists": (
        "Le thème {slug} a déjà un fichier au nom du document {document} : choisir un autre slug."
    ),
    "theme_document_not_found": "Le thème {slug} n'a pas de document {document}.",
    "theme_document_unreadable": "Le document {document} du thème {slug} n'est pas en UTF-8.",
    "theme_document_unsupported": (
        "Le document {document} du thème {slug} n'est pas un document local (une copie de raw "
        "ou un lien externe, écrits à la main) : un thème ne range que du Markdown, cette "
        "primitive n'y touche pas."
    ),
}
# Le champ que vise un refus du service : un champ du contenu (`$…`) ou de l'identité ; `$`
# à défaut (le document entier). Une référence est visée à son rang (`_refusal`).
_FIELDS = {
    "theme_slug_invalid": "slug",
    "theme_slug_taken": "slug",
    "theme_label_missing": "$.label",
    "theme_label_too_long": "$.label",
    "theme_document_slug_invalid": "document",
    "theme_document_exists": "document",
}
_REFERENCE_CODES = {
    "theme_reference_type_unknown": f".{TYPE_KEY}",
    "theme_reference_id_invalid": f".{ID_KEY}",
    "theme_reference_unknown": "",
}


def _refusal(
    exc: ThemeError, references: tuple[Reference, ...] = (), *, field: str | None = None
) -> DocumentError:
    """Un refus du service, tel que les primitives le rendent : même code, le champ en
    cause et un message en clair. `references` : celles du contenu reçu, pour viser la
    référence refusée à son rang ; `field` : le champ d'identité en cause, quand le
    service ne le dit pas (le thème d'un document local)."""
    args = {"slug": "", "document": "", "type": "", "id": "", **exc.args_dict}
    args["format"] = _ID_FORMATS.get(args["type"], "")
    message = _MESSAGES.get(exc.code, "Refus du thème : " + exc.code + ".").format(**args)
    extra: dict[str, Any] = {}
    where = field or _FIELDS.get(exc.code, "$")
    if exc.code in _REFERENCE_CODES:
        refused = Reference(args["type"], args["id"])
        rank = next((i for i, r in enumerate(references) if r == refused), None)
        if rank is not None:
            where = f"$.references[{rank}]{_REFERENCE_CODES[exc.code]}"
        extra["received"] = refused.mapping()
        if exc.code == "theme_reference_type_unknown":
            extra["expected"] = list(REFERENCE_TYPES)
        elif exc.code == "theme_reference_id_invalid":
            extra["expected"] = args["format"]
    return DocumentError(exc.code, where, message, **extra)


def _invalid(field: str, message: str, **extra: Any) -> DocumentError:
    return DocumentError("write_content_invalid", field, message, **extra)


def _unknown_fields(
    content: Mapping[str, Any], known: frozenset[str], shape: str, where: str = "$"
) -> None:
    for name in content:
        if name not in known:
            raise _invalid(
                f"{where}.{name}",
                f"Champ inconnu : « {name} ». Le contenu attendu est {shape}.",
                expected=sorted(known),
                received=name,
            )


# --- Localisation ---------------------------------------------------------------------------


def _slug(doc_type: str, identity: Mapping[str, Any], field: str, what: str) -> str:
    value = identity.get(field)
    if not isinstance(value, str) or not is_valid_slug(value):
        raise DocumentError(
            "write_identity_invalid",
            field,
            f"« {field} » invalide pour le type de document {doc_type} : {what}, {_SLUG} ; reçu "
            f"« {value} ».",
            received=value,
        )
    return value


def locate_theme(root: Path | None, identity: Mapping[str, Any]) -> Location:
    """L'emplacement d'un thème : son identité est son slug, le nom de son répertoire ; son
    fichier est son manifeste."""
    slug = _slug(DOCUMENT_TYPE, identity, "slug", "le slug du thème")
    return Location(DOCUMENT_TYPE, {"slug": slug}, manifest_path(slug))


def locate_document(root: Path | None, identity: Mapping[str, Any]) -> Location:
    """L'emplacement d'un document local : le slug de son thème et le sien, à plat dans le
    répertoire du thème."""
    theme = _slug(LOCAL_DOCUMENT_TYPE, identity, "theme", "le slug du thème")
    document = _slug(LOCAL_DOCUMENT_TYPE, identity, "document", "le slug du document")
    path = document_file(document, theme_dir(theme))
    return Location(LOCAL_DOCUMENT_TYPE, {"theme": theme, "document": document}, path)


# --- Validateurs (le service de l'écran) -----------------------------------------------------


def _file_blob(root: Path, rel: str) -> str:
    return git_blob_sha((root / rel).read_bytes())


def _theme_content(theme: Theme, broken: list[Reference]) -> dict[str, Any]:
    """Le contenu d'un thème : toujours les trois champs (une modification par chemin
    vise un nœud qui existe). Une référence cassée porte `broken: true`."""
    references = [
        {**r.mapping(), "broken": True} if r in broken else r.mapping() for r in theme.references
    ]
    return {"label": theme.label, "description": theme.description, "references": references}


def _text_field(content: Mapping[str, Any], name: str) -> str:
    value = content.get(name)
    if value is not None and not isinstance(value, str):
        raise _invalid(f"$.{name}", f"`{name}` est un texte.", received=type(value).__name__)
    return value or ""


def _references(content: Mapping[str, Any]) -> tuple[Reference, ...]:
    """Les références d'un contenu à écrire, dans l'ordre reçu ; le service contrôle leur
    type, leur identité et l'existence des nouvelles."""
    found = content.get("references")
    if found is None:
        return ()
    if not isinstance(found, list):
        raise _invalid(
            "$.references",
            "`references` est la liste des références du thème : des objets {type, id}.",
            received=type(found).__name__,
        )
    out = []
    for rank, item in enumerate(found):
        where = f"$.references[{rank}]"
        if not isinstance(item, Mapping):
            raise _invalid(
                where,
                "Une référence est un objet {type, id} : le type de document de l'élément et "
                "son identité.",
                received=type(item).__name__,
            )
        _unknown_fields(item, _REFERENCE_FIELDS, "{type, id} (une référence)", where)
        for name in (TYPE_KEY, ID_KEY):
            value = item.get(name)
            if not isinstance(value, str) or not value.strip():
                raise _invalid(
                    f"{where}.{name}",
                    f"`{name}` d'une référence est un texte non vide.",
                    received=value,
                )
        # `broken` est calculé à la lecture : accepté tel que relu, jamais écrit.
        if not isinstance(item.get("broken", False), bool):
            raise _invalid(
                f"{where}.broken",
                "`broken` est calculé à la lecture (vrai ou faux) : ne pas le donner.",
                received=item.get("broken"),
            )
        out.append(Reference(item[TYPE_KEY].strip(), item[ID_KEY].strip()))
    return tuple(out)


class ThemeStore:
    """Un thème, écrit par le service de l'écran (`save_theme`, `delete_theme`) : son
    label, sa description et ses références. Retirer une référence n'écrit que le
    manifeste : l'élément n'est jamais touché."""

    def read(self, root: Path, location: Location) -> Document | None:
        slug = location.identity["slug"]
        try:
            theme = read_theme(root, slug)
        except ThemeError as exc:
            raise _refusal(exc) from None
        if theme is None:
            return None
        path = manifest_path(slug)
        content = _theme_content(theme, broken_references(root, theme))
        return Document(content, _file_blob(root, path), path)

    def write(self, root: Path, location: Location, content: Any, *, create: bool) -> list[str]:
        slug = location.identity["slug"]
        if not isinstance(content, Mapping):
            raise _invalid(
                "$",
                f"Le contenu d'un thème est un objet : {_THEME_SHAPE}.",
                received=type(content).__name__,
            )
        _unknown_fields(content, _THEME_FIELDS, f"{_THEME_SHAPE} (un thème)")
        label = _text_field(content, "label")
        description = _text_field(content, "description")
        references = _references(content)
        try:
            theme = save_theme(root, slug, label, description, references, create=create)
        except ThemeError as exc:
            raise _refusal(exc, references) from None
        return [
            f"La référence {r.type} « {r.id} » est cassée : son élément n'existe plus, ou elle "
            "est mal formée. Elle reste dans le thème tant qu'elle n'est pas retirée."
            for r in broken_references(root, theme)
        ]

    def delete(self, root: Path, location: Location) -> None:
        try:
            delete_theme(root, location.identity["slug"])
        except ThemeError as exc:
            raise _refusal(exc) from None


def _markdown(content: Mapping[str, Any], current: DocFile | None) -> str:
    """Le Markdown d'un document local à écrire. Son titre est son premier titre de niveau
    1 : un `title` donné est accepté s'il est ce titre, ou celui du document lu (un contenu
    relu puis modifié le porte encore) ; un autre est refusé, pour ne pas l'ignorer en
    silence (la règle des documents locaux de l'espace Documentation)."""
    _unknown_fields(content, _DOCUMENT_FIELDS, "{markdown} (un document local au thème)")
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


def _local(root: Path, theme: str, document: str) -> tuple[DocFile, str] | None:
    """Le document local et son texte, ou None s'il n'existe pas (ou son thème). Un
    Markdown qui n'est pas en UTF-8 se lit quand même : il peut ainsi être remplacé."""
    try:
        return read_local_document(root, theme, document)
    except ThemeError as exc:
        if exc.code in ("theme_not_found", "theme_document_not_found"):
            return None
        if exc.code != "theme_document_unreadable":
            raise _refusal(exc) from None
    path = document_file(document, theme_dir(theme))
    text = (root / path).read_bytes().decode("utf-8", errors="replace")
    return DocFile(document, NATURE_LOCAL, document, path), text


class ThemeDocumentStore:
    """Un document local au thème, écrit par le service de l'écran
    (`save_local_document`, `delete_local_document`) : du Markdown, rien d'autre."""

    def read(self, root: Path, location: Location) -> Document | None:
        found = _local(root, location.identity["theme"], location.identity["document"])
        if found is None:
            return None
        document, text = found
        content = {"title": document.title, "markdown": text}
        return Document(content, _file_blob(root, document.file), document.file)

    def write(self, root: Path, location: Location, content: Any, *, create: bool) -> list[str]:
        theme, document = location.identity["theme"], location.identity["document"]
        if not isinstance(content, Mapping):
            raise _invalid(
                "$",
                "Le contenu d'un document local au thème est un objet : {markdown}.",
                received=type(content).__name__,
            )
        current = None if create else _local(root, theme, document)
        text = _markdown(content, current[0] if current is not None else None)
        try:
            save_local_document(root, theme, document, text, create=create)
        except ThemeError as exc:
            field = "theme" if exc.code == "theme_not_found" else None
            raise _refusal(exc, field=field) from None
        return []

    def delete(self, root: Path, location: Location) -> None:
        theme, document = location.identity["theme"], location.identity["document"]
        try:
            delete_local_document(root, theme, document)
        except ThemeError as exc:
            field = "theme" if exc.code == "theme_not_found" else None
            raise _refusal(exc, field=field) from None


# --- Listes : fichiers ou index ------------------------------------------------------------

# L'empreinte d'un fichier de la vue (sa version), ou None s'il n'y est pas.
_Blob = Callable[[str], str | None]
_Read = tuple[list[Theme], Mapping[str, list[DocFile]], _Blob]


def _given(query: ListQuery, name: str) -> str | None:
    value = query.identity.get(name)
    return value if isinstance(value, str) and value else None


def _contained(query: ListQuery) -> Reference | None:
    """L'élément du filtre `contains`, ou None sans filtre. Un filtre qui n'est pas une
    référence {type, id} est refusé, plutôt que de rendre une liste vide."""
    wanted = query.filters.get(CONTAINS.name)
    if wanted is None:
        return None
    kind, ident = (wanted.get(name) for name in (TYPE_KEY, ID_KEY))
    if not isinstance(kind, str) or not isinstance(ident, str) or set(wanted) - {TYPE_KEY, ID_KEY}:
        raise DocumentError(
            "list_filter_invalid",
            f"$.filters.{CONTAINS.name}",
            "« contains » désigne un élément par une référence {type, id} : le type de document "
            "de l'élément et son identité.",
            received=dict(wanted),
            expected={TYPE_KEY: list(REFERENCE_TYPES), ID_KEY: "identity of the element"},
        )
    return Reference(kind.strip(), ident.strip())


def _theme_items(read: _Read, query: ListQuery) -> list[Item]:
    """Les thèmes, par label : slug, label, description, nombre de références par type et
    documents locaux. La recherche porte sur le label, le slug, la description, l'identité
    des éléments référencés et le titre des documents locaux. L'état des références
    (cassées ou non) n'est pas dans la liste : il se lit avec le thème."""
    themes, local, blob = read
    wanted = _given(query, "slug")
    contained = _contained(query)
    out = []
    for theme in themes:
        if (wanted and theme.slug != wanted) or (contained and not theme.has(contained)):
            continue
        documents = local.get(theme.slug, [])
        by_type: dict[str, int] = {}
        for reference in theme.references:
            by_type[reference.type] = by_type.get(reference.type, 0) + 1
        summary: dict[str, Any] = {
            "description": theme.description,
            "reference_count": len(theme.references),
            "references_by_type": by_type,
            "documents": [d.id for d in documents],
        }
        text = [theme.description, *(r.id for r in theme.references), *(d.title for d in documents)]
        path = manifest_path(theme.slug)
        out.append(
            Item({"slug": theme.slug}, theme.label, path, summary, " ".join(text), blob(path))
        )
    return out


def _document_items(read: _Read, query: ListQuery) -> list[Item]:
    """Les documents locaux des thèmes, par thème puis par slug : thème, slug, titre et
    label du thème. Un répertoire sans manifeste lisible n'est pas un thème : ses
    documents ne sont pas listés."""
    themes, local, blob = read
    theme_slug, wanted = _given(query, "theme"), _given(query, "document")
    out = []
    for theme in themes:
        if theme_slug and theme.slug != theme_slug:
            continue
        for document in local.get(theme.slug, []):
            if wanted and document.id != wanted:
                continue
            out.append(
                Item(
                    {"theme": theme.slug, "document": document.id},
                    document.title,
                    document.file,
                    {"theme_label": theme.label},
                    text=theme.label,
                    version=blob(document.file),
                )
            )
    return out


def _from_files(root: Path) -> _Read:
    themes = read_themes(root).themes
    local = {t.slug: local_documents(root, t.slug) for t in themes}
    return themes, local, lambda rel: _file_blob(root, rel)


def _from_index(files: Files) -> _Read:
    def blob(rel: str) -> str | None:
        found = files.get(rel)
        return found[0] if found is not None else None

    return themes_from_index(files), local_documents_from_index(files), blob


def themes(root: Path, query: ListQuery) -> list[Item]:
    """Les thèmes d'une copie de travail (le service de l'écran, `read_themes`)."""
    return _theme_items(_from_files(root), query)


def themes_indexed(snap: Snapshot, query: ListQuery) -> list[Item]:
    """Les mêmes, lus dans l'index des documents (`themes.indexed`) : les thèmes se
    reconstruisent des faits de chaque fichier, la version est l'empreinte du manifeste."""
    return _theme_items(_from_index(snap.files), query)


def theme_documents(root: Path, query: ListQuery) -> list[Item]:
    """Les documents locaux des thèmes d'une copie de travail."""
    return _document_items(_from_files(root), query)


def theme_documents_indexed(snap: Snapshot, query: ListQuery) -> list[Item]:
    """Les mêmes, lus dans l'index des documents."""
    return _document_items(_from_index(snap.files), query)
