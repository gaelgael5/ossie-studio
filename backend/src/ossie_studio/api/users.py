from __future__ import annotations

import uuid
from typing import Literal

import asyncpg
import structlog
from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field

from ossie_studio.api.common import AdminUser, UsersRead, UsersWrite
from ossie_studio.api_keys.service import db_revoke_keys_issued_by
from ossie_studio.audit.service import DELETED, UPDATED, audited
from ossie_studio.auth.service import db_get_user_by_id
from ossie_studio.auth.sessions import db_revoke_user_access
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError
from ossie_studio.models import User
from ossie_studio.profiles.service import db_get_profile
from ossie_studio.spaces.user_rights import LastSpaceAdminError
from ossie_studio.teams.service import (
    TeamNotFoundError,
    db_add_user_team,
    db_remove_user_team,
    db_teams_for_users,
)
from ossie_studio.users.departure import (
    DRAFT,
    PUBLICATION,
    SHELF,
    Departure,
    Outcome,
    SecretInUseError,
    SuccessorConflictError,
    SuccessorRequiredError,
    WorkItem,
    db_delete_account,
    db_departure,
)
from ossie_studio.users.grants import (
    resolve_personal_admin_removal_refusal,
    resolve_profile_grant_refusal,
    resolve_team_admin_removal_refusal,
    resolve_team_join_refusal,
)
from ossie_studio.users.service import (
    AdminLockoutError,
    PinRemovalRefusedError,
    UserNotFoundError,
    db_assign_profile,
    db_remove_pin,
    db_search_users,
)

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/api/users")


class AssignBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    profile_id: str = ""


class TeamAddBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    team_id: str = ""


def _parse_uuid(value: str) -> uuid.UUID | None:
    if not value.strip():
        return None
    try:
        return uuid.UUID(value)
    except ValueError:
        return None


async def db_space_rights_for_users(
    conn: asyncpg.Connection, user_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[dict[str, str]]]:
    """Droits par espace de chaque personne : espace, profil et équipe qui le donne."""
    rows = await conn.fetch(
        # `team_name` est affiché : libellé de l'équipe (ticket 9b3c392d).
        "SELECT ut.user_id, s.id AS space_id, s.name AS space_name, p.name AS profile_name, "
        "COALESCE(NULLIF(t.label, ''), t.name) AS team_name FROM user_teams ut "
        "JOIN space_team_profiles stp ON stp.team_id = ut.team_id "
        "JOIN git_spaces s ON s.id = stp.space_id JOIN teams t ON t.id = ut.team_id "
        "JOIN profiles p ON p.id = stp.profile_id "
        "WHERE ut.user_id = ANY($1::uuid[]) ORDER BY s.name, t.name",
        user_ids,
    )
    out: dict[uuid.UUID, list[dict[str, str]]] = {}
    for r in rows:
        out.setdefault(r["user_id"], []).append(
            {
                "space_id": str(r["space_id"]),
                "space_name": r["space_name"],
                "profile_name": r["profile_name"],
                "team_name": r["team_name"],
            }
        )
    return out


async def db_personal_space_rights_for_users(
    conn: asyncpg.Connection, user_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[dict[str, str]]]:
    """Droits tenus par la personne elle-même sur un espace, hors équipe (ticket b698df8e) :
    l'administrer (`spaces:admin`) et le supprimer (`spaces:delete`), table
    `space_user_rights` (ticket 19a24032)."""
    rows = await conn.fetch(
        "SELECT r.user_id, s.id AS space_id, s.name AS space_name, r.right_key "
        "FROM space_user_rights r JOIN git_spaces s ON s.id = r.space_id "
        "WHERE r.user_id = ANY($1::uuid[]) ORDER BY s.name, r.right_key",
        user_ids,
    )
    out: dict[uuid.UUID, list[dict[str, str]]] = {}
    for r in rows:
        out.setdefault(r["user_id"], []).append(
            {"space_id": str(r["space_id"]), "space_name": r["space_name"], "right": r["right_key"]}
        )
    return out


