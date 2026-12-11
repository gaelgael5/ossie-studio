"""L'espace « Documentation » : l'arborescence des documents de l'espace de travail (ticket
docflow ecd59686, epic « Documentation — un espace unique pour les documents » 7609b4d5).

Gael : « Nous allons ajouter un espace documentation dans les menus principaux. Dedans on
aura la possibilité sur la gauche de voir l'arborescence des répertoires et les
documents. » Les documents vivent sous `documentation/` (`documentation.format`) : locaux
(Markdown), copies de raw en lecture seule, liens externes (un titre et une URL). Les
écritures vont dans le brouillon de la personne, sur toute branche, et se publient avec le
reste ; rien n'est écrit en base. Capacités : `documentation:read` pour lire,
`documentation:write` pour créer, modifier, déplacer et supprimer. Les routes servent
l'écran comme une clé d'API, sur le modèle de la section « Définitions ».

Copies de raw (ticket b390e4c0) : « Copier dans la documentation » se fait depuis
l'Explorateur raw, sur un document (`POST /copies`) ; la copie garde la liaison avec son
original (source, chemin, empreinte). Quand une collecte change l'original, l'arborescence
le dit (`origin.state` : `changed`) et la personne décide de rafraîchir
(`POST /rafraichissements`) — jamais de mise à jour automatique. Un même original peut
être copié plusieurs fois : chaque copie se rafraîchit pour elle-même.

Contrats documentés (ticket cdebc9cc) : l'arborescence rend aussi `contracts`, les
contrats qui ont au moins un document (`documentation.virtual`) — pour qui peut lire
l'espace Contrats. L'écran en fait un répertoire virtuel ; rien n'est écrit sous
`documentation/`, et un document de contrat s'ouvre par les routes de l'espace Contrats.

Répertoires thématiques (ticket 5c0bd047, epic « Thèmes ») : l'arborescence rend aussi
`themes`, les thèmes de l'espace avec **tous** leurs éléments et leurs documents locaux
(`documentation.virtual`, sous la forme de l'écran d'un thème) — pour qui peut lire les
thèmes. Là encore l'écran en fait des répertoires virtuels, et rien n'est écrit sous
`documentation/`.

L'identité d'un document (`<répertoire>/<slug>`) et celle d'un répertoire contiennent des
`/` : elles se lisent en fin de chemin (`/documents/{id}`, `/repertoires/{id}`) ; un geste
qui porte sur un document (déplacer) reçoit son identité dans le corps.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from ossie_studio.api.cartographie import cartographie_target
from ossie_studio.api.common import DocumentationRead, DocumentationWrite, SourcesRead
from ossie_studio.api.governance_common import CryptoDep, DraftWorkdirDep
from ossie_studio.cartographie.service import CartographieTarget
from ossie_studio.contrats.format import source_known
from ossie_studio.contrats.raw import RawContracts
from ossie_studio.deps import ConnDep
from ossie_studio.documentation.format import (
    DOCUMENTATION_DIR,
    NATURE_LINK,
    NATURE_LOCAL,
    NATURE_RAW_COPY,
    Directory,
    DocProblem,
    Document,
    DocumentationError,
    Origin,
    Tree,
    create_directory,
    delete_directory,
    delete_document,
    directory_manifest,
    find_document,
    join_id,
    move_document,
    origin_state,
    read_document,
    read_tree,
    rename_directory,
    save_link,
    save_local,
    save_raw_copy,
)
from ossie_studio.documentation.virtual import contract_directories, theme_directories
from ossie_studio.drafts.store import db_get_draft, db_list_object_states
from ossie_studio.errors import ApiError
from ossie_studio.models import User
from ossie_studio.parsers.markdown import DOCS_DIR
from ossie_studio.profiles.service import load_capabilities
from ossie_studio.sources.paths import is_valid_source_slug
from ossie_studio.sources.raw_store import RawObject, db_get_raw_object
from ossie_studio.spaces.workdir import WorkdirError
from ossie_studio.themes.format import THEMES_DIR
from ossie_studio.themes.shown import Sight

router = APIRouter(prefix="/api/spaces/{space_id}/branches/{branch_id}/documentation")

# Un document se lit en quelques pages ; au-delà, c'est une erreur.
MAX_TEXT_CHARS = 1_000_000

# Code d'erreur → statut HTTP (les autres : 422).
_STATUS = {
    "documentation_not_found": 404,
    "documentation_directory_not_found": 404,
    "documentation_document_exists": 409,
    "documentation_directory_exists": 409,
    "documentation_directory_not_empty": 409,
    "documentation_readonly": 409,
}


class CreateDocumentBody(BaseModel):
    """Un document à créer : local (du Markdown ; sans texte, il commence par son titre)
    ou lien externe (un titre et une URL)."""

    model_config = ConfigDict(extra="forbid")
    directory: str = ""
    slug: str
    nature: Literal["local", "link"] = "local"
    title: str = ""
    text: str | None = Field(default=None, max_length=MAX_TEXT_CHARS)
    url: str = ""


class UpdateDocumentBody(BaseModel):
    """Le texte d'un document local, ou le titre et l'URL d'un lien externe."""

    model_config = ConfigDict(extra="forbid")
    text: str | None = Field(default=None, max_length=MAX_TEXT_CHARS)
    title: str | None = None
    url: str | None = None


