"""Le menu « Thèmes » : la liste des thèmes et l'écran d'un thème (ticket docflow eae7f3df,
epic « Thèmes — des répertoires thématiques de raccourcis vers la cartographie et la
documentation »).

Gael : « Je vais dans thèmes, je fais ajouter et je rentre un label, ça préremplit le slug
et une description. Quand je fais valider ça m'amène dans le thème. J'ai la possibilité de
faire ajouter grâce à un bouton en haut. J'ai une fenêtre qui apparaît dans laquelle je
peux rechercher des objets de tous types. Je les coche et les objets apparaissent dans des
répertoires par types. »

Un thème vit sous `themes/<slug>/` (`themes.format`, jamais refait ici) : son manifeste —
label, description, références — et ses documents locaux. Les écritures vont dans le
brouillon de la personne, sur toute branche, et se publient avec le reste ; rien n'est
écrit en base. Capacités : `themes:read` pour lire, `themes:write` pour créer, modifier,
supprimer un thème, y ajouter ou en retirer des références, supprimer un document local.

Ce que l'écran reçoit d'un thème : ses références **dans l'ordre du format** (par type,
puis par identité), chacune avec le titre de l'élément (`themes.elements`), `exists` faux
pour une référence cassée — l'élément a disparu, ou la référence est mal écrite —, et ses
documents locaux. Retirer une référence efface le lien, jamais l'élément ; supprimer un
thème supprime son répertoire, donc ses documents locaux, jamais un élément référencé.

Droits sur les éléments, comme pour les objets cités d'une définition
(`api/definitions.py`) : le titre et l'existence d'un élément de la cartographie se
lisent avec `cartographie:read`, ceux d'un document avec `documentation:read`. Sans ce
droit, la référence est rendue seule (`exists` nul, sans titre), la recherche ne propose
pas ce type et on n'en ajoute pas.

La recherche de la fenêtre « Ajouter » (`/candidats`) lit l'index des documents, qui
connaît déjà les six types et leur nom : aucun index de plus.

L'identité d'une référence contient des `/` et peut être mal écrite : un retrait la
reçoit dans le corps (`POST /retraits`), comme le déplacement d'un document de la
Documentation.

« Ajouter dans un thème » (ticket c3b4d25d) part de l'élément, pas du thème : la fenêtre
coche les thèmes où il doit être, plusieurs à la fois (`/-/appartenances`). Le segment `-`
ne peut pas être le slug d'un thème : ces routes ne se confondent jamais avec `/{slug}`.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field

from ossie_studio.api.cartographie import cartographie_target
from ossie_studio.api.common import ThemesRead, ThemesWrite
from ossie_studio.api.governance_common import CryptoDep, DraftWorkdirDep
from ossie_studio.cartographie.service import CartographieTarget
from ossie_studio.definitions.format import fold
from ossie_studio.deps import ConnDep
from ossie_studio.doc_index import search
from ossie_studio.documentation.format import Document
from ossie_studio.drafts.store import db_get_draft, db_list_object_states
from ossie_studio.errors import ApiError
from ossie_studio.models import User
from ossie_studio.profiles.service import load_capabilities
from ossie_studio.spaces.workdir import WorkdirError
from ossie_studio.themes.elements import ElementReader, candidates, index_types
from ossie_studio.themes.format import (
    DOCUMENTATION,
    REFERENCE_TYPES,
    THEMES_DIR,
    Reference,
    Theme,
    ThemeError,
    ThemeProblem,
    add_references,
    create_theme,
    delete_local_document,
    delete_theme,
    local_documents,
    manifest_path,
    read_local_document,
    read_theme,
    read_themes,
    remove_reference,
    save_local_document,
    set_memberships,
    theme_dir,
    update_theme,
)

router = APIRouter(prefix="/api/spaces/{space_id}/branches/{branch_id}/themes")

# Une description se lit en quelques lignes ; au-delà, c'est une erreur.
MAX_DESCRIPTION_CHARS = 10_000
# Ce qu'on ajoute d'un coup, et ce que la recherche rend par type.
MAX_REFERENCES = 500
CANDIDATES_LIMIT = 50
CANDIDATES_MAX = 200
# Le texte d'un document local au thème : la limite des documents de la Documentation.
MAX_TEXT_CHARS = 1_000_000
# Les thèmes qu'on coche d'un coup pour un élément (« Ajouter dans un thème »).
MAX_MEMBERSHIPS = 500

# Code d'erreur → statut HTTP (les autres : 422).
_STATUS = {
    "theme_not_found": 404,
    "theme_document_not_found": 404,
    "theme_slug_taken": 409,
    "theme_document_exists": 409,
}


class CreateThemeBody(BaseModel):
    """Un thème à créer : son slug (proposé par l'écran depuis le label, modifiable avant
    de valider), son label et sa description."""

    model_config = ConfigDict(extra="forbid")
    slug: str
    label: str
    description: str = Field(default="", max_length=MAX_DESCRIPTION_CHARS)


class UpdateThemeBody(BaseModel):
    """Le label, la description, ou les deux (absent : inchangé). Le slug ne change pas."""

    model_config = ConfigDict(extra="forbid")
    label: str | None = None
    description: str | None = Field(default=None, max_length=MAX_DESCRIPTION_CHARS)


class ReferenceBody(BaseModel):
    """Une référence : le type de document et l'identité de l'élément."""

    model_config = ConfigDict(extra="forbid")
    type: str
    id: str

    def value(self) -> Reference:
        return Reference(self.type, self.id)


class AddReferencesBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    references: list[ReferenceBody] = Field(min_length=1, max_length=MAX_REFERENCES)


class CreateLocalDocumentBody(BaseModel):
    """Un document local au thème à créer : son slug dans le thème (proposé par l'écran
    depuis le titre) et son titre. Sans texte, il commence par son titre."""

    model_config = ConfigDict(extra="forbid")
    slug: str
    title: str = ""
    text: str | None = Field(default=None, max_length=MAX_TEXT_CHARS)


class UpdateLocalDocumentBody(BaseModel):
    """Le texte Markdown d'un document local au thème."""

    model_config = ConfigDict(extra="forbid")
    text: str = Field(max_length=MAX_TEXT_CHARS)


