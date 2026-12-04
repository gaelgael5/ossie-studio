"""Personnalisation du compagnon par la personne (epic « Compagnons — lot 2 », ticket
89ec7140 ; Gael : « Un utilisateur choisit un rôle. Dans sa page de personnalisation il
voit en lecture seule le rôle qu'il a choisi et peut ajouter une personnalisation. »).

Une ligne par personne dans `companion_personalizations` : le rôle qu'elle a choisi dans
le catalogue (ou aucun) et ses consignes personnelles, qui s'ajoutent à celles du rôle
sans les remplacer. La personne ne modifie jamais les consignes d'un rôle : elle choisit
un rôle, et écrit les siennes à côté.

S'y ajoutent les skills publiques qu'elle a cochées (ticket e79a0079, `skills.py`) : elles
font partie de la même page, du même enregistrement, et sont lues au même moment.

Toujours lue et écrite pour une personne désignée par la session de l'IHM, ou par la
session de compagnon qui s'ouvre pour elle : aucune fonction ne prend l'identifiant d'un
autre compte venu de l'extérieur.

Rien ici ne touche aux sessions en cours : la personnalisation se lit à l'ouverture d'une
session (`CompanionSessions._open`), jamais pendant une conversation.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import asyncpg

from ossie_studio.companions.runtime import SessionSkill
from ossie_studio.companions.skills import db_chosen_skills, db_set_chosen_skills

# Borne des consignes personnelles, rendue à l'écran (`limits`). Plus courte que celle
# d'un rôle (20 000) : ce sont des préférences ajoutées à un rôle, pas un second rôle.
PERSONAL_INSTRUCTIONS_MAX = 5_000

# Refus de saisie, nommé pour l'écran (clé i18n `fields.<code>`).
FIELD_PERSONAL_INSTRUCTIONS_TOO_LONG = "companion_personal_instructions_too_long"

# Clé étrangère du rôle choisi (migration 0076) : violée quand le rôle n'existe pas ou plus.
_ROLE_FK = "companion_personalizations_role_id_fkey"


class RoleGoneError(Exception):
    """Le rôle choisi n'existe pas, ou plus, dans le catalogue."""


@dataclass(frozen=True)
class Personalization:
    # None : aucun rôle (jamais choisi, ou supprimé par un administrateur).
    role_id: uuid.UUID | None
    # Les consignes du rôle telles qu'elles sont maintenant ; vides sans rôle.
    role_instructions: str
    personal_instructions: str
    # Les skills cochées et encore publiques (ticket e79a0079), par nom : leurs
    # identifiants pour la page, leur contenu pour la session du compagnon.
    skill_ids: tuple[uuid.UUID, ...] = ()
    skills: tuple[SessionSkill, ...] = ()


@dataclass(frozen=True)
class PersonalizationChange:
    """Ce que la personne change ; ce qu'elle ne donne pas reste tel qu'il est (changer
    de rôle ne touche pas à ses consignes, et inversement)."""

    set_role: bool = False
    # Lu seulement si `set_role` ; None : aucun rôle.
    role_id: uuid.UUID | None = None
    # None : inchangées. Vides : acceptées.
    personal_instructions: str | None = None
    # None : inchangées. Sinon, la liste complète des skills cochées (vide : aucune).
    skill_ids: tuple[uuid.UUID, ...] | None = None

    @property
    def empty(self) -> bool:
        return not self.changes_row and self.skill_ids is None

    @property
    def changes_row(self) -> bool:
        """Le rôle ou les consignes personnelles changent (la ligne de la personne)."""
        return self.set_role or self.personal_instructions is not None


async def db_get_personalization(conn: asyncpg.Connection, user_id: uuid.UUID) -> Personalization:
    """La personnalisation de cette personne ; sans ligne : ni rôle ni consignes."""
    chosen = await db_chosen_skills(conn, user_id)
    skill_ids = tuple(skill_id for skill_id, _ in chosen)
    skills = tuple(skill for _, skill in chosen)
    row = await conn.fetchrow(
        "SELECT r.id AS role_id, coalesce(r.instructions, '') AS role_instructions, "
        "p.personal_instructions "
        "FROM companion_personalizations p LEFT JOIN companion_roles r ON r.id = p.role_id "
        "WHERE p.user_id = $1",
        user_id,
    )
    if row is None:
        return Personalization(None, "", "", skill_ids, skills)
    return Personalization(
        row["role_id"], row["role_instructions"], row["personal_instructions"], skill_ids, skills
    )


async def db_save_personalization(
    conn: asyncpg.Connection, user_id: uuid.UUID, change: PersonalizationChange
) -> None:
    """Enregistre ce qui change, en une seule transaction (tout ou rien).

    Lève RoleGoneError : c'est la clé étrangère qui tranche, pas une lecture préalable
    (un rôle supprimé au même moment est refusé, jamais enregistré). Lève
    SkillError(SKILL_NOT_FOUND) si une skill cochée n'est pas, ou plus, publique."""
    if change.empty:
        return
    async with conn.transaction():
        if change.changes_row:
            await _save_row(conn, user_id, change)
        if change.skill_ids is not None:
            await db_set_chosen_skills(conn, user_id, change.skill_ids)


async def _save_row(
    conn: asyncpg.Connection, user_id: uuid.UUID, change: PersonalizationChange
) -> None:
    try:
        await conn.execute(
            "INSERT INTO companion_personalizations (user_id, role_id, personal_instructions) "
            "VALUES ($1, $2, coalesce($4, '')) ON CONFLICT (user_id) DO UPDATE SET "
            "role_id = CASE WHEN $3 THEN EXCLUDED.role_id "
            "ELSE companion_personalizations.role_id END, "
            "personal_instructions = "
            "coalesce($4, companion_personalizations.personal_instructions), "
            "updated_at = now()",
            user_id,
            change.role_id if change.set_role else None,
            change.set_role,
            change.personal_instructions,
        )
    except asyncpg.ForeignKeyViolationError as exc:
        if exc.constraint_name != _ROLE_FK:
            raise
        raise RoleGoneError from exc
