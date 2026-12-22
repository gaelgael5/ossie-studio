"""Remarques sur les objets publiés (epic « Remarques », ticket 1) : poser une remarque sur
un objet ou une de ses propriétés, la lire, y répondre.

Une remarque vise un fichier de l'espace par son chemin relatif à la racine (`path`),
et seulement s'il existe dans le **contenu publié** de la branche regardée : jamais un
brouillon. Rien ici n'écrit dans l'espace Git.

Droits (`remarks/policy.py`) : la garde de route exige de voir l'espace et le droit
« Remarques » sur lui ; chaque route vérifie en plus que la personne lit l'objet visé,
domaine du fichier et droits par type compris (`remarks/reading.py`, décision 2 de Gael
du 21/12/2026). Une remarque invisible répond 404, comme une remarque inconnue : son
existence n'est pas révélée.

Routes, sous `/api/spaces/{space_id}/remarks` (hors du chemin d'une branche : une
remarque n'est pas une écriture du brouillon) :
- `GET ?path=` : les remarques visibles d'un objet ;
- `GET /target?branch_id=&path=` : l'objet est-il publié, et les destinataires proposés ;
- `GET /people?path=&q=` : les personnes qui peuvent être taguées ;
- `POST` : créer ; `GET /{id}` : la remarque et sa conversation ;
- `POST /{id}/messages` : répondre ;
- `POST /{id}/resolve`, `POST /{id}/reopen` : résoudre, rouvrir (ticket 3).

Résoudre et rouvrir (`policy.may_resolve`) : l'auteur ou une personne taguée. Chacun
s'inscrit dans la conversation par un message système. Le geste est sans effet sur une
remarque déjà dans l'état demandé (deux clics, deux onglets) : la remarque est rendue
telle qu'elle est. Les remarques résolues sont purgées après `remarks_resolved_days`
(page « Paramètres ») par le ménage périodique de l'application.
"""

from __future__ import annotations

import re
import uuid
from typing import Annotated, Any

import asyncpg
import structlog
from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field

from ossie_studio.api.branches import WorkdirDep, space_credentials
from ossie_studio.api.common import require_all_capabilities
from ossie_studio.api.governance_common import CryptoDep
from ossie_studio.crypto import CryptoService
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError
from ossie_studio.models import User
from ossie_studio.profiles.service import load_capabilities, load_capabilities_of_active_users
from ossie_studio.remarks.policy import (
    REMARKS,
    SPACE_READ,
    VISIBILITIES,
    default_recipient_emails,
    may_resolve,
    may_take_part,
)
from ossie_studio.remarks.reading import SpaceReading, db_users
from ossie_studio.remarks.service import (
    db_add_message,
    db_create_remark,
    db_get_remark,
    db_list_remarks,
    db_parties,
    db_set_resolved,
    db_users_by_email,
    db_users_by_id,
    person_payload,
)
from ossie_studio.spaces.branch_service import db_get_branch
from ossie_studio.spaces.workdir import PathAuthors, WorkdirError, WorkdirManager

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/api/spaces/{space_id}/remarks")

RemarksUser = Annotated[User, Depends(require_all_capabilities(SPACE_READ, REMARKS))]

MAX_PATH = 1024
MAX_PROPERTY_PATH = 256
MAX_TEXT = 20_000
MAX_RECIPIENTS = 50
PEOPLE_LIMIT = 20
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def clean_path(raw: str) -> str:
    """Un chemin de fichier relatif à la racine de l'espace, sous sa forme canonique :
    segments non vides, ni `.` ni `..`, pas de séparateur Windows ni de caractère de
    contrôle, et pas d'option git en tête. Sinon `remark_path_invalid`."""
    path = raw.strip()
    parts = path.split("/")
    if (
        not path
        or len(path) > MAX_PATH
        or path.startswith("-")
        or "\\" in path
        or _CONTROL.search(path)
        or any(part in ("", ".", "..") for part in parts)
    ):
        raise ApiError("remark_path_invalid", status_code=422)
    return path


def clean_property_path(raw: str | None) -> str | None:
    """Le chemin d'une propriété dans l'objet (`name`, `properties.owner`) ; vide : None."""
    if raw is None or not raw.strip():
        return None
    value = raw.strip()
    if len(value) > MAX_PROPERTY_PATH or _CONTROL.search(value):
        raise ApiError("remark_path_invalid", status_code=422)
    return value


def clean_text(raw: str) -> str:
    text = raw.strip()
    if not text:
        raise ApiError("remark_text_empty", status_code=422)
    return text