class CopyBody(BaseModel):
    """Un document de raw à copier : sa source et son chemin dans le dépôt de la source
    (sans `docs/`), et l'emplacement de la copie dans la Documentation."""

    model_config = ConfigDict(extra="forbid")
    source: str
    path: str
    directory: str = ""
    slug: str


class RefreshBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str


class MoveBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    directory: str = ""


class CreateDirectoryBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    parent: str = ""
    slug: str
    title: str = ""


class RenameDirectoryBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str


def _error(exc: DocumentationError) -> ApiError:
    return ApiError(exc.code, status_code=_STATUS.get(exc.code, 422), **exc.args_dict)


async def _target(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    user: User,
) -> CartographieTarget:
    target = await cartographie_target(conn, crypto, workdir, space_id, branch_id, user)
    return replace(target, scope="documentation")


async def _states(
    conn: ConnDep,
    workdir: DraftWorkdirDep,
    branch_id: uuid.UUID,
    folders: tuple[str, ...] = (DOCUMENTATION_DIR,),
) -> dict[str, str]:
    """État dans le brouillon (« created », « modified », « deleted ») des fichiers de
    `documentation/`, par chemin. `folders` : les dossiers lus (l'arborescence y joint
    `themes/`, pour les documents locaux aux thèmes)."""
    draft = await db_get_draft(conn, workdir.user_id, branch_id)
    if draft is None:
        return {}
    prefixes = tuple(f"{folder}/" for folder in folders)
    return {
        path: state
        for path, state in await db_list_object_states(conn, draft.id)
        if path.startswith(prefixes)
    }


# --- Ce que l'écran reçoit -------------------------------------------------------------------


def _problems(problems: list[DocProblem]) -> list[dict[str, object]]:
    return [p.payload() for p in problems]


def _document(
    root: Path, document: Document, problems: list[DocProblem], raw: RawContracts | None
) -> dict[str, Any]:
    """Un document tel que l'arborescence le montre. Pour une copie de raw : sa liaison et
    l'état de l'original (`current`, `changed`, `missing`, `unknown`)."""
    out: dict[str, Any] = {
        "id": document.id,
        "directory": document.directory,
        "slug": document.slug,
        "nature": document.nature,
        "title": document.title,
        "path": document.file,
        "files": list(document.files),
        "readonly": document.readonly,
        "problems": _problems(problems),
    }
    if document.nature == NATURE_LINK:
        out["url"] = document.url
    if document.nature == NATURE_RAW_COPY:
        origin = document.origin
        out["origin"] = {
            "source": origin.source if origin else "",
            "path": origin.path if origin else "",
            "state": origin_state(root, origin, raw),
        }
    return out


