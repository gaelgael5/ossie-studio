"""La section « Définitions » : le glossaire métier de l'espace (ticket docflow 2b3be079,
epic « Définitions d'entreprise » b4ec4298).

Gael : « ajouter une section pour gérer les définitions d'entreprise ». Une définition est
une entrée de glossaire (terme, définition en Markdown, synonymes, domaine, responsable),
rangée dans `definitions/<clé>.yaml` (`definitions.format`). Les écritures vont dans le
brouillon de la personne, sur toute branche, et se publient avec le reste ; rien n'est
écrit en base. Capacités : `definitions:read` pour lire, `definitions:write` pour créer,
modifier et supprimer. Les routes servent l'écran comme une clé d'API, sur le modèle de
l'espace Contrats.

Liens (ticket 8b25f7c6) : une définition cite des objets de la cartographie (`objects`,
`type/CLÉ`) ; la fiche d'un objet retrouve les définitions qui le citent par le filtre
`object` de la liste. Les noms des objets ne sont montrés qu'à qui lit la cartographie.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field

from ossie_studio.api.cartographie import cartographie_target
from ossie_studio.api.common import DefinitionsRead, DefinitionsWrite
from ossie_studio.api.governance_common import CryptoDep, DraftWorkdirDep
from ossie_studio.cartographie.service import CartographieTarget
from ossie_studio.definitions.format import (
    DEFINITIONS_DIR,
    Definition,
    DefinitionError,
    DefinitionProblem,
    Glossary,
    definition_path,
    delete_definition,
    fold,
    is_valid_key,
    read_definitions,
    save_definition,
    summary_excerpt,
)
from ossie_studio.definitions.links import ObjectReader, hidden_entry
from ossie_studio.deps import ConnDep
from ossie_studio.drafts.store import db_get_draft, db_list_object_states
from ossie_studio.errors import ApiError
from ossie_studio.models import User
from ossie_studio.profiles.service import load_capabilities
from ossie_studio.spaces.workdir import WorkdirError

router = APIRouter(prefix="/api/spaces/{space_id}/branches/{branch_id}/definitions")

# Une définition se lit en quelques lignes ; au-delà, c'est une erreur.
MAX_TEXT_CHARS = 100_000

# Code d'erreur → statut HTTP (les autres : 422).
_STATUS = {
    "definition_not_found": 404,
    "definition_key_duplicate": 409,
    "definition_term_duplicate": 409,
    "definition_term_is_synonym": 409,
    "definition_synonym_is_term": 409,
}


class DefinitionFields(BaseModel):
    model_config = ConfigDict(extra="forbid")
    term: str
    text: str = Field(default="", max_length=MAX_TEXT_CHARS)
    synonyms: list[str] = Field(default_factory=list)
    domain: str = ""
    owner: str = ""
    # Objets de la cartographie concernés, `type/CLÉ` (ticket 8b25f7c6).
    objects: list[str] = Field(default_factory=list)


class CreateBody(DefinitionFields):
    key: str


def _error(exc: DefinitionError) -> ApiError:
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
    return replace(target, scope="definitions")


async def _states(conn: ConnDep, workdir: DraftWorkdirDep, branch_id: uuid.UUID) -> dict[str, str]:
    """État dans le brouillon (« created », « modified », « deleted ») des fichiers de
    définition, par chemin."""
    draft = await db_get_draft(conn, workdir.user_id, branch_id)
    if draft is None:
        return {}
    prefix = f"{DEFINITIONS_DIR}/"
    return {
        path: state
        for path, state in await db_list_object_states(conn, draft.id)
        if path.startswith(prefix)
    }


# --- Ce que l'écran reçoit -------------------------------------------------------------------


def _summary(found: Glossary, definition: Definition) -> dict[str, Any]:
    return {
        "key": definition.key,
        "term": definition.term,
        "synonyms": list(definition.synonyms),
        "domain": definition.domain,
        "owner": definition.owner,
        "excerpt": summary_excerpt(definition),
        "path": found.paths[definition.key],
        "problems": [p.payload() for p in found.problems_of(definition.key)],
    }


async def _sees_cartography(conn: ConnDep, user: User, space_id: uuid.UUID) -> bool:
    """La personne lit la cartographie de l'espace : les objets cités montrent leur nom."""
    return "cartographie:read" in await load_capabilities(conn, user, space_id)


def _detail(root: Path, key: str, see_objects: bool = True) -> dict[str, Any]:
    found = read_definitions(root)
    definition = found.get(key)
    if definition is None:
        # Un fichier présent mais pas lu comme une définition (illisible, clé d'un
        # autre fichier) : le refus dit pourquoi.
        path = definition_path(key)
        if not is_valid_key(key) or not (root / path).is_file():
            raise DefinitionError("definition_not_found", key=key)
        problem = next((p for p in found.problems if p.path == path), None)
        if problem is None:
            raise DefinitionError("definition_unreadable", key=key)
        raise DefinitionError(problem.code, **problem.args)
    reader = ObjectReader(root)
    objects = [reader.entry(r) if see_objects else hidden_entry(r) for r in definition.objects]
    return {**_summary(found, definition), "text": definition.text, "objects": objects}


def _with_state(item: dict[str, Any], states: dict[str, str]) -> dict[str, Any]:
    state = states.get(str(item["path"]))
    return {**item, "state": state if state in ("created", "modified") else None}