def _user_payload(
    row: asyncpg.Record,
    teams: list[dict[str, str]],
    space_rights: list[dict[str, str]] | None = None,
    personal_rights: list[dict[str, str]] | None = None,
) -> dict[str, object]:
    return {
        "id": str(row["id"]),
        "email": row["email"],
        "display_name": row["display_name"],
        "is_oidc": row["is_oidc"],
        "last_login_at": row["last_login_at"].isoformat() if row["last_login_at"] else None,
        "profile_id": str(row["profile_id"]) if row["profile_id"] else None,
        "profile_name": row["profile_name"],
        "profile_pinned": row["profile_pinned"],
        # Compte désactivé par un administrateur (ticket M2) : l'instant, sinon None.
        "disabled_at": row["disabled_at"].isoformat() if row["disabled_at"] else None,
        # Appartenance multiple : liste d'équipes, chacune avec l'origine de son
        # rattachement (oidc | manual).
        "teams": teams,
        # Droits par espace gagnés par ses équipes (espace, profil, équipe).
        "space_rights": space_rights or [],
        # Droits tenus en personne sur un espace (administrer, supprimer), à part des
        # droits venus d'une équipe (ticket b698df8e).
        "space_personal_rights": personal_rights or [],
    }


@router.get("")
async def list_users(
    conn: ConnDep,
    _: UsersRead,
    q: str = "",
    profile_id: str = "",
    team_id: str = "",
    limit: int = 50,
    offset: int = 0,
) -> dict[str, object]:
    rows, total = await db_search_users(
        conn,
        q,
        _parse_uuid(profile_id),
        max(1, min(limit, 200)),
        max(0, offset),
        _parse_uuid(team_id),
    )
    ids = [r["id"] for r in rows]
    teams_by_user = await db_teams_for_users(conn, ids)
    rights_by_user = await db_space_rights_for_users(conn, ids)
    personal_by_user = await db_personal_space_rights_for_users(conn, ids)
    return {
        "users": [
            _user_payload(
                r,
                teams_by_user.get(r["id"], []),
                rights_by_user.get(r["id"]),
                personal_by_user.get(r["id"]),
            )
            for r in rows
        ],
        "total": total,
    }


def _refuse_grant(code: str, author: User, user_id: uuid.UUID, **target: str) -> ApiError:
    """Refus de donner des droits (ticket a3d3957d) : 403 nommé, et la tentative est
    journalisée — c'est une tentative d'élévation, la seule trace qu'il en reste (aucune
    ligne d'audit : rien n'a été écrit)."""
    log.warning(
        "user_grant_refused", reason=code, user_id=str(user_id), author=author.email, **target
    )
    return ApiError(code, status_code=403)


async def _email(conn: ConnDep, user_id: uuid.UUID) -> str:
    """Empreinte lisible du compte visé, figée dans la ligne d'audit."""
    return str(await conn.fetchval("SELECT email FROM users WHERE id = $1", user_id) or "")


@router.put("/{user_id}/profile")
async def assign_profile(
    conn: ConnDep, user: UsersWrite, user_id: uuid.UUID, body: AssignBody
) -> dict[str, bool]:
    try:
        profile_id = uuid.UUID(body.profile_id)
    except ValueError:
        raise ApiError("profile_not_found", status_code=404) from None
    profile = await db_get_profile(conn, profile_id)
    if profile is None:
        raise ApiError("profile_not_found", status_code=404)
    # Décision de Gael, ticket a3d3957d : `users:write` ne suffit plus pour donner des
    # droits. Contrôlé ici, côté serveur, avant toute écriture : masquer le choix à l'écran
    # ne protégerait rien (interdit par le ticket).
    refusal = await resolve_profile_grant_refusal(
        conn, user, profile
    ) or await resolve_personal_admin_removal_refusal(conn, user, user_id, profile)
    if refusal is not None:
        raise _refuse_grant(refusal, user, user_id, profile=str(profile_id))
    try:
        async with audited(
            conn,
            user,
            UPDATED,
            "user",
            user_id,
            await _email(conn, user_id),
            {"change": "profile", "profile": str(profile_id)},
        ):
            old_profile_id, _was_admin = await db_assign_profile(conn, user_id, profile_id)
    except UserNotFoundError:
        raise ApiError("user_not_found", status_code=404) from None
    except AdminLockoutError:
        raise ApiError("admin_lockout", status_code=409) from None
    log.info(
        "profile_assigned",
        user_id=str(user_id),
        old_profile=str(old_profile_id) if old_profile_id else None,
        new_profile=str(profile_id),
        author=user.email,
    )
    return {"ok": True}


