"""Skills des compagnons (epic « Compagnons — lot 2 », ticket e79a0079 ; Gael : « Il
choisit parmi les publiques (il les coche), et peut faire des propositions à l'admin qui
les valide. »). Deux jeux de routes :

- `/api/admin/companion-skills` — le catalogue des skills publiques, section du
  back-office des compagnons : créer, modifier, retirer une skill ; valider ou refuser
  une proposition. Lecture : `companions:read` ; le reste : `companions:write`, comme le
  reste du back-office des compagnons. Chaque changement est une ligne du journal
  d'audit (sans le texte de la skill).
- `/api/me/companion-skill-proposals` — les propositions de la personne connectée :
  proposer, reprendre, retirer. Aucun paramètre ne désigne un autre compte, et nul ne
  voit ni ne touche les propositions d'un autre.

Cocher une skill publique n'est pas ici : c'est un champ de la page de personnalisation
(`skill_ids`, `api/companions_me.py`).

Une skill ne porte que des instructions : elle n'élargit jamais les droits du compagnon.
Aucune session en cours n'est fermée ni modifiée : les skills se lisent à l'ouverture
d'une session.
"""

from __future__ import annotations

import uuid
from typing import Any

import structlog
from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict

from ossie_studio.api.common import CompanionsRead, CompanionsWrite, CurrentUser
from ossie_studio.audit.service import CREATED, DELETED, UPDATED, audited
from ossie_studio.companions.skills import (
    DESCRIPTION_MAX,
    FIELD_REASON_TOO_LONG,
    INSTRUCTIONS_MAX,
    NAME_MAX,
    PENDING,
    PROPOSALS_MAX,
    PUBLIC,
    REASON_MAX,
    SKILL_NOT_FOUND,
    CompanionSkill,
    SkillError,
    SkillInput,
    clean_skill,
    db_create_public,
    db_decide,
    db_delete_public,
    db_get_skill,
    db_list_pending,
    db_list_proposals,
    db_list_public,
    db_propose,
    db_repropose,
    db_update_public,
    db_withdraw,
    invalid_fields,
    one_line,
)
from ossie_studio.deps import ConnDep
from ossie_studio.errors import ApiError

log = structlog.get_logger(__name__)

router = APIRouter(tags=["companions"])

ADMIN = "/api/admin/companion-skills"
MINE = "/api/me/companion-skill-proposals"

AUDIT_TYPE = "companion_skill"


class SkillBody(BaseModel):
    """Le contenu d'un `SKILL.md`, et rien d'autre : ni outils, ni fichiers, ni droits."""

    model_config = ConfigDict(extra="forbid")
    # Les bornes sont vérifiées par `invalid_fields`, pour un refus nommé et traduit.
    name: str = ""
    description: str = ""
    instructions: str = ""


class DecisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    accepted: bool
    # La révision que l'administrateur a lue : on ne décide pas d'un texte modifié depuis.
    revision: int
    # Motif d'un refus, montré à l'auteur ; facultatif, ignoré à une validation.
    reason: str = ""


def _input(body: SkillBody) -> SkillInput:
    skill = clean_skill(body.name, body.description, body.instructions)
    fields = invalid_fields(skill)
    if fields:
        raise ApiError("invalid_request", status_code=400, fields=fields)
    return skill


def _refusal(exc: SkillError) -> ApiError:
    status = 404 if exc.code == SKILL_NOT_FOUND else 409
    return ApiError(exc.code, status_code=status, **exc.args_dict)


def _not_found() -> ApiError:
    return ApiError(SKILL_NOT_FOUND, status_code=404)


# --- Le catalogue : l'administrateur -----------------------------------------------------