async def _read[T](
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    user: User,
    fn: Callable[[Path], T],
) -> T:
    target = await _target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        return await target.read(fn)
    except DefinitionError as exc:
        raise _error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None


async def _write(
    conn: ConnDep,
    crypto: CryptoDep,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    user: User,
    intent: str,
    key: str,
    fn: Callable[[Path], object],
) -> dict[str, object]:
    """Écrit dans le brouillon, puis rend la fiche relue et la révision du brouillon."""
    see_objects = await _sees_cartography(conn, user, space_id)

    def write(root: Path) -> dict[str, Any]:
        fn(root)
        return _detail(root, key, see_objects)

    target = await _target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        detail, revision = await target.write(intent, write)
    except DefinitionError as exc:
        raise _error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
    return {**_with_state(detail, await _states(conn, workdir, branch_id)), "revision": revision}


def _definition(key: str, body: DefinitionFields) -> Definition:
    return Definition(
        key=key,
        term=body.term,
        text=body.text,
        synonyms=tuple(body.synonyms),
        domain=body.domain,
        owner=body.owner,
        objects=tuple(body.objects),
    )


# --- Routes ----------------------------------------------------------------------------------


@router.get("")
async def list_definitions(
    conn: ConnDep,
    crypto: CryptoDep,
    user: DefinitionsRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    q: str = "",
    domain: str = "",
    object_ref: Annotated[str, Query(alias="object")] = "",
) -> dict[str, object]:
    """Les définitions de l'espace (vue de la personne), triées par terme, avec les
    problèmes vus à la lecture (dont ceux des fichiers illisibles) et les domaines
    utilisés. `q` cherche dans le terme, les synonymes et le texte, sans casse ni
    accents ; `domain` ne garde que ce domaine ; `object` (`type/CLÉ`) ne garde que les
    définitions qui citent cet objet de la cartographie (fiche de l'objet)."""

    def kept(d: Definition, needle: str) -> bool:
        return (
            (not needle or d.matches(needle))
            and (not domain or fold(d.domain) == fold(domain))
            and (not object_ref or object_ref in d.objects)
        )

    def read(root: Path) -> dict[str, Any]:
        found = read_definitions(root)
        needle = fold(q)
        items = [_summary(found, d) for d in found.definitions if kept(d, needle)]
        known = set(found.paths.values())
        orphans: list[DefinitionProblem] = [p for p in found.problems if p.path not in known]
        domains = sorted({d.domain for d in found.definitions if d.domain}, key=fold)
        return {
            "definitions": items,
            "problems": [p.payload() for p in orphans],
            "domains": domains,
            "total": len(found.definitions),
        }

    payload = await _read(conn, crypto, workdir, space_id, branch_id, user, read)
    states = await _states(conn, workdir, branch_id)
    return {**payload, "definitions": [_with_state(i, states) for i in payload["definitions"]]}


@router.post("", status_code=201)
async def create_definition(
    conn: ConnDep,
    crypto: CryptoDep,
    user: DefinitionsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    body: CreateBody,
) -> dict[str, object]:
    """Crée une définition (clé, terme, texte, synonymes, domaine, responsable, objets
    de la cartographie) dans le brouillon. Refusée si la clé est prise, si le terme ou le
    texte sont vides, si le terme ou un synonyme heurte une autre définition (le refus la
    nomme), ou si un objet cité n'existe pas."""
    key = body.key.strip()
    definition = _definition(key, body)
    return await _write(
        conn, crypto, workdir, space_id, branch_id, user,
        f"crée la définition {key}", key,
        lambda root: save_definition(root, definition, create=True),
    )  # fmt: skip


@router.get("/{key}")
async def get_definition(
    conn: ConnDep,
    crypto: CryptoDep,
    user: DefinitionsRead,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
) -> dict[str, object]:
    """La fiche d'une définition : terme, texte (Markdown), synonymes, domaine,
    responsable, les objets de la cartographie qu'elle cite (introuvables marqués
    `found: false` ; ni nom ni existence sans `cartographie:read`, `found: null`), et les
    problèmes vus à la lecture."""
    see_objects = await _sees_cartography(conn, user, space_id)
    detail = await _read(
        conn, crypto, workdir, space_id, branch_id, user, lambda r: _detail(r, key, see_objects)
    )
    return _with_state(detail, await _states(conn, workdir, branch_id))


@router.put("/{key}")
async def update_definition(
    conn: ConnDep,
    crypto: CryptoDep,
    user: DefinitionsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
    body: DefinitionFields,
) -> dict[str, object]:
    """Modifie une définition (la clé est figée), mêmes refus qu'à la création ; un
    objet déjà cité et disparu depuis peut rester cité."""
    definition = _definition(key, body)
    return await _write(
        conn, crypto, workdir, space_id, branch_id, user,
        f"modifie la définition {key}", key,
        lambda root: save_definition(root, definition, create=False),
    )  # fmt: skip


@router.delete("/{key}", status_code=204)
async def delete_definition_route(
    conn: ConnDep,
    crypto: CryptoDep,
    user: DefinitionsWrite,
    workdir: DraftWorkdirDep,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    key: str,
) -> None:
    """Supprime la définition : son fichier est marqué supprimé dans le brouillon."""
    target = await _target(conn, crypto, workdir, space_id, branch_id, user)
    try:
        await target.write(
            f"supprime la définition {key}", lambda root: delete_definition(root, key)
        )
    except DefinitionError as exc:
        raise _error(exc) from None
    except WorkdirError as exc:
        raise ApiError(exc.code, status_code=502) from None