@router.delete("/{user_id}/pin")
async def remove_pin(conn: ConnDep, user: UsersWrite, user_id: uuid.UUID) -> dict[str, bool]:
    # Retire la marque « fixé à la main » : les correspondances OIDC pourront de
    # nouveau choisir le profil à la connexion suivante. Le service refuse ce que l'auteur ne
    # pourrait pas faire en changeant le profil lui-même (ticket 6ee24588).
    try:
        async with audited(
            conn,
            user,
            UPDATED,
            "user",
            user_id,
            await _email(conn, user_id),
            {"change": "unpinned"},
        ) as entry:
            done = await db_remove_pin(conn, user, user_id)
            entry.skip = not done
    except PinRemovalRefusedError as refused:
        raise _refuse_grant(refused.code, user, user_id) from None
    if not done:
        raise ApiError("user_not_found", status_code=404)
    log.info("profile_pin_removed", user_id=str(user_id), author=user.email)
    return {"ok": True}


@router.post("/{user_id}/teams")
async def add_team(
    conn: ConnDep, user: UsersWrite, user_id: uuid.UUID, body: TeamAddBody
) -> dict[str, bool]:
    # Rattachement à la main (origine manuelle) : s'ajoute aux équipes existantes
    # et n'est jamais retiré par la synchro OIDC. Il DONNE les droits de l'équipe (son
    # profil, ses rattachements d'espace) : décision de Gael, ticket a3d3957d, le droit
    # fort `profiles:write` est alors exigé, comme pour associer un profil à une équipe.
    try:
        team_id = uuid.UUID(body.team_id)
    except ValueError:
        raise ApiError("team_not_found", status_code=404) from None
    refusal = await resolve_team_join_refusal(conn, user, team_id)
    if refusal is not None:
        raise _refuse_grant(refusal, user, user_id, team=str(team_id))
    try:
        async with audited(
            conn,
            user,
            UPDATED,
            "user",
            user_id,
            await _email(conn, user_id),
            {"change": "team_added", "team": str(team_id)},
        ):
            await db_add_user_team(conn, user_id, team_id)
    except UserNotFoundError:
        raise ApiError("user_not_found", status_code=404) from None
    except TeamNotFoundError:
        raise ApiError("team_not_found", status_code=404) from None
    log.info("team_added", user_id=str(user_id), team=str(team_id), author=user.email)
    return {"ok": True}


@router.delete("/{user_id}/teams/{team_id}")
async def remove_team(
    conn: ConnDep, user: UsersWrite, user_id: uuid.UUID, team_id: uuid.UUID
) -> dict[str, bool]:
    # Retire un rattachement (décision humaine). Idempotent : retirer un
    # rattachement absent n'est pas une erreur. Reste ouvert à `users:write` (ticket
    # a3d3957d, critère 5) : retirer des droits n'élève personne. Sauf le profil
    # Administrateur, qu'un non-administrateur ne retire pas (ticket B6).
    refusal = await resolve_team_admin_removal_refusal(conn, user, team_id, user_id)
    if refusal is not None:
        raise _refuse_grant(refusal, user, user_id, team=str(team_id))
    async with audited(
        conn,
        user,
        UPDATED,
        "user",
        user_id,
        await _email(conn, user_id),
        {"change": "team_removed", "team": str(team_id)},
    ) as entry:
        removed = await db_remove_user_team(conn, user_id, team_id)
        entry.skip = not removed
    log.info(
        "team_removed",
        user_id=str(user_id),
        team=str(team_id),
        removed=removed,
        author=user.email,
    )
    return {"ok": True, "removed": removed}


# --- Supprimer un compte (ticket 5f912462) ------------------------------------------------
# Décision de Gael, 19/12/2026 : réservé à l'administrateur de l'instance (`AdminUser`), pas
# à `users:write`. Un successeur reprend le travail non publié ; les connexions et secrets
# personnels partent avec la personne (`users/departure.py`).


class AbandonItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["draft", "shelf", "publication"]
    branch_id: uuid.UUID


class DeletionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    successor_id: str = ""
    # Les travaux de la personne que l'administrateur abandonne, un par conflit avec le
    # successeur : rien n'est perdu sans ce choix explicite.
    abandon: list[AbandonItem] = Field(default_factory=list, max_length=500)