async def sees(conn: asyncpg.Connection, user: User, space_id: uuid.UUID, path: str) -> bool:
    """La personne lit-elle l'objet de `path` (et donc ses remarques) ?"""
    caps = await load_capabilities(conn, user, space_id)
    return await SpaceReading(conn, space_id).sees(user, caps, path)


async def _require_part(
    conn: asyncpg.Connection, user: User, space_id: uuid.UUID, path: str
) -> None:
    """La garde de route a vu le droit ; ici, lire aussi l'objet visé."""
    if not await sees(conn, user, space_id, path):
        raise ApiError("forbidden", status_code=403)


async def _participants(conn: asyncpg.Connection, space_id: uuid.UUID, path: str) -> set[uuid.UUID]:
    """Les comptes actifs qui peuvent prendre part aux remarques de `path` : ils lisent
    l'objet, droits par type compris. Les capacités sont lues d'un bloc ; les droits par
    type, seulement pour qui tient déjà les capacités."""
    caps = await load_capabilities_of_active_users(conn, space_id)
    held = {user_id: c for user_id, c in caps.items() if may_take_part(c, path)}
    reading = SpaceReading(conn, space_id)
    users = await db_users(conn, held)
    return {
        user_id for user_id, user in users.items() if await reading.sees(user, held[user_id], path)
    }


async def _published_authors(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    manager: WorkdirManager,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    path: str,
) -> PathAuthors:
    branch = await db_get_branch(conn, branch_id)
    if branch is None or branch.space_id != space_id:
        raise ApiError("branch_not_found", status_code=404)
    space, username, token = await space_credentials(conn, crypto, space_id)
    try:
        return await manager.path_authors(
            space.id, branch.git_ref, space.repo_url, username, token, path
        )
    except WorkdirError as exc:
        if exc.code == "branch_not_found":
            return PathAuthors(exists=False)
        raise ApiError(exc.code, status_code=502) from None


@router.get("")
async def list_remarks(
    conn: ConnDep, user: RemarksUser, space_id: uuid.UUID, path: str = Query(...)
) -> dict[str, object]:
    target = clean_path(path)
    await _require_part(conn, user, space_id, target)
    return {"remarks": await db_list_remarks(conn, space_id, target, user.id)}


@router.get("/target")
async def remark_target(
    conn: ConnDep,
    crypto: CryptoDep,
    manager: WorkdirDep,
    user: RemarksUser,
    space_id: uuid.UUID,
    branch_id: uuid.UUID,
    path: str = Query(...),
) -> dict[str, object]:
    """Ce que le volet doit savoir avant de proposer « Nouvelle remarque » : l'objet
    existe-t-il dans le contenu publié de la branche (`published`), et les destinataires
    proposés (créateur et dernier auteur, s'ils prennent part, sans la personne)."""
    target = clean_path(path)
    await _require_part(conn, user, space_id, target)
    authors = await _published_authors(conn, crypto, manager, space_id, branch_id, target)
    if not authors.exists:
        return {"published": False, "recipients": []}
    allowed = await _participants(conn, space_id, target)
    rows = await db_users_by_email(conn, default_recipient_emails(authors))
    return {
        "published": True,
        "recipients": [
            person_payload(row) for row in rows if row["id"] in allowed and row["id"] != user.id
        ],
    }


@router.get("/people")
async def remark_people(
    conn: ConnDep,
    user: RemarksUser,
    space_id: uuid.UUID,
    path: str = Query(...),
    q: str = Query("", max_length=200),
) -> dict[str, object]:
    """Les personnes qui peuvent être taguées sur `path` (elles ont le droit et voient
    l'objet), sans la personne elle-même ; `q` filtre sur le nom et l'adresse."""
    target = clean_path(path)
    await _require_part(conn, user, space_id, target)
    allowed = await _participants(conn, space_id, target)
    allowed.discard(user.id)
    needle = q.strip().lower()
    people = [
        person_payload(row)
        for row in await db_users_by_id(conn, list(allowed))
        if not needle
        or needle in row["email"].lower()
        or needle in (row["display_name"] or "").lower()
    ]
    people.sort(key=lambda p: (str(p["label"]).lower(), str(p["email"]).lower()))
    return {"people": people[:PEOPLE_LIMIT]}


class RemarkBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    branch_id: uuid.UUID
    path: str = Field(max_length=MAX_PATH)
    property_path: str | None = Field(default=None, max_length=MAX_PROPERTY_PATH)
    visibility: str = Field(pattern="^(" + "|".join(VISIBILITIES) + ")$")
    text: str = Field(max_length=MAX_TEXT)
    recipients: list[uuid.UUID] = Field(default_factory=list, max_length=MAX_RECIPIENTS)


