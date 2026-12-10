"""Règles de choix du moteur, section du back-office des compagnons
(`/api/admin/companion-choice-rules`, epic « Compagnons — lot 3 », ticket ecde63ad).

Lecture : `companions:read` ; écriture : `companions:write`, comme le reste du back-office
des compagnons — une personne qui n'administre pas les compagnons ne lit ni ne modifie les
règles. Elle n'en voit que les effets, dans son propre choix (`/api/me/companion-choice`).

Chaque changement de règle est une ligne du journal d'audit (contrainte du ticket).
"""

from __future__ import annotations

import uuid
from typing import Any

import asyncpg
import structlog
from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from ossie_studio.api.common import CompanionsRead, CompanionsWrite
from ossie_studio.audit.service import CREATED, DELETED, UPDATED, audited
from ossie_studio.companions.choice_rules import (
    FIELD_CONNECTION_TWICE,
    FIELD_MODELS_REQUIRED,
    ChoiceRule,
    RuleInput,
    db_delete_rule,
    db_get_rule,
    db_list_rules,
    db_rule_by_role,
    db_save_rule,
)
from ossie_studio.companions.connections import (
    FIELD_MODEL_INVALID,
    MODEL_MAX,
    MODELS_MAX,
    clean_models,
    db_list_connections,
)
from ossie_studio.companions.roles import db_list_roles
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/api/admin/companion-choice-rules", tags=["companions"])

AUDIT_TYPE = "companion_choice_rule"
# Libellé figé dans l'audit pour la règle de tout le monde (l'écran le traduit par `target`).
EVERYONE_LABEL = "everyone"


class RuleConnectionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    connection_id: uuid.UUID
    # None : tous les modèles ; sinon la sélection (noms saisis pour une clé personnelle,
    # décision 7), qui ne peut pas être vide.
    models: list[str] | None = None


class RuleBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # None : la règle de tout le monde.
    role_id: uuid.UUID | None = None
    copilot: bool = False
    connections: list[RuleConnectionBody] = Field(default_factory=list, max_length=200)


def _rule_payload(rule: ChoiceRule) -> dict[str, Any]:
    return {
        "id": str(rule.id),
        "role_id": str(rule.role_id) if rule.role_id else None,
        "role_label": rule.role_label,
        "copilot": rule.copilot,
        "connections": [
            {
                "connection_id": str(c.connection_id),
                "label": c.label,
                "models": list(c.models) if c.models is not None else None,
            }
            for c in rule.connections
        ],
        "updated_at": rule.updated_at.isoformat(),
    }


async def _payload(conn: asyncpg.Connection) -> dict[str, Any]:
    """Les règles, et ce qu'il faut à l'écran pour en écrire une : les rôles du catalogue et
    les connexions (jamais leur clé), dont les modèles autorisés forment le plafond."""
    return {
        "rules": [_rule_payload(r) for r in await db_list_rules(conn)],
        "roles": [{"id": str(r.id), "label": r.label} for r in await db_list_roles(conn)],
        "connections": [
            {
                "id": str(c.id),
                "label": c.label,
                "protocol": c.protocol,
                "models": list(c.models),
                "personal_keys": c.personal_keys,
                "has_key": c.has_key,
            }
            for c in await db_list_connections(conn)
        ],
        "limits": {"model": MODEL_MAX, "models": MODELS_MAX},
    }


def _input(body: RuleBody) -> RuleInput:
    fields: list[str] = []
    seen: set[uuid.UUID] = set()
    connections: list[tuple[uuid.UUID, tuple[str, ...] | None]] = []
    for item in body.connections:
        if item.connection_id in seen and FIELD_CONNECTION_TWICE not in fields:
            fields.append(FIELD_CONNECTION_TWICE)
        seen.add(item.connection_id)
        models = clean_models(item.models) if item.models is not None else None
        if models is not None and not models and FIELD_MODELS_REQUIRED not in fields:
            # Une sélection vide ne vaut pas « tous » : refusée plutôt que de tout ouvrir.
            fields.append(FIELD_MODELS_REQUIRED)
        if models and _invalid_models(models) and FIELD_MODEL_INVALID not in fields:
            fields.append(FIELD_MODEL_INVALID)
        connections.append((item.connection_id, models))
    if fields:
        raise ApiError("invalid_request", status_code=400, fields=fields)
    return RuleInput(body.role_id, body.copilot, tuple(connections))