class MembershipsBody(ReferenceBody):
    """« Ajouter dans un thème » : l'élément, et les thèmes où il doit être — tous, et eux
    seuls (une liste vide le retire de tous)."""

    themes: list[str] = Field(max_length=MAX_MEMBERSHIPS)


def _error(exc: ThemeError) -> ApiError:
    return ApiError(exc.code, status_code=_STATUS.get(exc.code, 422), **exc.args_dict)


@dataclass(frozen=True)
class Sight:
    """Ce que la personne peut lire des éléments référencés : la cartographie (objets,
    modèles, séquences, processus, décisions) et la Documentation."""

    cartographie: bool = True
    documentation: bool = True

    def sees(self, kind: str) -> bool:
        return self.documentation if kind == DOCUMENTATION else self.cartographie

    @property
    def types(self) -> list[str]:
        """Les types d'éléments qu'elle peut chercher et ajouter, dans l'ordre du format."""
        return [kind for kind in REFERENCE_TYPES if self.sees(kind)]


async def _sight(conn: ConnDep, user: User, space_id: uuid.UUID) -> Sight:
    capabilities = await load_capabilities(conn, user, space_id)
    return Sight("cartographie:read" in capabilities, "documentation:read" in capabilities)


async def _target(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    user: User,
) -> CartographieTarget:
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    return replace(target, scope="thèmes")


async def _states(conn: ConnDep, workdir: DraftWorkdirDep, branch_id: uuid.UUID) -> dict[str, str]:
    """État dans le brouillon (« created », « modified », « deleted ») des fichiers de
    `themes/`, par chemin."""
    draft = await db_get_draft(conn, workdir.user_id, branch_id)
    if draft is None:
        return {}
    prefix = f"{THEMES_DIR}/"
    return {
        path: state
        for path, state in await db_list_object_states(conn, draft.id)
        if path.startswith(prefix)
    }


async def _read[T](target: CartographieTarget, fn: Callable[[Path], T]) -> T:
    try:
        return await target.read(fn)
    except ThemeError as exc:
        raise _error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None


async def _write[T](
    target: CartographieTarget, intent: str, fn: Callable[[Path], T]
) -> tuple[T, str | None]:
    """Écrit dans le brouillon ; rend ce que rend `fn` et la révision du brouillon."""
    try:
        return await target.write(intent, fn)
    except ThemeError as exc:
        raise _error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None