def _payload(skill: CompanionSkill) -> dict[str, Any]:
    return {
        "id": str(skill.id),
        "name": skill.name,
        "description": skill.description,
        "instructions": skill.instructions,
        # « public » (au catalogue) ou « pending » (proposition à valider ou refuser).
        "status": skill.status,
        # La personne qui l'a proposée ; vide : créée ici, ou compte supprimé.
        "author": skill.author,
        # Personnes qui ont coché cette skill : affiché à la confirmation de retrait.
        "users": skill.users,
        # À renvoyer avec la décision sur une proposition.
        "revision": skill.revision,
        "created_at": skill.created_at.isoformat(),
        "updated_at": skill.updated_at.isoformat(),
    }


@router.get(ADMIN)
async def list_skills(conn: ConnDep, _user: CompanionsRead) -> dict[str, Any]:
    return {
        "skills": [_payload(skill) for skill in await db_list_public(conn)],
        # Les propositions en attente ; une proposition refusée est retournée à son auteur.
        "proposals": [_payload(skill) for skill in await db_list_pending(conn)],
        "limits": {
            "name": NAME_MAX,
            "description": DESCRIPTION_MAX,
            "instructions": INSTRUCTIONS_MAX,
            "reason": REASON_MAX,
        },
    }


@router.get(ADMIN + "/{skill_id}")
async def get_skill(skill_id: uuid.UUID, conn: ConnDep, _user: CompanionsRead) -> dict[str, Any]:
    """La skill relue, avec le nombre de personnes qui l'ont cochée maintenant (ce que
    l'écran affiche avant de confirmer un retrait) et sa révision du moment."""
    skill = await db_get_skill(conn, skill_id)
    if skill is None or skill.status not in (PUBLIC, PENDING):
        raise _not_found()
    return _payload(skill)


@router.post(ADMIN, status_code=201)
async def create_skill(body: SkillBody, conn: ConnDep, user: CompanionsWrite) -> dict[str, Any]:
    """Crée une skill directement publique."""
    wanted = _input(body)
    try:
        async with audited(conn, user, CREATED, AUDIT_TYPE) as entry:
            skill = await db_create_public(conn, wanted)
            entry.target(skill.id, skill.name)
    except SkillError as exc:
        raise _refusal(exc) from None
    log.info("companion_skill_created", skill_id=str(skill.id), author=user.email)
    return _payload(skill)


@router.put(ADMIN + "/{skill_id}")
async def update_skill(
    skill_id: uuid.UUID, body: SkillBody, conn: ConnDep, user: CompanionsWrite
) -> dict[str, Any]:
    """Modifie une skill publique. Une proposition ne se modifie pas ici : elle se valide
    ou se refuse."""
    wanted = _input(body)
    before = await db_get_skill(conn, skill_id)
    if before is None or before.status != PUBLIC:
        raise _not_found()
    changed = [
        name
        for name in ("name", "description", "instructions")
        if getattr(before, name) != getattr(wanted, name)
    ]
    if not changed:
        return _payload(before)
    detail: dict[str, Any] = {"changed": changed}
    if "name" in changed:
        detail["previous_name"] = before.name
    try:
        async with audited(conn, user, UPDATED, AUDIT_TYPE, skill_id, wanted.name, detail):
            skill = await db_update_public(conn, skill_id, wanted)
            if skill is None:  # retirée entre la lecture et l'écriture
                raise _not_found()
    except SkillError as exc:
        raise _refusal(exc) from None
    log.info("companion_skill_updated", skill_id=str(skill_id), changed=changed, author=user.email)
    return _payload(skill)


@router.delete(ADMIN + "/{skill_id}")
async def delete_skill(skill_id: uuid.UUID, conn: ConnDep, user: CompanionsWrite) -> dict[str, Any]:
    """Retire une skill du catalogue."""
    async with audited(conn, user, DELETED, AUDIT_TYPE, skill_id) as entry:
        deleted = await db_delete_public(conn, skill_id)
        if deleted is None:
            raise _not_found()
        name, users = deleted
        entry.target(skill_id, name)
        # Le choix de ces personnes part avec la skill ; leur compagnon démarrera sans
        # elle, sans erreur, et leur page ne la montrera plus.
        entry.detail = {"users": users}
    log.info("companion_skill_deleted", skill_id=str(skill_id), users=users, author=user.email)
    return {"ok": True, "users": users}


