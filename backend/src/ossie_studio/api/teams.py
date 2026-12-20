from __future__ import annotations

import uuid

import structlog
from fastapi import APIRouter, Response
from pydantic import BaseModel, ConfigDict

from ossie_studio.api.common import ProfilesWrite, UsersRead, UsersWrite
from ossie_studio.audit.service import CREATED, DELETED, UPDATED, audited
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError
from ossie_studio.profiles.service import db_get_profile
from ossie_studio.signup.configs import db_count_configs_for_team
from ossie_studio.slugs import is_valid_slug
from ossie_studio.teams.service import (
    TeamNameTakenError,
    TeamNotFoundError,
    db_delete_team,
    db_insert_team_manual,
    db_list_teams_detail,
    db_rename_team,
    db_set_team_profile,
    db_team_bound_to_claim,
)
from ossie_studio.users.grants import (
    resolve_team_admin_removal_refusal,
    resolve_team_profile_refusal,
)

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/api/teams")


class TeamCreateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = ""
    # Optionnel : déduit du nom par l'écran (règle libellé → slug), modifiable.
    slug: str = ""
    # Décision de Gael (ticket acf2b3cc) : la page Utilisateurs (« + Créer une équipe… »
    # dans les équipes d'une personne) rattache en silence à l'équipe du même nom ; la page
    # Équipes, par défaut, se voit refuser un nom déjà pris.
    reuse_existing: bool = False


class TeamRenameBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Le nom affiché voulu : devient le libellé, et aussi le nom d'une équipe que rien ne
    # lie au claim (ticket 9b3c392d). Clé gardée telle quelle pour l'écran et les scripts.
    name: str = ""


class TeamProfileBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    profile_id: str | None = None  # None = retirer le profil de l'équipe


@router.get("")
async def list_teams(conn: ConnDep, _: UsersRead) -> dict[str, object]:
    return {"teams": await db_list_teams_detail(conn)}


@router.post("", status_code=201)
async def create_team(
    conn: ConnDep, user: UsersWrite, body: TeamCreateBody, response: Response
) -> dict[str, object]:
    name = body.name.strip()
    if not name:
        raise ApiError("invalid_request", status_code=400, fields=["team_name_required"])
    slug = body.slug.strip()
    if slug and not is_valid_slug(slug):
        raise ApiError("invalid_request", status_code=400, fields=["team_slug_invalid"])
    if slug and await conn.fetchval(
        "SELECT 1 FROM teams WHERE slug = $1 AND name <> $2", slug, name
    ):
        raise ApiError("team_slug_taken", status_code=409, slug=slug)
    # Comme au renommage (décision de Gael, ticket 9b3c392d) : une autre équipe affichée
    # sous ce libellé, et ce serait deux « Data » à l'écran. Le même nom exact reste
    # idempotent (l'équipe existante est rendue). Un claim qui arrive avec cette valeur,
    # lui, crée son équipe : on ne peut pas refuser une connexion pour un libellé.
    if await conn.fetchval(
        "SELECT 1 FROM teams WHERE name <> $1 AND COALESCE(NULLIF(label, ''), name) = $1", name
    ):
        raise ApiError("team_name_taken", status_code=409)
    async with audited(conn, user, CREATED, "team") as entry:
        team, created = await db_insert_team_manual(conn, name, slug or None)
        entry.target(team.id, team.name)
        # Ticket acf2b3cc : jamais de ligne « créée » pour une équipe qui existait déjà
        # (même venue de l'annuaire) — l'Historique attribuerait un acte qui n'a pas eu lieu.
        entry.skip = not created
    if not created and not body.reuse_existing:
        # Décision de Gael : la page Équipes reçoit un refus nommé ; l'équipe existante n'a
        # pas bougé (ON CONFLICT ne touche ni son slug ni son origine).
        raise ApiError("team_name_taken", status_code=409)
    payload: dict[str, object] = {
        "id": str(team.id),
        "name": team.name,
        "label": team.shown,
        "slug": team.slug,
        "origin": team.origin,
        "created": created,
    }
    if not created:
        # Page Utilisateurs : l'équipe existante, rendue telle quelle (200, rien de créé).
        response.status_code = 200
        return payload
    log.info("team_created_manually", team_id=str(team.id), name=team.name)
    return payload