def _directory(directory: Directory) -> dict[str, Any]:
    return {
        "id": directory.id,
        "parent": directory.parent,
        "slug": directory.slug,
        "title": directory.title,
    }


def _tree(
    root: Path, raw: RawContracts | None, *, contracts: bool = False, themes: Sight | None = None
) -> dict[str, Any]:
    """`contracts` : joindre les contrats documentés (répertoire virtuel, ticket cdebc9cc).
    `themes` : joindre les thèmes et leur contenu (répertoires thématiques, ticket
    5c0bd047), avec ce que la personne peut lire de leurs éléments ; None : sans les
    thèmes."""
    tree: Tree = read_tree(root)
    attached = {path for d in tree.documents for path in d.files}
    return {
        "directories": [_directory(d) for d in tree.directories],
        "documents": [_document(root, d, tree.problems_of(d), raw) for d in tree.documents],
        # Les problèmes qui ne tiennent à aucun document lu : nom invalide, fichier d'un
        # autre genre, annexe restée seule, manifeste de répertoire illisible.
        "problems": _problems([p for p in tree.problems if p.path not in attached]),
        "contracts": [c.payload() for c in contract_directories(root, raw)] if contracts else [],
        "themes": theme_directories(root, themes) if themes is not None else [],
    }


def _detail(root: Path, doc_id: str, raw: RawContracts | None) -> dict[str, Any]:
    document, text = read_document(root, doc_id)
    problems = read_tree(root).problems_of(document)
    return {**_document(root, document, problems, raw), "text": text}


def _state_of(files: list[str], states: dict[str, str]) -> str | None:
    """L'état du document dans le brouillon : créé si l'un de ses fichiers l'est, sinon
    modifié si l'un l'est."""
    found = {states.get(path) for path in files}
    return "created" if "created" in found else "modified" if "modified" in found else None


def _with_state(item: dict[str, Any], states: dict[str, str]) -> dict[str, Any]:
    return {**item, "state": _state_of(list(item["files"]), states)}


def _theme_with_states(theme: dict[str, Any], states: dict[str, str]) -> dict[str, Any]:
    """Un thème de l'arborescence, avec l'état dans le brouillon de ses documents locaux."""
    documents = [{**d, "state": _state_of([str(d["path"])], states)} for d in theme["documents"]]
    return {**theme, "documents": documents}


def _directory_with_state(item: dict[str, Any], states: dict[str, str]) -> dict[str, Any]:
    state = states.get(directory_manifest(str(item["id"])))
    return {**item, "state": state if state in ("created", "modified") else None}


async def _read[T](target: CartographieTarget, fn: Callable[[Path], T]) -> T:
    try:
        return await target.read(fn)
    except DocumentationError as exc:
        raise _error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None


async def _write[T](
    target: CartographieTarget, intent: str, fn: Callable[[Path], T]
) -> tuple[T, str | None]:
    """Écrit dans le brouillon ; rend ce que rend `fn` et la révision du brouillon."""
    try:
        return await target.write(intent, fn)
    except DocumentationError as exc:
        raise _error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None


async def _write_document(
    conn: ConnDep,
    workdir: DraftWorkdirDep,
    branch_id: uuid.UUID,
    target: CartographieTarget,
    intent: str,
    fn: Callable[[Path], Document],
) -> dict[str, object]:
    """Écrit un document dans le brouillon, puis rend sa fiche relue, son état dans le
    brouillon et la révision du brouillon."""
    raw = target.contracts_raw

    def write(root: Path) -> dict[str, Any]:
        return _detail(root, fn(root).id, raw)

    detail, revision = await _write(target, intent, write)
    return {**_with_state(detail, await _states(conn, workdir, branch_id)), "revision": revision}


# --- Arborescence et documents --------------------------------------------------------------