# --- Ce que l'écran reçoit -------------------------------------------------------------------


def _problems(problems: list[ThemeProblem]) -> list[dict[str, object]]:
    return [p.payload() for p in problems]


def _existing(root: Path, slug: str) -> Theme:
    """Le thème, ou le refus qui dit pourquoi on ne l'a pas : introuvable, sans manifeste,
    illisible."""
    theme = read_theme(root, slug)
    if theme is None:
        raise ThemeError("theme_not_found", slug=slug)
    return theme


def _summary(root: Path, theme: Theme) -> dict[str, Any]:
    """Un thème dans la liste : de quoi le reconnaître, et ce qu'il contient en nombre."""
    return {
        "slug": theme.slug,
        "label": theme.label,
        "description": theme.description,
        "path": manifest_path(theme.slug),
        "references": len(theme.references),
        "documents": len(local_documents(root, theme.slug)),
    }


def _list(root: Path) -> dict[str, Any]:
    found = read_themes(root)
    return {
        "themes": [_summary(root, theme) for theme in found.themes],
        "problems": _problems(found.problems),
    }


def _element(reader: ElementReader, reference: Reference, sight: Sight) -> dict[str, Any]:
    """Une référence du thème : avec son titre si l'élément existe ; cassée (`exists`
    faux) sinon ; seule (`exists` nul) pour qui ne lit pas l'espace de l'élément."""
    bare: dict[str, Any] = {"type": reference.type, "id": reference.id, "title": ""}
    if reference.type in REFERENCE_TYPES and not sight.sees(reference.type):
        return {**bare, "exists": None}
    element = reader.element(reference)
    if element is None:
        return {**bare, "exists": False}
    return {**element.payload(), "exists": True}


def _detail(root: Path, slug: str, sight: Sight) -> dict[str, Any]:
    theme = _existing(root, slug)
    reader = ElementReader(root)
    return {
        "slug": theme.slug,
        "label": theme.label,
        "description": theme.description,
        "path": manifest_path(slug),
        "elements": [_element(reader, r, sight) for r in theme.references],
        "documents": [
            {"slug": d.id, "title": d.title, "path": d.file} for d in local_documents(root, slug)
        ],
        "problems": _problems(read_themes(root).problems_of(slug)),
    }


def _file_state(path: str, states: dict[str, str]) -> str | None:
    state = states.get(path)
    return state if state in ("created", "modified") else None


def _local_document(found: Document, text: str, states: dict[str, str]) -> dict[str, object]:
    """Un document local au thème tel que l'écran l'ouvre : son slug dans le thème, son
    titre, son fichier, son état dans le brouillon et son texte Markdown."""
    return {
        "slug": found.id,
        "title": found.title,
        "path": found.file,
        "state": _file_state(found.file, states),
        "text": text,
    }


def _theme_state(slug: str, states: dict[str, str]) -> str | None:
    """Créé si son manifeste l'est dans le brouillon ; sinon modifié dès qu'un fichier de
    son répertoire y a changé (manifeste, document local ajouté, modifié ou supprimé)."""
    if states.get(manifest_path(slug)) == "created":
        return "created"
    prefix = f"{theme_dir(slug)}/"
    return "modified" if any(path.startswith(prefix) for path in states) else None


def _with_states(detail: dict[str, Any], states: dict[str, str]) -> dict[str, Any]:
    return {
        **detail,
        "state": _theme_state(str(detail["slug"]), states),
        "documents": [
            {**d, "state": _file_state(str(d["path"]), states)} for d in detail["documents"]
        ],
    }


async def _write_theme(
    conn: ConnDep,
    workdir: DraftWorkdirDep,
    branch_id: uuid.UUID,
    target: CartographieTarget,
    sight: Sight,
    intent: str,
    slug: str,
    fn: Callable[[Path], object],
) -> dict[str, object]:
    """Écrit dans le brouillon, puis rend le thème relu, son état dans le brouillon et la
    révision du brouillon."""

    def write(root: Path) -> dict[str, Any]:
        fn(root)
        return _detail(root, slug, sight)

    detail, revision = await _write(target, intent, write)
    return {**_with_states(detail, await _states(conn, workdir, branch_id)), "revision": revision}


# --- Les thèmes ------------------------------------------------------------------------------


