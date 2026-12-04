"""Règles d'arrivée par domaine, section de la page Inscriptions (epic 0b93ce3a, ticket
462a6bf1). Lecture : `settings:read` ; modification : `settings:write`, journalisée comme
le reste des Inscriptions. La page enregistre la liste entière."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from ossie_studio.api.common import SettingsRead, SettingsWrite
from ossie_studio.audit.service import UPDATED, audited
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError
from ossie_studio.signup import domain_rules
from ossie_studio.signup.domain_rules import RuleError, RuleInput

router = APIRouter(prefix="/api")

# Plafond de règles par enregistrement : la page en montre une par ligne.
MAX_RULES = 200


class RuleBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    domain: str = Field(max_length=300)
    team_id: uuid.UUID


class RulesBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rules: list[RuleBody] = Field(default_factory=list, max_length=MAX_RULES)


async def _payload(conn: Any) -> dict[str, Any]:
    teams = await conn.fetch("SELECT id, name FROM teams ORDER BY lower(name)")
    access = await domain_rules.db_team_access(conn, [t["id"] for t in teams])
    return {
        "rules": await domain_rules.db_list_rules(conn),
        # Les équipes à proposer, avec ce qu'elles donnent : la page montre l'effet
        # d'une règle dès qu'on choisit l'équipe, avant d'enregistrer.
        "teams": [
            {"id": str(t["id"]), "name": t["name"], "spaces": access.get(t["id"], [])}
            for t in teams
        ],
    }


@router.get("/signup/domain-rules")
async def get_rules(conn: ConnDep, _user: SettingsRead) -> dict[str, Any]:
    return await _payload(conn)


@router.put("/signup/domain-rules")
async def save_rules(conn: ConnDep, user: SettingsWrite, body: RulesBody) -> dict[str, Any]:
    wanted = [RuleInput(r.domain, r.team_id) for r in body.rules]
    try:
        rules = await domain_rules.resolve_rules(conn, wanted)
    except RuleError as refused:
        # Le message du code « domaine refusé » est déjà traduit avec `domain`.
        args = {refused.param: refused.value}
        raise ApiError(refused.code, status_code=400, **args) from refused
    # Le journal ne garde que des textes : « domaine → équipe », lisible dans l'Historique.
    names = {
        t["id"]: t["name"]
        for t in await conn.fetch(
            "SELECT id, name FROM teams WHERE id = ANY($1)", [r.team_id for r in rules]
        )
    }
    detail = {"rules": [f"{r.domain} → {names[r.team_id]}" for r in rules]}
    async with audited(
        conn, user, UPDATED, "signup_settings", "regles-domaine", "Arrivée par domaine", detail
    ):
        await domain_rules.db_replace_rules(conn, rules, user.id)
    return await _payload(conn)