@router.put("/{team_id}")
async def rename_team(
    conn: ConnDep, user: UsersWrite, team_id: uuid.UUID, body: TeamRenameBody
) -> dict[str, bool]:
    name = body.name.strip()
    if not name:
        raise ApiError("invalid_request", status_code=400, fields=["team_name_required"])
    # Décision de Gael (ticket 9b3c392d) : « On ne renomme pas un slug juste le label ».
    # Le nom d'une équipe liée au claim (venue de l'OIDC, ou dont des membres y entrent
    # par le claim) est ce qui la retrouve à chaque connexion : changé, la connexion
    # suivante recréerait l'équipe sans profil ni espace. Seul son libellé change ; une
    # équipe à la main sans membre OIDC change de nom comme avant.
    bound = await db_team_bound_to_claim(conn, team_id)
    change = {"change": "relabelled" if bound else "renamed"}
    try:
        async with audited(conn, user, UPDATED, "team", team_id, name, change):
            await db_rename_team(conn, team_id, name, keep_name=bound)
    except TeamNotFoundError:
        raise ApiError("team_not_found", status_code=404) from None
    except TeamNameTakenError:
        raise ApiError("team_name_taken", status_code=409) from None
    return {"ok": True}


@router.delete("/{team_id}")
async def delete_team(conn: ConnDep, user: UsersWrite, team_id: uuid.UUID) -> dict[str, bool]:
    configs = await db_count_configs_for_team(conn, team_id)
    if configs > 0:
        # Ticket dc11f53b : la cascade en base emporterait la configuration, et sans
        # configuration l'inscription est ouverte à tous ; on refuse, comme pour un profil
        # (`profile_in_signup_config`). La cascade reste comme filet pour le SQL direct.
        raise ApiError("team_in_signup_config", status_code=409, count=configs)
    # Ticket B6 : supprimer une équipe au profil Administrateur le retire à ses membres.
    refusal = await resolve_team_admin_removal_refusal(conn, user, team_id)
    if refusal is not None:
        log.warning("team_delete_refused", reason=refusal, team_id=str(team_id), author=user.email)
        raise ApiError(refusal, status_code=403)
    name = await conn.fetchval("SELECT name FROM teams WHERE id = $1", team_id)
    async with audited(conn, user, DELETED, "team", team_id, name or "") as entry:
        deleted = await db_delete_team(conn, team_id)
        entry.skip = not deleted
    if not deleted:
        raise ApiError("team_not_found", status_code=404)
    log.info("team_deleted", team_id=str(team_id))
    return {"ok": True}


@router.put("/{team_id}/profile")
async def set_team_profile(
    conn: ConnDep, user: ProfilesWrite, team_id: uuid.UUID, body: TeamProfileBody
) -> dict[str, bool]:
    # DROIT FORT (profiles:write) : associer un profil à une équipe donne ses
    # capacités à tous les membres — une équipe « Administrateur » les rendrait
    # admins. Volontairement distinct de la gestion des utilisateurs.
    profile_id: uuid.UUID | None = None
    # Ticket B6 : ôter le profil Administrateur à une équipe le retire à ses membres ; un
    # non-administrateur ne le fait pas (il ne peut pas non plus le donner, plus bas).
    refusal = await resolve_team_admin_removal_refusal(conn, user, team_id)
    if refusal is not None:
        log.warning("team_profile_refused", reason=refusal, team_id=str(team_id), author=user.email)
        raise ApiError(refusal, status_code=403)
    if body.profile_id is not None:
        try:
            profile_id = uuid.UUID(body.profile_id)
        except ValueError:
            raise ApiError("profile_not_found", status_code=404) from None
        profile = await db_get_profile(conn, profile_id)
        if profile is None:
            raise ApiError("profile_not_found", status_code=404)
        # Décision de Gael du 11/12/2026, ticket 2ea36fe8 : « il ne distribue jamais plus que
        # ce qu'il a ». Retirer le profil d'une équipe ne donne rien : pas de garde.
        refusal = await resolve_team_profile_refusal(conn, user, profile)
        if refusal is not None:
            log.warning(
                "team_profile_refused",
                reason=refusal,
                team_id=str(team_id),
                profile=str(profile_id),
                author=user.email,
            )
            raise ApiError(refusal, status_code=403)
        # Décision de Gael, ticket ffdb14e7 : une inscription ne fait jamais un
        # administrateur. Une équipe d'arrivée qui recevrait ce profil le donnerait à chaque
        # compte créé par sa configuration ; le refus est ici, au moment où l'équipe le
        # reçoit, plutôt qu'à l'arrivée (option que Gael n'a pas retenue).
        configs = await db_count_configs_for_team(conn, team_id) if profile.is_admin else 0
        if configs > 0:
            raise ApiError("team_profile_admin_in_signup_config", status_code=409, count=configs)
    try:
        async with audited(
            conn, user, UPDATED, "team", team_id, detail={"profile": str(profile_id or "")}
        ):
            await db_set_team_profile(conn, team_id, profile_id)
    except TeamNotFoundError:
        raise ApiError("team_not_found", status_code=404) from None
    log.info(
        "team_profile_set",
        team_id=str(team_id),
        profile=str(profile_id) if profile_id else None,
        author=user.email,
    )
    return {"ok": True}