def _person(user: User) -> dict[str, str]:
    return {"id": str(user.id), "email": user.email, "display_name": user.display_name}


async def _departing(conn: ConnDep, actor: User, user_id: uuid.UUID) -> User:
    if user_id == actor.id:
        # La personne qui supprime reste : l'instance garde toujours un administrateur.
        raise ApiError("account_delete_self", status_code=409)
    target = await db_get_user_by_id(conn, user_id)
    if target is None:
        raise ApiError("user_not_found", status_code=404)
    return target


async def _successor(conn: ConnDep, user_id: uuid.UUID, raw: str) -> User | None:
    if not raw.strip():
        return None
    successor_id = _parse_uuid(raw)
    successor = None if successor_id is None else await db_get_user_by_id(conn, successor_id)
    if successor is None or successor.id == user_id:
        raise ApiError("account_successor_invalid", status_code=400)
    return successor


def _place(item: WorkItem) -> dict[str, str]:
    return {
        "kind": item.kind,
        "space_id": str(item.space_id),
        "space_name": item.space_name,
        "branch_id": str(item.branch_id),
        "branch_label": item.branch_label,
    }


def _departure_payload(
    target: User, successor: User | None, report: Departure
) -> dict[str, object]:
    conflicts = {item.key for item in report.conflicts}
    return {
        "user": _person(target),
        "successor": _person(successor) if successor is not None else None,
        "successor_required": report.successor_required,
        "work": [_place(item) | {"conflict": item.key in conflicts} for item in report.work],
        "reviews": [_place(item) for item in report.reviews],
        "last_admin_spaces": [
            {"id": str(space_id), "name": name} for space_id, name in report.last_admin_spaces
        ],
        "connections": [{"kind": kind, "label": label} for kind, label in report.connections],
        "secrets": [{"slug": slug, "label": label} for slug, label in report.secrets],
        "successor_hidden_spaces": [
            {"id": str(space_id), "name": name} for space_id, name in report.successor_hidden_spaces
        ],
    }


@router.get("/{user_id}/departure")
async def departure_report(
    conn: ConnDep, user: AdminUser, user_id: uuid.UUID, successor_id: str = ""
) -> dict[str, object]:
    """Ce que la personne laisse, montré avant de confirmer la suppression : son travail
    non publié et les conflits avec le successeur choisi, ses relectures en cours, les
    espaces dont elle est la dernière administratrice, ses connexions et secrets."""
    target = await _departing(conn, user, user_id)
    successor = await _successor(conn, user_id, successor_id)
    return _departure_payload(target, successor, await db_departure(conn, user_id, successor))


_KIND_LABELS = {DRAFT: "brouillon", SHELF: "mise de côté", PUBLICATION: "publication en attente"}


def _audit_line(item: WorkItem) -> str:
    return f"{_KIND_LABELS.get(item.kind, item.kind)} · {item.space_name} / {item.branch_label}"


def _outcome_detail(outcome: Outcome) -> dict[str, object]:
    """Le détail de la ligne d'audit : ce qui a été repris, abandonné ou arrêté. Les
    publications retirées gardent leur branche personnelle et leur PR, restées sur la
    forge."""
    return {
        "transferred": [_audit_line(item) for item in outcome.transferred],
        "abandoned": [_audit_line(item) for item in outcome.abandoned],
        "withdrawn_publications": [
            f"{w.item.space_name} / {w.item.branch_label} : {w.personal_branch}"
            + (f" ({w.pr_url})" if w.pr_url else "")
            for w in outcome.withdrawn
        ],
        "reviews_stopped": [f"{item.space_name} / {item.branch_label}" for item in outcome.reviews],
        "connections_removed": outcome.connections,
        "personal_vault_entries_removed": outcome.secrets,
    }


async def _space_names(conn: ConnDep, space_ids: list[uuid.UUID]) -> str:
    names = await conn.fetchval(
        "SELECT coalesce(string_agg(name, ', ' ORDER BY name), '') FROM git_spaces "
        "WHERE id = ANY($1::uuid[])",
        space_ids,
    )
    return str(names)