@router.get("")
async def get_tree(
    conn: ConnDep,
    crypto: CryptoDep,
    user: DocumentationRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> dict[str, object]:
    """L'arborescence de l'espace Documentation dans la vue de la personne : les
    répertoires (nom affiché, parent), les documents (nature, titre, emplacement, état
    dans le brouillon ; pour une copie de raw, sa liaison et l'état de l'original) et les
    problèmes vus à la lecture. Un espace sans `documentation/` rend une arborescence
    vide. Les filtres (nature, texte) se font à l'écran.

    `contracts` : les contrats qui ont au moins un document, avec leurs documents — vide
    pour qui ne peut pas lire l'espace Contrats (`contrats:read`).

    `themes` : les thèmes de l'espace, triés par label, chacun `{slug, label, elements,
    documents}` sous la forme de l'écran d'un thème — `elements` : toutes ses références
    (`type`, `id`, `title`, ce que le type ajoute ; `exists` faux pour une référence
    cassée, nul sans le droit de lire l'élément) ; `documents` : ses documents locaux
    (`slug`, `title`, `path`, `state`). Vide pour qui ne peut pas lire les thèmes
    (`themes:read`)."""
    target = await _target(conn, crypto, workdir, space_id, branch_id, user)
    capabilities = await load_capabilities(conn, user, space_id)
    contracts = "contrats:read" in capabilities
    themes = Sight.of(capabilities) if "themes:read" in capabilities else None
    payload = await _read(
        target, lambda root: _tree(root, target.contracts_raw, contracts=contracts, themes=themes)
    )
    states = await _states(conn, workdir, branch_id, (DOCUMENTATION_DIR, THEMES_DIR))
    return {
        **payload,
        "directories": [_directory_with_state(d, states) for d in payload["directories"]],
        "documents": [_with_state(d, states) for d in payload["documents"]],
        "themes": [_theme_with_states(t, states) for t in payload["themes"]],
    }


@router.post("/documents", status_code=201)
async def create_document(
    conn: ConnDep,
    crypto: CryptoDep,
    user: DocumentationWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: CreateDocumentBody,
) -> dict[str, object]:
    """Crée un document dans le brouillon : local (Markdown ; sans texte, il commence par
    son titre) ou lien externe (titre et URL). Refusé si le slug est déjà pris dans le
    répertoire, si l'emplacement est invalide, ou, pour un lien, si le titre est vide ou
    l'URL invalide."""
    doc_id = join_id(body.directory.strip().strip("/"), body.slug.strip())
    title = body.title.strip()
    target = await _target(conn, crypto, workdir, space_id, branch_id, user)

    def write(root: Path) -> Document:
        if body.nature == NATURE_LINK:
            return save_link(root, doc_id, title, body.url, create=True)
        text = body.text if body.text is not None else (f"# {title}\n" if title else "")
        return save_local(root, doc_id, text, create=True)

    return await _write_document(
        conn, workdir, branch_id, target, f"crée le document {doc_id}", write
    )


@router.post("/deplacements")
async def move_document_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: DocumentationWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: MoveBody,
) -> dict[str, object]:
    """Déplace un document dans un autre répertoire (vide : la racine) : même slug, même
    nature, même liaison. Refusé si le répertoire n'existe pas ou si le slug y est pris."""
    directory = body.directory.strip().strip("/")
    target = await _target(conn, crypto, workdir, space_id, branch_id, user)
    return await _write_document(
        conn, workdir, branch_id, target,
        f"déplace le document {body.id} vers {directory or 'la racine'}",
        lambda root: move_document(root, body.id, directory),
    )  # fmt: skip


@router.get("/documents/{doc_id:path}")
async def get_document(
    conn: ConnDep,
    crypto: CryptoDep,
    user: DocumentationRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    doc_id: str,
) -> dict[str, object]:
    """Un document : sa nature, son titre, son texte Markdown (vide pour un lien externe),
    l'URL d'un lien, la liaison d'une copie de raw et l'état de son original, et ses
    problèmes."""
    target = await _target(conn, crypto, workdir, space_id, branch_id, user)
    detail = await _read(target, lambda root: _detail(root, doc_id, target.contracts_raw))
    return _with_state(detail, await _states(conn, workdir, branch_id))