@router.get("")
async def list_themes(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ThemesRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    """Les thèmes de l'espace dans la vue de la personne, triés par label : slug, label,
    description, nombre de références et de documents locaux, état dans le brouillon ; et
    les problèmes vus à la lecture de `themes/` (un thème au manifeste absent ou illisible
    n'est pas dans la liste : il est signalé). Un espace sans `themes/` rend une liste
    vide. Le filtre texte se fait à l'écran."""
    target = await _target(conn, crypto, workdir, space_id, branch_id, user)
    payload = await _read(target, _list)
    states = await _states(conn, workdir, branch_id)
    themes = [{**t, "state": _theme_state(str(t["slug"]), states)} for t in payload["themes"]]
    return {**payload, "themes": themes}


@router.post("", status_code=201)
async def create_theme_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ThemesWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: CreateThemeBody,
) -> dict[str, object]:
    """Crée un thème dans le brouillon : `themes/<slug>/manifest.yaml`, sans référence.
    Refusé si le slug est invalide ou déjà pris (jamais suffixé), ou si le label est vide
    ou trop long."""
    slug = body.slug.strip()
    target = await _target(conn, crypto, workdir, space_id, branch_id, user)
    return await _write_theme(
        conn, workdir, branch_id, target, await _sight(conn, user, space_id),
        f"crée le thème {slug}", slug,
        lambda root: create_theme(root, slug, body.label, body.description),
    )  # fmt: skip


@router.get("/{slug}")
async def get_theme(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ThemesRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
) -> dict[str, object]:
    """Un thème : son label, sa description, ses références dans l'ordre du format (type,
    identité, titre de l'élément ; `exists` faux pour une référence cassée, nul sans le
    droit de lire l'élément), ses documents locaux, son état dans le brouillon et ses
    problèmes. Un thème au manifeste absent ou illisible est refusé avec son code
    (`theme_manifest_missing`, `theme_unreadable`) : il se supprime."""
    sight = await _sight(conn, user, space_id)
    target = await _target(conn, crypto, workdir, space_id, branch_id, user)
    detail = await _read(target, lambda root: _detail(root, slug, sight))
    return _with_states(detail, await _states(conn, workdir, branch_id))


@router.put("/{slug}")
async def update_theme_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ThemesWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    body: UpdateThemeBody,
) -> dict[str, object]:
    """Modifie le label, la description, ou les deux. Le slug — donc le répertoire du
    thème, ses références et ses documents locaux — ne bouge pas."""
    target = await _target(conn, crypto, workdir, space_id, branch_id, user)
    return await _write_theme(
        conn, workdir, branch_id, target, await _sight(conn, user, space_id),
        f"modifie le thème {slug}", slug,
        lambda root: update_theme(root, slug, label=body.label, description=body.description),
    )  # fmt: skip


@router.delete("/{slug}", status_code=204)
async def delete_theme_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ThemesWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
) -> None:
    """Supprime le thème : son répertoire, donc son manifeste et ses documents locaux,
    marqués supprimés dans le brouillon. Les éléments référencés ne sont pas touchés. Un
    thème au manifeste illisible se supprime aussi."""
    target = await _target(conn, crypto, workdir, space_id, branch_id, user)
    await _write(target, f"supprime le thème {slug}", lambda root: delete_theme(root, slug))


# --- Les références d'un thème --------------------------------------------------------------


@router.get("/{slug}/candidats")
async def list_candidates(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ThemesWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    q: str = "",
    kinds: Annotated[list[str] | None, Query(alias="type")] = None,
    limit: Annotated[int, Query(ge=1, le=CANDIDATES_MAX)] = CANDIDATES_LIMIT,
) -> dict[str, object]:
    """La recherche de la fenêtre « Ajouter » : les éléments de la vue de la personne
    qu'on peut ajouter au thème, **tous types confondus**, par type dans l'ordre du
    format et triés par titre. `q` : tous ses mots doivent se lire dans le titre,
    l'identité ou le nom du type d'un objet (sans casse ni accents) ; `type` (répétable) :
    ne chercher que ces types ; `limit` : éléments rendus par type (`total` dit combien
    correspondent). `in_theme` : l'élément est déjà dans le thème.

    `types` : les types que la personne peut chercher — ceux de la cartographie avec
    `cartographie:read`, les documents avec `documentation:read`. Lu dans l'index des
    documents, sans parcourir le dépôt."""
    sight = await _sight(conn, user, space_id)
    target = await _target(conn, crypto, workdir, space_id, branch_id, user)
    theme = await _read(target, lambda root: _existing(root, slug))
    wanted = [kind for kind in sight.types if not kinds or kind in kinds]
    try:
        view = await target.indexed_view()
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    found = candidates(await search.snapshot(conn, view, index_types(wanted)))
    words = fold(q).split()
    groups = []
    for kind in wanted:
        matching = [element for element in found[kind] if element.matches(words)]
        groups.append(
            {
                "type": kind,
                "total": len(matching),
                "elements": [
                    {**element.payload(), "in_theme": theme.has(element.reference)}
                    for element in matching[:limit]
                ],
            }
        )
    return {"types": sight.types, "groups": groups}