def _invalid_models(models: tuple[str, ...]) -> bool:
    return len(models) > MODELS_MAX or any(
        len(m) > MODEL_MAX or not m.isprintable() for m in models
    )


def _summary(rule: ChoiceRule) -> dict[str, Any]:
    """Ce que l'audit garde d'une règle : des valeurs plates (`clean_detail`)."""
    return {
        "target": rule.scope,
        "copilot": rule.copilot,
        "connections": [c.label for c in rule.connections],
        "models": [f"{c.label}: {', '.join(c.models)}" for c in rule.connections if c.models],
    }


async def _check_targets(conn: asyncpg.Connection, wanted: RuleInput) -> None:
    """Rôle et connexions existent : refus nommés plutôt qu'une violation de clé étrangère
    en pleine transaction. La base tranche quand même (suppression concurrente)."""
    if wanted.role_id is not None:
        found = await conn.fetchval("SELECT 1 FROM companion_roles WHERE id = $1", wanted.role_id)
        if found is None:
            raise ApiError("companion_role_not_found", status_code=404)
    ids = [c for c, _ in wanted.connections]
    known = await conn.fetchval(
        "SELECT count(*) FROM companion_connections WHERE id = ANY($1::uuid[])", ids
    )
    if known != len(ids):
        raise ApiError("companion_connection_not_found", status_code=404)


@router.get("")
async def list_rules(conn: ConnDep, _user: CompanionsRead) -> dict[str, Any]:
    return await _payload(conn)


@router.put("")
async def save_rule(body: RuleBody, conn: ConnDep, user: CompanionsWrite) -> dict[str, Any]:
    """Crée ou remplace la règle de tout le monde, ou celle d'un rôle."""
    wanted = _input(body)
    await _check_targets(conn, wanted)
    before = await db_rule_by_role(conn, wanted.role_id)
    action = CREATED if before is None else UPDATED
    try:
        async with audited(conn, user, action, AUDIT_TYPE) as entry:
            rule_id = await db_save_rule(conn, wanted)
            saved = await db_get_rule(conn, rule_id)
            assert saved is not None
            entry.target(rule_id, saved.role_label or EVERYONE_LABEL)
            entry.detail = _summary(saved)
            # Rien de changé : pas de ligne (« une entrée d'audit par changement de règle »).
            entry.skip = before is not None and _summary(before) == entry.detail
    except asyncpg.ForeignKeyViolationError:
        # Rôle ou connexion supprimés entre la vérification et l'écriture.
        raise ApiError("companion_connection_not_found", status_code=404) from None
    log.info(
        "companion_choice_rule_saved",
        rule_id=str(rule_id),
        target=saved.scope,
        connections=len(saved.connections),
        copilot=saved.copilot,
        author=user.email,
    )
    return await _payload(conn)


@router.delete("/{rule_id}")
async def delete_rule(rule_id: uuid.UUID, conn: ConnDep, user: CompanionsWrite) -> dict[str, Any]:
    before = await db_get_rule(conn, rule_id)
    if before is None:
        raise ApiError("companion_choice_rule_not_found", status_code=404)
    label = before.role_label or EVERYONE_LABEL
    async with audited(conn, user, DELETED, AUDIT_TYPE, rule_id, label, _summary(before)):
        if not await db_delete_rule(conn, rule_id):
            raise ApiError("companion_choice_rule_not_found", status_code=404)
    log.info("companion_choice_rule_deleted", rule_id=str(rule_id), author=user.email)
    return {"ok": True}