@router.put("/documents/{doc_id:path}")
async def update_document(
    conn: ConnDep,
    crypto: CryptoDep,
    user: DocumentationWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    doc_id: str,
    body: UpdateDocumentBody,
) -> dict[str, object]:
    """Modifie un document : le texte d'un document local, ou le titre et l'URL d'un lien
    externe. Une copie de raw est en lecture seule (`documentation_readonly`)."""
    target = await _target(conn, crypto, workdir, space_id, branch_id, user)

    def write(root: Path) -> Document:
        document = find_document(root, doc_id)
        if document is None:
            raise DocumentationError("documentation_not_found", id=doc_id)
        if document.nature == NATURE_LINK:
            title = body.title if body.title is not None else document.title
            url = body.url if body.url is not None else document.url
            return save_link(root, doc_id, title, url, create=False)
        if document.nature == NATURE_LOCAL and body.text is None:
            raise DocumentationError("documentation_nature_mismatch", id=doc_id)
        return save_local(root, doc_id, body.text or "", create=False)

    return await _write_document(
        conn, workdir, branch_id, target, f"modifie le document {doc_id}", write
    )


@router.delete("/documents/{doc_id:path}", status_code=204)
async def delete_document_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: DocumentationWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    doc_id: str,
) -> None:
    """Supprime le document : ses fichiers sont marqués supprimés dans le brouillon. Une
    copie de raw se supprime comme les autres (l'original n'est pas touché)."""
    target = await _target(conn, crypto, workdir, space_id, branch_id, user)
    await _write(
        target, f"supprime le document {doc_id}", lambda root: delete_document(root, doc_id)
    )


# --- Copies de raw (ticket b390e4c0) ---------------------------------------------------------


async def _original(
    conn: ConnDep, space_id: uuid.UUID, source: str, path: str, *, status_code: int
) -> RawObject:
    """Le document d'origine dans le raw de l'espace (en base) ; refusé s'il n'y est plus."""
    found = (
        await db_get_raw_object(conn, space_id, source, f"{DOCS_DIR}/{path}")
        if is_valid_source_slug(source) and path
        else None
    )
    if found is None:
        raise ApiError("documentation_original_missing", status_code=status_code)
    return found.current


@router.post("/copies", status_code=201)
async def copy_raw_document(
    conn: ConnDep,
    crypto: CryptoDep,
    user: DocumentationWrite,
    _: SourcesRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: CopyBody,
) -> dict[str, object]:
    """« Copier dans la documentation » : copie un document de raw (un Markdown collecté
    sous `docs/`) dans le répertoire choisi, avec sa liaison (source, chemin, empreinte
    de la version copiée). La copie est en lecture seule. Le même original se copie
    autant de fois qu'on veut, sous des slugs ou dans des répertoires différents.
    Refusé si le document n'est plus dans raw, si la source n'est pas dans la vue (sauf
    une source en attente de publication, déclarée dans le brouillon d'une autre personne :
    permis, décision de Gael du 11/12/2026, ticket 15183a72), ou si le slug est pris.
    Lire raw demande aussi `sources:read`."""
    path = body.path.strip()
    doc_id = join_id(body.directory.strip().strip("/"), body.slug.strip())
    target = await _target(conn, crypto, workdir, space_id, branch_id, user)
    original = await _original(conn, space_id, body.source, path, status_code=404)
    origin = Origin(body.source, path, original.checksum)

    def write(root: Path) -> Document:
        if not source_known(root, target.contracts_raw, body.source):
            raise ApiError("documentation_original_missing", status_code=404)
        return save_raw_copy(root, doc_id, origin, original.content, create=True)

    return await _write_document(
        conn, workdir, branch_id, target,
        f"copie le document {body.source}/{path} dans {doc_id}", write,
    )  # fmt: skip