@router.post("/{user_id}/deletion")
async def delete_account(
    conn: ConnDep, request: Request, user: AdminUser, user_id: uuid.UUID, body: DeletionBody
) -> dict[str, bool]:
    target = await _departing(conn, user, user_id)
    successor = await _successor(conn, user_id, body.successor_id)
    abandon: set[tuple[str, uuid.UUID]] = {(item.kind, item.branch_id) for item in body.abandon}
    detail: dict[str, object] = {"successor": successor.email if successor else None}
    try:
        async with audited(conn, user, DELETED, "user", user_id, target.email, detail) as entry:
            # Décision de Gael (ticket M1) : les clés d'API émises par la personne sont
            # révoquées avec son compte (révoquées par l'administrateur qui le supprime).
            await db_revoke_keys_issued_by(conn, user_id, user.id)
            outcome = await db_delete_account(conn, user_id, successor, abandon)
            entry.detail.update(_outcome_detail(outcome))
    except LastSpaceAdminError as exc:
        raise ApiError(
            "account_last_space_admin",
            status_code=409,
            spaces=await _space_names(conn, exc.space_ids),
        ) from None
    except SuccessorRequiredError:
        raise ApiError("account_successor_required", status_code=409) from None
    except SuccessorConflictError as exc:
        raise ApiError(
            "account_successor_conflict", status_code=409, count=len(exc.conflicts)
        ) from None
    except SecretInUseError:
        raise ApiError("account_secret_in_use", status_code=409) from None
    except asyncpg.UniqueViolationError:
        # Le successeur a écrit sur une branche reprise entre le bilan et la reprise : le
        # bilan est à refaire.
        raise ApiError("account_successor_conflict", status_code=409, count=1) from None
    # Après la validation : plus rien ne doit agir au nom de la personne. Sa session web et
    # ses jetons tombent avec le compte (relus à chaque requête) ; ses conversations avec un
    # compagnon, tenues en mémoire, sont fermées ici, et ses vues sur disque effacées.
    await request.app.state.companion_sessions.close_user(user_id)
    await request.app.state.draft_views.discard_user(user_id)
    log.info(
        "account_deletion",
        user_id=str(user_id),
        successor=str(successor.id) if successor else None,
        transferred=len(outcome.transferred),
        abandoned=len(outcome.abandoned),
        author=user.email,
    )
    return {"ok": True}


# --- Désactivation d'un compte (ticket M2) ----------------------------------------------------


class DisabledBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    disabled: bool


@router.put("/{user_id}/disabled")
async def set_disabled(
    conn: ConnDep, request: Request, user: AdminUser, user_id: uuid.UUID, body: DisabledBody
) -> dict[str, bool]:
    """Désactive ou réactive un compte. Désactivé, il ne se connecte plus (mot de passe,
    OIDC), et tout ce qui agit en son nom est coupé tout de suite : sessions web,
    connexions OAuth et leurs jetons, jetons et conversations des compagnons. Réactivé, il
    se connecte de nouveau ; rien de ce qui a été coupé ne revient (l'agent est à
    reconnecter). Le compte, ses données et ses droits restent : c'est la suppression qui
    les reprend."""
    if user_id == user.id:
        # L'administrateur qui agit reste : l'instance garde toujours un administrateur.
        raise ApiError("account_disable_self", status_code=409)
    target = await db_get_user_by_id(conn, user_id)
    if target is None:
        raise ApiError("user_not_found", status_code=404)
    detail = {"change": "disabled" if body.disabled else "enabled"}
    async with audited(conn, user, UPDATED, "user", user_id, target.email, detail):
        async with conn.transaction():
            if body.disabled:
                await conn.execute(
                    "UPDATE users SET disabled_at = coalesce(disabled_at, now()), "
                    "disabled_by = coalesce(disabled_by, $2) WHERE id = $1",
                    user_id,
                    user.id,
                )
                await db_revoke_user_access(conn, user_id)
                # Décision de Gael (tickets M1, M2) : les clés d'API qu'il a émises ne
                # marchent plus, et ne reviennent pas à la réactivation.
                await db_revoke_keys_issued_by(conn, user_id, user.id)
            else:
                await conn.execute(
                    "UPDATE users SET disabled_at = NULL, disabled_by = NULL WHERE id = $1",
                    user_id,
                )
    if body.disabled:
        await request.app.state.companion_sessions.close_user(user_id, reason="account_disabled")
    log.info(
        "account_disabled" if body.disabled else "account_enabled",
        user_id=str(user_id),
        author=user.email,
    )
    return {"disabled": body.disabled}
