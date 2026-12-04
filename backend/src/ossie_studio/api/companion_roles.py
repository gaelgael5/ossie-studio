"""Catalogue des rôles d'agent, section du back-office des compagnons
(`/api/admin/companion-roles`, epic « Compagnons — lot 2 », ticket 35bdf5ea) : créer,
modifier, supprimer un rôle. Lecture : `companions:read` ; le reste : `companions:write`,
comme le reste du back-office des compagnons.

Un rôle ne porte que des consignes : il n'élargit jamais les droits du compagnon.
Chaque changement est une ligne du journal d'audit. Aucune session en cours n'est
fermée ni modifiée : les consignes d'un rôle se lisent à l'ouverture d'une session.
"""

from __future__ import annotations

import uuid
from typing import Any

import structlog
from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from ossie_studio.api.common import CompanionsRead, CompanionsWrite
from ossie_studio.audit.service import CREATED, DELETED, UPDATED, audited
from ossie_studio.companions.roles import (
    DESCRIPTION_MAX,
    INSTRUCTIONS_MAX,
    LABEL_MAX,
    CompanionRole,
    RoleInput,
    RoleLabelTakenError,
    clean_role,
    db_create_role,
    db_delete_role,
    db_get_role,
    db_list_roles,
    db_update_role,
    invalid_fields,
)
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/api/admin/companion-roles", tags=["companions"])

AUDIT_TYPE = "companion_role"


class RoleBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Les bornes sont vérifiées par `invalid_fields`, pour un refus nommé et traduit.
    label: str = ""
    description: str = ""
    instructions: str = ""


def _payload(role: CompanionRole) -> dict[str, Any]:
    return {
        "id": str(role.id),
        "label": role.label,
        "description": role.description,
        "instructions": role.instructions,
        # Personnes qui ont choisi ce rôle : affiché à la confirmation de suppression.
        "users": role.users,
        "created_at": role.created_at.isoformat(),
        "updated_at": role.updated_at.isoformat(),
    }


def _input(body: RoleBody) -> RoleInput:
    role = clean_role(body.label, body.description, body.instructions)
    fields = invalid_fields(role)
    if fields:
        raise ApiError("invalid_request", status_code=400, fields=fields)
    return role


def _not_found() -> ApiError:
    return ApiError("companion_role_not_found", status_code=404)


def _taken(label: str) -> ApiError:
    return ApiError("companion_role_label_taken", status_code=409, label=label)


@router.get("")
async def list_roles(conn: ConnDep, _user: CompanionsRead) -> dict[str, Any]:
    return {
        "roles": [_payload(role) for role in await db_list_roles(conn)],
        "limits": {
            "label": LABEL_MAX,
            "description": DESCRIPTION_MAX,
            "instructions": INSTRUCTIONS_MAX,
        },
    }


@router.get("/{role_id}")
async def get_role(role_id: uuid.UUID, conn: ConnDep, _user: CompanionsRead) -> dict[str, Any]:
    """Le rôle relu, avec le nombre de personnes qui l'ont choisi maintenant : c'est
    ce que l'écran affiche avant de confirmer une suppression."""
    role = await db_get_role(conn, role_id)
    if role is None:
        raise _not_found()
    return _payload(role)


@router.post("", status_code=201)
async def create_role(body: RoleBody, conn: ConnDep, user: CompanionsWrite) -> dict[str, Any]:
    wanted = _input(body)
    try:
        async with audited(conn, user, CREATED, AUDIT_TYPE) as entry:
            role = await db_create_role(conn, wanted)
            entry.target(role.id, role.label)
    except RoleLabelTakenError:
        raise _taken(wanted.label) from None
    log.info("companion_role_created", role_id=str(role.id), author=user.email)
    return _payload(role)


@router.put("/{role_id}")
async def update_role(
    role_id: uuid.UUID, body: RoleBody, conn: ConnDep, user: CompanionsWrite
) -> dict[str, Any]:
    wanted = _input(body)
    before = await db_get_role(conn, role_id)
    if before is None:
        raise _not_found()
    changed = [
        name
        for name in ("label", "description", "instructions")
        if getattr(before, name) != getattr(wanted, name)
    ]
    if not changed:
        return _payload(before)
    detail: dict[str, Any] = {"changed": changed}
    if "label" in changed:
        detail["previous_label"] = before.label
    try:
        async with audited(conn, user, UPDATED, AUDIT_TYPE, role_id, wanted.label, detail):
            role = await db_update_role(conn, role_id, wanted)
            if role is None:  # supprimé entre la lecture et l'écriture
                raise _not_found()
    except RoleLabelTakenError:
        raise _taken(wanted.label) from None
    log.info("companion_role_updated", role_id=str(role_id), changed=changed, author=user.email)
    return _payload(role)


@router.delete("/{role_id}")
async def delete_role(role_id: uuid.UUID, conn: ConnDep, user: CompanionsWrite) -> dict[str, Any]:
    async with audited(conn, user, DELETED, AUDIT_TYPE, role_id) as entry:
        deleted = await db_delete_role(conn, role_id)
        if deleted is None:
            raise _not_found()
        label, users = deleted
        entry.target(role_id, label)
        # Le choix de ces personnes est vidé par la base ; leur compagnon démarrera
        # sans consignes de rôle, et leur page leur demandera d'en choisir un.
        entry.detail = {"users": users}
    log.info("companion_role_deleted", role_id=str(role_id), users=users, author=user.email)
    return {"ok": True, "users": users}