@router.post(ADMIN + "/{skill_id}/decision")
async def decide(
    skill_id: uuid.UUID, body: DecisionBody, conn: ConnDep, user: CompanionsWrite
) -> dict[str, Any]:
    """Valide une proposition (elle devient publique pour tous) ou la refuse (son auteur
    voit le refus et son motif, et peut la reprendre)."""
    reason = "" if body.accepted else one_line(body.reason)
    if len(reason) > REASON_MAX:
        raise ApiError("invalid_request", status_code=400, fields=[FIELD_REASON_TOO_LONG])
    decision = "validated" if body.accepted else "refused"
    try:
        async with audited(conn, user, UPDATED, AUDIT_TYPE, skill_id) as entry:
            skill = await db_decide(conn, skill_id, body.revision, body.accepted, reason)
            entry.target(skill.id, skill.name)
            entry.detail = {"decision": decision, "author": skill.author}
    except SkillError as exc:
        raise _refusal(exc) from None
    log.info("companion_skill_decided", skill_id=str(skill_id), decision=decision)
    return _payload(skill)


# --- Mes propositions : la personne connectée --------------------------------------------


def _proposal(skill: CompanionSkill) -> dict[str, Any]:
    return {
        "id": str(skill.id),
        "name": skill.name,
        "description": skill.description,
        "instructions": skill.instructions,
        # « pending », « refused », ou « validated » : elle est alors publique pour tous.
        "status": "validated" if skill.status == PUBLIC else skill.status,
        "refusal_reason": skill.refusal_reason,
        "updated_at": skill.updated_at.isoformat(),
    }


@router.get(MINE)
async def my_proposals(conn: ConnDep, user: CurrentUser) -> dict[str, Any]:
    return {
        "proposals": [_proposal(skill) for skill in await db_list_proposals(conn, user.id)],
        "limits": {
            "name": NAME_MAX,
            "description": DESCRIPTION_MAX,
            "instructions": INSTRUCTIONS_MAX,
            # Propositions non validées qu'une personne peut garder.
            "proposals": PROPOSALS_MAX,
        },
    }


@router.post(MINE, status_code=201)
async def propose(body: SkillBody, conn: ConnDep, user: CurrentUser) -> dict[str, Any]:
    """Propose une skill à l'administrateur. Tant qu'elle n'est pas validée, personne ne
    peut la cocher, pas même son auteur."""
    wanted = _input(body)
    try:
        skill = await db_propose(conn, user.id, wanted)
    except SkillError as exc:
        raise _refusal(exc) from None
    log.info("companion_skill_proposed", skill_id=str(skill.id))
    return _proposal(skill)


@router.put(MINE + "/{skill_id}")
async def repropose(
    skill_id: uuid.UUID, body: SkillBody, conn: ConnDep, user: CurrentUser
) -> dict[str, Any]:
    """Modifie sa proposition (en attente ou refusée) et la remet en attente."""
    wanted = _input(body)
    try:
        skill = await db_repropose(conn, user.id, skill_id, wanted)
    except SkillError as exc:
        raise _refusal(exc) from None
    log.info("companion_skill_reproposed", skill_id=str(skill_id))
    return _proposal(skill)


@router.delete(MINE + "/{skill_id}", status_code=204)
async def withdraw(skill_id: uuid.UUID, conn: ConnDep, user: CurrentUser) -> None:
    """Retire sa proposition (en attente ou refusée)."""
    try:
        await db_withdraw(conn, user.id, skill_id)
    except SkillError as exc:
        raise _refusal(exc) from None
    log.info("companion_skill_withdrawn", skill_id=str(skill_id))