@router.post("/{slug}/references")
async def add_references_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ThemesWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    body: AddReferencesBody,
) -> dict[str, object]:
    """Ajoute des références au manifeste du thème, dans le brouillon, et rend le thème.
    Tout ou rien : un type inconnu, une identité mal formée ou un élément qui n'existe
    pas refuse l'ajout entier. Une référence déjà présente est sans effet. On n'ajoute
    que ce qu'on peut lire : un élément de la cartographie demande `cartographie:read`,
    un document `documentation:read`."""
    references = [reference.value() for reference in body.references]
    sight = await _sight(conn, user, space_id)
    if any(r.type in REFERENCE_TYPES and not sight.sees(r.type) for r in references):
        raise ApiError("forbidden", status_code=403)
    target = await _target(conn, crypto, workdir, space_id, branch_id, user)
    return await _write_theme(
        conn, workdir, branch_id, target, sight,
        f"ajoute {len(references)} référence(s) au thème {slug}", slug,
        lambda root: add_references(root, slug, references),
    )  # fmt: skip


@router.post("/{slug}/retraits")
async def remove_reference_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ThemesWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    body: ReferenceBody,
) -> dict[str, object]:
    """« Retirer du thème » : efface la référence du manifeste, dans le brouillon, et rend
    le thème. L'élément n'est jamais touché : il reste à sa place et dans les autres
    thèmes. Une référence cassée ou mal écrite se retire de la même façon."""
    reference = body.value()
    target = await _target(conn, crypto, workdir, space_id, branch_id, user)
    return await _write_theme(
        conn, workdir, branch_id, target, await _sight(conn, user, space_id),
        f"retire {reference.key} du thème {slug}", slug,
        lambda root: remove_reference(root, slug, reference),
    )  # fmt: skip


# --- Les documents locaux d'un thème ---------------------------------------------------------


@router.get("/{slug}/documents/{document}")
async def get_local_document(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ThemesRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    document: str,
) -> dict[str, object]:
    """Un document local au thème : son slug dans le thème, son titre, son fichier, son
    état dans le brouillon et son texte Markdown."""
    target = await _target(conn, crypto, workdir, space_id, branch_id, user)
    found, text = await _read(target, lambda root: read_local_document(root, slug, document))
    return _local_document(found, text, await _states(conn, workdir, branch_id))


async def _write_local_document(
    conn: ConnDep,
    workdir: DraftWorkdirDep,
    branch_id: uuid.UUID,
    target: CartographieTarget,
    intent: str,
    slug: str,
    document: str,
    text: str,
    *,
    create: bool,
) -> dict[str, object]:
    """Écrit un document local au thème dans le brouillon ; rend le document relu, son
    état dans le brouillon et la révision du brouillon."""

    def write(root: Path) -> tuple[Document, str]:
        save_local_document(root, slug, document, text, create=create)
        return read_local_document(root, slug, document)

    (found, written), revision = await _write(target, intent, write)
    states = await _states(conn, workdir, branch_id)
    return {**_local_document(found, written, states), "revision": revision}


@router.post("/{slug}/documents", status_code=201)
async def create_local_document_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ThemesWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    body: CreateLocalDocumentBody,
) -> dict[str, object]:
    """Crée un document local au thème (ticket 628de858) : un fichier Markdown rangé dans
    le répertoire du thème, `themes/<slug>/<document>.md`, et non dans `documentation/`.
    Sans texte, il commence par son titre. Refusé si le thème n'existe pas, si le slug du
    document est invalide ou déjà pris dans le thème."""
    document = body.slug.strip()
    title = body.title.strip()
    text = body.text if body.text is not None else (f"# {title}\n" if title else "")
    target = await _target(conn, crypto, workdir, space_id, branch_id, user)
    return await _write_local_document(
        conn, workdir, branch_id, target,
        f"crée le document {document} du thème {slug}", slug, document, text, create=True,
    )  # fmt: skip