@router.post("", status_code=201)
async def create_remark(
    conn: ConnDep,
    crypto: CryptoDep,
    manager: WorkdirDep,
    user: RemarksUser,
    space_id: uuid.UUID,
    body: RemarkBody,
) -> dict[str, object]:
    target = clean_path(body.path)
    property_path = clean_property_path(body.property_path)
    text = clean_text(body.text)
    await _require_part(conn, user, space_id, target)
    authors = await _published_authors(conn, crypto, manager, space_id, body.branch_id, target)
    if not authors.exists:
        raise ApiError("remark_object_unpublished", status_code=409)
    # L'auteur ne se tague pas lui-même ; un destinataire doit pouvoir prendre part.
    wanted = list(dict.fromkeys(r for r in body.recipients if r != user.id))
    if wanted:
        allowed = await _participants(conn, space_id, target)
        for recipient in wanted:
            if recipient not in allowed:
                raise ApiError("remark_recipient_invalid", status_code=422, id=str(recipient))
    remark_id = await db_create_remark(
        conn,
        space_id=space_id,
        path=target,
        property_path=property_path,
        visibility=body.visibility,
        author=user,
        body=text,
        recipient_ids=wanted,
        object_kinds=await SpaceReading(conn, space_id).kinds(target),
    )
    log.info(
        "remark_created",
        remark_id=str(remark_id),
        space_id=str(space_id),
        visibility=body.visibility,
        recipients=len(wanted),
    )
    return await _detail(conn, user, space_id, remark_id)


async def _visible(
    conn: asyncpg.Connection, user: User, space_id: uuid.UUID, remark_id: uuid.UUID
) -> dict[str, Any]:
    remark = await db_get_remark(conn, space_id, remark_id, user.id)
    if remark is None:
        raise ApiError("remark_not_found", status_code=404)
    # L'objet visé : la remarque ne montre rien de ce que la personne ne lit pas.
    if not await sees(conn, user, space_id, str(remark["path"])):
        raise ApiError("remark_not_found", status_code=404)
    return remark


async def _detail(
    conn: asyncpg.Connection, user: User, space_id: uuid.UUID, remark_id: uuid.UUID
) -> dict[str, Any]:
    """La remarque visible, et `can_resolve` : la personne peut-elle la résoudre ou la
    rouvrir (l'écran montre le bouton seulement alors)."""
    remark = await _visible(conn, user, space_id, remark_id)
    parties = await db_parties(conn, remark_id)
    return {**remark, "can_resolve": may_resolve(parties, user.id)}


@router.get("/{remark_id}")
async def get_remark(
    conn: ConnDep, user: RemarksUser, space_id: uuid.UUID, remark_id: uuid.UUID
) -> dict[str, object]:
    return await _detail(conn, user, space_id, remark_id)


async def _set_resolved(
    conn: asyncpg.Connection, user: User, space_id: uuid.UUID, remark_id: uuid.UUID, resolved: bool
) -> dict[str, Any]:
    remark = await _detail(conn, user, space_id, remark_id)
    if not remark["can_resolve"]:
        raise ApiError("remark_resolve_forbidden", status_code=403)
    if await db_set_resolved(conn, remark_id, user, resolved):
        log.info(
            "remark_resolved" if resolved else "remark_reopened",
            remark_id=str(remark_id),
            space_id=str(space_id),
        )
    return await _detail(conn, user, space_id, remark_id)


@router.post("/{remark_id}/resolve")
async def resolve_remark(
    conn: ConnDep, user: RemarksUser, space_id: uuid.UUID, remark_id: uuid.UUID
) -> dict[str, object]:
    return await _set_resolved(conn, user, space_id, remark_id, True)


@router.post("/{remark_id}/reopen")
async def reopen_remark(
    conn: ConnDep, user: RemarksUser, space_id: uuid.UUID, remark_id: uuid.UUID
) -> dict[str, object]:
    return await _set_resolved(conn, user, space_id, remark_id, False)


class MessageBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(max_length=MAX_TEXT)


@router.post("/{remark_id}/messages", status_code=201)
async def reply_to_remark(
    conn: ConnDep,
    user: RemarksUser,
    space_id: uuid.UUID,
    remark_id: uuid.UUID,
    body: MessageBody,
) -> dict[str, object]:
    text = clean_text(body.text)
    await _visible(conn, user, space_id, remark_id)
    message = await db_add_message(conn, remark_id, user, text)
    log.info("remark_replied", remark_id=str(remark_id), space_id=str(space_id))
    return message
