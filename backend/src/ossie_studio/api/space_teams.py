"""Rattachements équipe → espace avec un profil (droits par espace).

Gérer un rattachement donne des droits : c'est un **droit fort**, réservé à
`profiles:write`, comme associer un profil à une équipe."""

from __future__ import annotations

import uuid

import asyncpg
import structlog
from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from ossie_studio.api.common import ProfilesWrite, SpacesRead
from ossie_studio.audit.service import CREATED, DELETED, UPDATED, AuditEntry, audited
from ossie_studio.credentials.service import ensure_credentials_for_space_team
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError
from ossie_studio.profiles.service import db_get_profile
from ossie_studio.users.grants import resolve_team_profile_refusal

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/api/spaces/{space_id}/teams")

# Rattacher, changer de profil, détacher : une ligne d'audit chacun, dans la transaction
# de l'écriture (ticket ef6c5aa5) — ces gestes donnent ou retirent des droits.
AUDIT_TYPE = "space_team"


class AttachBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    profile_id: uuid.UUID


async def db_list_space_teams(
    conn: asyncpg.Connection, space_id: uuid.UUID
) -> list[dict[str, str]]:
    rows = await conn.fetch(
        # `team_name` est affiché : le libellé de l'équipe (décision de Gael, ticket
        # 9b3c392d), le nom (valeur du claim) quand elle n'en a pas.
        "SELECT t.id AS team_id, COALESCE(NULLIF(t.label, ''), t.name) AS team_name, "
        "p.id AS profile_id, p.name AS profile_name "
        "FROM space_team_profiles stp JOIN teams t ON t.id = stp.team_id "
        "JOIN profiles p ON p.id = stp.profile_id WHERE stp.space_id = $1 "
        "ORDER BY lower(COALESCE(NULLIF(t.label, ''), t.name))",
        space_id,
    )
    return [
        {
            "team_id": str(r["team_id"]),
            "team_name": r["team_name"],
            "profile_id": str(r["profile_id"]),
            "profile_name": r["profile_name"],
        }
        for r in rows
    ]


@router.get("")
async def list_space_teams(conn: ConnDep, _: SpacesRead, space_id: uuid.UUID) -> dict[str, object]:
    return {"teams": await db_list_space_teams(conn, space_id)}


def _audit_target(entry: AuditEntry, space: str, team: str, **detail: object) -> None:
    """Libellé et détail figés : lisibles après la suppression de l'espace ou de l'équipe."""
    entry.object_label = f"{space} · {team}"
    entry.detail = {"space": space, "team": team, **detail}


@router.put("/{team_id}")
async def attach_team(
    conn: ConnDep, user: ProfilesWrite, space_id: uuid.UUID, team_id: uuid.UUID, body: AttachBody
) -> dict[str, object]:
    object_id = f"{space_id}:{team_id}"
    async with audited(conn, user, CREATED, AUDIT_TYPE, object_id) as entry:
        space = await conn.fetchval("SELECT name FROM git_spaces WHERE id = $1", space_id)
        if space is None:
            raise ApiError("space_not_found", status_code=404)
        team = await conn.fetchval(
            "SELECT COALESCE(NULLIF(label, ''), name) FROM teams WHERE id = $1", team_id
        )
        if team is None:
            raise ApiError("team_not_found", status_code=404)
        granted = await db_get_profile(conn, body.profile_id)
        if granted is None:
            raise ApiError("profile_not_found", status_code=404)
        profile = granted.name
        # Décision de Gael du 11/12/2026, ticket 2ea36fe8 : un non-administrateur ne donne,
        # sur cet espace, que des capacités qu'il y a lui-même, et jamais le profil
        # Administrateur. Rien n'est écrit : la ligne d'audit est abandonnée avec l'erreur.
        refusal = await resolve_team_profile_refusal(conn, user, granted, space_id)
        if refusal is not None:
            log.warning(
                "space_team_refused",
                reason=refusal,
                space_id=str(space_id),
                team_id=str(team_id),
                profile=str(body.profile_id),
                author=user.email,
            )
            raise ApiError(refusal, status_code=403)
        # Le rattachement d'avant, verrouillé : « créé » ou « modifié », dit d'après lui.
        previous = await conn.fetchrow(
            "SELECT p.id, p.name FROM space_team_profiles stp "
            "JOIN profiles p ON p.id = stp.profile_id "
            "WHERE stp.space_id = $1 AND stp.team_id = $2 FOR UPDATE OF stp",
            space_id,
            team_id,
        )
        await conn.execute(
            "INSERT INTO space_team_profiles (space_id, team_id, profile_id) VALUES ($1, $2, $3) "
            "ON CONFLICT (space_id, team_id) DO UPDATE SET profile_id = EXCLUDED.profile_id",
            space_id,
            team_id,
            body.profile_id,
        )
        # Profil qui écrit → identifiants personnels « à saisir » pour les membres.
        await ensure_credentials_for_space_team(conn, space_id, team_id)
        _audit_target(entry, space, team, profile=profile)
        if previous is not None:
            entry.action = UPDATED
            entry.detail["previous_profile"] = previous["name"]
            # Même profil : rien n'a changé, pas de ligne.
            entry.skip = previous["id"] == body.profile_id
    log.info("space_team_attached", space_id=str(space_id), team_id=str(team_id))
    return {"teams": await db_list_space_teams(conn, space_id)}


@router.delete("/{team_id}", status_code=204)
async def detach_team(
    conn: ConnDep, user: ProfilesWrite, space_id: uuid.UUID, team_id: uuid.UUID
) -> None:
    async with audited(conn, user, DELETED, AUDIT_TYPE, f"{space_id}:{team_id}") as entry:
        removed = await conn.fetchrow(
            "DELETE FROM space_team_profiles stp USING git_spaces s, teams t, profiles p "
            "WHERE stp.space_id = $1 AND stp.team_id = $2 "
            "AND s.id = stp.space_id AND t.id = stp.team_id AND p.id = stp.profile_id "
            "RETURNING s.name AS space, COALESCE(NULLIF(t.label, ''), t.name) AS team, "
            "p.name AS profile",
            space_id,
            team_id,
        )
        if removed is None:
            raise ApiError("not_found", status_code=404)
        _audit_target(entry, removed["space"], removed["team"], profile=removed["profile"])
    log.info("space_team_detached", space_id=str(space_id), team_id=str(team_id))
