"""Configurations d'inscription, section de la page Inscriptions (epic 0b93ce3a, ticket
572f1c2e ; remplace `/api/signup/domain-rules` du ticket 462a6bf1). Lecture :
`settings:read` ; modification : `settings:write`, journalisée comme le reste des
Inscriptions, sans faire naître de comptes plus puissants que soi : la règle est dans le
service (`signup.configs.db_replace_configs`). La page enregistre la liste entière."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from ossie_studio.api.common import SettingsRead, SettingsWrite
from ossie_studio.audit.service import UPDATED, audited
from ossie_studio.authz.catalog import space_write_capabilities
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError
from ossie_studio.signup import configs
from ossie_studio.signup.configs import ConfigError, ConfigInput
from ossie_studio.signup.own_rights import OwnRightsError

router = APIRouter(prefix="/api")

# Plafonds : la page montre une configuration par carte, ses domaines dans un champ.
MAX_CONFIGS = 100
MAX_DOMAINS = 200


class ConfigBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    domains: list[str] = Field(default_factory=list, max_length=MAX_DOMAINS)
    team_id: uuid.UUID | None = None
    profile_id: uuid.UUID | None = None


class ConfigsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    configs: list[ConfigBody] = Field(default_factory=list, max_length=MAX_CONFIGS)


async def _payload(conn: Any) -> dict[str, Any]:
    teams = await conn.fetch(
        "SELECT id, name, COALESCE(NULLIF(label, ''), name) AS label FROM teams "
        "ORDER BY lower(COALESCE(NULLIF(label, ''), name))"
    )
    access = await configs.db_team_access(conn, [t["id"] for t in teams])
    profiles = await conn.fetch("SELECT id, name, is_admin, capabilities FROM profiles ORDER BY lower(name)")
    return {
        "configs": await configs.db_list_configs(conn),
        # Les équipes à proposer, avec ce qu'elles donnent : la page montre l'effet d'une
        # configuration dès qu'on choisit l'équipe, avant d'enregistrer.
        "teams": [
            # `label` : ce que la page affiche (ticket 9b3c392d).
            {
                "id": str(t["id"]),
                "name": t["name"],
                "label": t["label"],
                "spaces": access.get(t["id"], []),
            }
            for t in teams
        ],
        # Les profils à appliquer : l'administrateur n'en fait pas partie.
        "profiles": [
            {
                "id": str(p["id"]),
                "name": p["name"],
                # Pour l'avertissement de l'écran : ce profil vaut sur tous les espaces.
                "space_writes": space_write_capabilities(p["capabilities"] or []),
            }
            for p in profiles
            if not p["is_admin"]
        ],
    }


@router.get("/signup/configs")
async def get_configs(conn: ConnDep, _user: SettingsRead) -> dict[str, Any]:
    return await _payload(conn)


@router.put("/signup/configs")
async def save_configs(conn: ConnDep, user: SettingsWrite, body: ConfigsBody) -> dict[str, Any]:
    wanted = [ConfigInput(tuple(c.domains), c.team_id, c.profile_id) for c in body.configs]
    try:
        kept = await configs.resolve_configs(conn, wanted)
    except ConfigError as refused:
        raise ApiError(refused.code, status_code=400, **refused.params) from refused
    # Le refus « plus que ses propres droits » vient du service, qui n'écrit alors rien :
    # la transaction de l'audit est annulée avec lui, sans ligne dans l'historique.
    try:
        async with audited(
            conn,
            user,
            UPDATED,
            "signup_settings",
            "configurations-inscription",
            "Configurations d'inscription",
            {"configs": await _journal_lines(conn, kept)},
        ):
            await configs.db_replace_configs(conn, kept, user)
    except OwnRightsError as refused:
        raise ApiError(refused.code, status_code=403) from refused
    return await _payload(conn)


async def _journal_lines(conn: Any, kept: list[ConfigInput]) -> list[str]:
    """Le journal ne garde que des textes, lisibles dans l'Historique :
    « exemple.fr, filiale.fr → équipe Lecteurs », « (tous) → profil Invité »,
    « exemple.fr → sans équipe »."""
    teams = {
        r["id"]: r["label"]
        for r in await conn.fetch(
            "SELECT id, COALESCE(NULLIF(label, ''), name) AS label FROM teams"
        )
    }
    profiles = {r["id"]: r["name"] for r in await conn.fetch("SELECT id, name FROM profiles")}
    lines = []
    for c in kept:
        who = ", ".join(c.domains) or "(tous)"
        if c.team_id:
            target = f"équipe {teams[c.team_id]}"
        elif c.profile_id:
            target = f"profil {profiles[c.profile_id]}"
        else:
            target = "sans équipe"
        lines.append(f"{who} → {target}")
    return lines