@router.post("/rafraichissements")
async def refresh_raw_copy(
    conn: ConnDep,
    crypto: CryptoDep,
    user: DocumentationWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: RefreshBody,
) -> dict[str, object]:
    """« Rafraîchir » : remplace le contenu d'une copie par celui de son original et met
    à jour la liaison (l'empreinte de la version reprise), dans le brouillon. C'est la
    personne qui le demande : rien ne se rafraîchit seul. Les autres copies du même
    original ne bougent pas. Refusé si le document n'est pas une copie de raw, ou si
    l'original n'existe plus (fichier ou source supprimés) : la copie reste lisible."""
    target = await _target(conn, crypto, workdir, space_id, branch_id, user)

    def origin_of(root: Path) -> Origin:
        document, _text = read_document(root, body.id)
        if document.nature != NATURE_RAW_COPY:
            raise DocumentationError("documentation_not_raw_copy", id=body.id)
        if document.origin is None or not source_known(
            root, target.contracts_raw, document.origin.source
        ):
            raise ApiError("documentation_original_missing", status_code=409)
        return document.origin

    origin = await _read(target, origin_of)
    original = await _original(conn, space_id, origin.source, origin.path, status_code=409)
    refreshed = Origin(origin.source, origin.path, original.checksum)
    return await _write_document(
        conn, workdir, branch_id, target,
        f"rafraîchit la copie {body.id} depuis {origin.source}/{origin.path}",
        lambda root: save_raw_copy(root, body.id, refreshed, original.content, create=False),
    )  # fmt: skip


# --- Répertoires ---------------------------------------------------------------------------


async def _write_directory(
    conn: ConnDep,
    workdir: DraftWorkdirDep,
    branch_id: uuid.UUID,
    target: CartographieTarget,
    intent: str,
    fn: Callable[[Path], Directory],
) -> dict[str, object]:
    directory, revision = await _write(target, intent, fn)
    states = await _states(conn, workdir, branch_id)
    return {**_directory_with_state(_directory(directory), states), "revision": revision}


@router.post("/repertoires", status_code=201)
async def create_directory_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: DocumentationWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: CreateDirectoryBody,
) -> dict[str, object]:
    """Crée un répertoire (son slug est son nom sur le disque ; `title` est le nom
    affiché) dans le brouillon. Refusé si le chemin est invalide ou s'il existe déjà."""
    dir_id = join_id(body.parent.strip().strip("/"), body.slug.strip())
    target = await _target(conn, crypto, workdir, space_id, branch_id, user)
    return await _write_directory(
        conn, workdir, branch_id, target,
        f"crée le répertoire {dir_id}",
        lambda root: create_directory(root, dir_id, body.title),
    )  # fmt: skip


@router.put("/repertoires/{dir_id:path}")
async def rename_directory_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: DocumentationWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    dir_id: str,
    body: RenameDirectoryBody,
) -> dict[str, object]:
    """Renomme un répertoire : son nom affiché change, son slug — donc le chemin de ses
    documents — ne change pas."""
    target = await _target(conn, crypto, workdir, space_id, branch_id, user)
    return await _write_directory(
        conn, workdir, branch_id, target,
        f"renomme le répertoire {dir_id}",
        lambda root: rename_directory(root, dir_id, body.title),
    )  # fmt: skip


@router.delete("/repertoires/{dir_id:path}", status_code=204)
async def delete_directory_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: DocumentationWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    dir_id: str,
    recursive: bool = False,
) -> None:
    """Supprime un répertoire. Non vide, il n'est supprimé qu'avec `recursive=true`
    (l'écran demande confirmation) : sinon `documentation_directory_not_empty`, avec le
    nombre d'éléments qu'il contient."""
    target = await _target(conn, crypto, workdir, space_id, branch_id, user)
    await _write(
        target,
        f"supprime le répertoire {dir_id}",
        lambda root: delete_directory(root, dir_id, recursive=recursive),
    )