@router.put("/{slug}/documents/{document}")
async def update_local_document_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ThemesWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    document: str,
    body: UpdateLocalDocumentBody,
) -> dict[str, object]:
    """Enregistre le texte d'un document local au thème. Refusé si le thème ou le
    document n'existe pas."""
    target = await _target(conn, crypto, workdir, space_id, branch_id, user)
    return await _write_local_document(
        conn, workdir, branch_id, target,
        f"modifie le document {document} du thème {slug}", slug, document, body.text,
        create=False,
    )  # fmt: skip


@router.delete("/{slug}/documents/{document}", status_code=204)
async def delete_local_document_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ThemesWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    slug: str,
    document: str,
) -> None:
    """Supprime un document local au thème : son fichier est marqué supprimé dans le
    brouillon. Un document local n'existe que dans son thème : le retirer le supprime."""
    target = await _target(conn, crypto, workdir, space_id, branch_id, user)
    await _write(
        target,
        f"supprime le document {document} du thème {slug}",
        lambda root: delete_local_document(root, slug, document),
    )


# --- « Ajouter dans un thème » : les thèmes d'un élément (ticket c3b4d25d) -----------------
#
# Le segment `-` ne peut pas être le slug d'un thème (minuscules, chiffres, tirets entre
# deux) : `/-/appartenances` ne se confond avec aucune route `/{slug}/…`, et un thème
# « Appartenances » garde les siennes.


def _memberships(root: Path, reference: Reference) -> dict[str, Any]:
    """Tous les thèmes lisibles, triés par label ; `contains` : l'élément y est déjà."""
    return {
        "themes": [
            {
                "slug": theme.slug,
                "label": theme.label,
                "description": theme.description,
                "contains": theme.has(reference),
            }
            for theme in read_themes(root).themes
        ]
    }


@router.get("/-/appartenances")
async def get_memberships(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ThemesRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    kind: Annotated[str, Query(alias="type")],
    ident: Annotated[str, Query(alias="id")],
) -> dict[str, object]:
    """La fenêtre « Ajouter dans un thème » d'un élément (`type`, `id` : sa référence) :
    tous les thèmes de la vue de la personne, triés par label, avec `contains` vrai pour
    ceux qui le référencent déjà. Un thème au manifeste absent ou illisible n'y est pas.
    Un espace sans thème rend une liste vide : la fenêtre propose d'en créer un."""
    reference = Reference(kind.strip(), ident.strip())
    target = await _target(conn, crypto, workdir, space_id, branch_id, user)
    return await _read(target, lambda root: _memberships(root, reference))


@router.put("/-/appartenances")
async def set_memberships_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ThemesWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: MembershipsBody,
) -> dict[str, object]:
    """« Ajouter dans un thème » : l'élément est mis dans les thèmes cités, et dans eux
    seuls — ajouté à ceux qui ne l'ont pas, retiré de ceux qui l'ont et ne sont pas cités.
    Une seule écriture dans le brouillon, tout ou rien ; seuls les manifestes changent,
    jamais l'élément. Rend la liste relue (voir `GET`) et la révision du brouillon.

    Refusé : un thème cité introuvable ou illisible ; pour un ajout, un élément qui
    n'existe pas (une référence déjà là, même cassée, se retire). On ne range que ce qu'on
    peut lire, comme pour `POST /{slug}/references` : un élément de la cartographie
    demande `cartographie:read`, un document `documentation:read` (403)."""
    reference = Reference(body.type.strip(), body.id.strip())
    sight = await _sight(conn, user, space_id)
    if reference.type in REFERENCE_TYPES and not sight.sees(reference.type):
        raise ApiError("forbidden", status_code=403)
    target = await _target(conn, crypto, workdir, space_id, branch_id, user)

    def write(root: Path) -> dict[str, Any]:
        set_memberships(root, reference, body.themes)
        return _memberships(root, reference)

    payload, revision = await _write(
        target, f"range {reference.key} dans {len(set(body.themes))} thème(s)", write
    )
    return {**payload, "revision": revision}
