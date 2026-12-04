"""Skills des compagnons (epic « Compagnons — lot 2 », ticket e79a0079 ; Gael : « Il
choisit parmi les publiques (il les coche), et peut faire des propositions à l'admin qui
les valide. »).

Une skill suit le format des Agent Skills : le contenu d'un `SKILL.md`, soit un nom, une
description et des instructions. Rien d'autre : ni outils, ni fichiers joints, ni droits —
ceux du compagnon restent ceux du profil agent que la personne lui accorde.

Trois états (`status`) :

- `public`  : au catalogue, tenu par l'administrateur ; chacun peut la cocher ;
- `pending` : proposée par une personne, en attente de la décision de l'administrateur ;
- `refused` : refusée ; son auteur peut la reprendre et la proposer de nouveau.

Seule une skill publique est donnée à un compagnon, et seulement à ceux qui l'ont cochée :
une proposition n'est utilisable par personne, pas même par son auteur. Nul ne voit les
propositions des autres, sauf l'administrateur pour celles qui attendent sa décision.

Rien ici ne touche aux sessions en cours : les skills se lisent à l'ouverture d'une
session (`db_chosen_skills`, appelée par `personalization.py`).
"""

from __future__ import annotations

import re
import unicodedata
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

import asyncpg

from ossie_studio.companions.roles import clean_instructions
from ossie_studio.companions.runtime import SessionSkill

PUBLIC = "public"
PENDING = "pending"
REFUSED = "refused"

# Bornes de saisie, rendues à l'écran (`limits`). Nom et description : celles du format
# des Agent Skills (agentskills.io/specification).
NAME_MAX = 64
DESCRIPTION_MAX = 1024
INSTRUCTIONS_MAX = 20_000
REASON_MAX = 500
# Propositions non validées (en attente ou refusées) qu'une personne peut garder.
PROPOSALS_MAX = 20

# Le nom d'une Agent Skill : minuscules, chiffres et tirets simples, ni au début ni à la
# fin. C'est aussi le nom de son répertoire quand elle est donnée au moteur.
_NAME = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
# Points de code qui ne sont pas du texte : marque d'ordre des octets et non-caractères.
_NOT_TEXT = frozenset({0xFEFF, 0xFFFE, 0xFFFF})

# Refus de saisie, nommés pour l'écran (clés i18n `fields.<code>`).
FIELD_NAME_REQUIRED = "companion_skill_name_required"
FIELD_NAME_INVALID = "companion_skill_name_invalid"
FIELD_NAME_TOO_LONG = "companion_skill_name_too_long"
FIELD_DESCRIPTION_REQUIRED = "companion_skill_description_required"
FIELD_DESCRIPTION_TOO_LONG = "companion_skill_description_too_long"
FIELD_INSTRUCTIONS_REQUIRED = "companion_skill_instructions_required"
FIELD_INSTRUCTIONS_TOO_LONG = "companion_skill_instructions_too_long"
FIELD_REASON_TOO_LONG = "companion_skill_reason_too_long"

# Refus d'une opération, nommés pour l'écran (clés i18n `errors.<code>`).
SKILL_NOT_FOUND = "companion_skill_not_found"
SKILL_NAME_TAKEN = "companion_skill_name_taken"
SKILL_NOT_PENDING = "companion_skill_not_pending"
SKILL_CHANGED = "companion_skill_changed"
SKILL_ALREADY_PUBLIC = "companion_skill_already_public"
SKILL_PROPOSALS_LIMIT = "companion_skill_proposals_limit"

# Une skill, la personne qui l'a proposée et le nombre de personnes qui l'ont cochée.
_SKILLS = (
    "SELECT s.id, s.name, s.description, s.instructions, s.status, s.refusal_reason, "
    "s.revision, s.created_at, s.updated_at, "
    "coalesce(nullif(btrim(u.display_name), '') || ' <' || u.email || '>', u.email, '') "
    "AS author, "
    "(SELECT count(*) FROM companion_skill_choices c WHERE c.skill_id = s.id) AS users "
    "FROM companion_skills s LEFT JOIN users u ON u.id = s.author_id "
)


class SkillError(Exception):
    """Refus nommé d'une opération sur une skill : `code` est l'un des `SKILL_*`."""

    def __init__(self, code: str, **args: object) -> None:
        super().__init__(code)
        self.code = code
        self.args_dict = args


@dataclass(frozen=True)
class SkillInput:
    name: str
    description: str
    instructions: str


@dataclass(frozen=True)
class CompanionSkill:
    id: uuid.UUID
    name: str
    description: str
    instructions: str
    status: str
    # Motif écrit par l'administrateur à un refus ; vide sinon.
    refusal_reason: str
    revision: int
    created_at: datetime
    updated_at: datetime
    # La personne qui l'a proposée, pour l'administrateur ; vide : créée par lui, ou
    # compte supprimé.
    author: str
    # Personnes qui ont coché cette skill.
    users: int

    @classmethod
    def from_row(cls, row: asyncpg.Record) -> CompanionSkill:
        return cls(
            id=row["id"],
            name=row["name"],
            description=row["description"],
            instructions=row["instructions"],
            status=row["status"],
            refusal_reason=row["refusal_reason"],
            revision=row["revision"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            author=row["author"],
            users=row["users"],
        )


# --- Saisie ------------------------------------------------------------------------------


def one_line(text: str) -> str:
    """Sur une ligne, sans espaces en trop ni caractère de contrôle : ce texte finit dans
    l'en-tête d'un `SKILL.md` (description) ou dans une liste à l'écran (motif)."""
    # Les blancs (retours à la ligne, tabulations) deviennent des espaces avant que les
    # caractères de contrôle ne soient retirés ; puis les espaces sont resserrés.
    spaced = " ".join(text.split())
    kept = (c for c in spaced if unicodedata.category(c) != "Cc" and ord(c) not in _NOT_TEXT)
    return " ".join("".join(kept).split())


def valid_name(name: str) -> bool:
    """Un nom recevable pour une Agent Skill, donc sûr comme nom de répertoire."""
    return len(name) <= NAME_MAX and _NAME.fullmatch(name) is not None


def clean_skill(name: str, description: str, instructions: str) -> SkillInput:
    """La saisie telle qu'elle sera enregistrée. Le nom n'est jamais corrigé à la place
    de la personne : un nom non recevable est refusé avec un message."""
    return SkillInput(name.strip(), one_line(description), clean_instructions(instructions))


def invalid_fields(skill: SkillInput) -> list[str]:
    """Ce qui empêche d'enregistrer ; vide = saisie recevable."""
    fields: list[str] = []
    if not skill.name:
        fields.append(FIELD_NAME_REQUIRED)
    elif len(skill.name) > NAME_MAX:
        fields.append(FIELD_NAME_TOO_LONG)
    elif not valid_name(skill.name):
        fields.append(FIELD_NAME_INVALID)
    if not skill.description:
        fields.append(FIELD_DESCRIPTION_REQUIRED)
    if len(skill.description) > DESCRIPTION_MAX:
        fields.append(FIELD_DESCRIPTION_TOO_LONG)
    if not skill.instructions:
        fields.append(FIELD_INSTRUCTIONS_REQUIRED)
    if len(skill.instructions) > INSTRUCTIONS_MAX:
        fields.append(FIELD_INSTRUCTIONS_TOO_LONG)
    return fields


# --- Lecture -----------------------------------------------------------------------------


async def db_list_public(conn: asyncpg.Connection) -> list[CompanionSkill]:
    """Le catalogue, par nom."""
    rows = await conn.fetch(_SKILLS + "WHERE s.status = 'public' ORDER BY s.name")
    return [CompanionSkill.from_row(row) for row in rows]


async def db_list_pending(conn: asyncpg.Connection) -> list[CompanionSkill]:
    """Les propositions qui attendent l'administrateur, la plus ancienne d'abord."""
    rows = await conn.fetch(_SKILLS + "WHERE s.status = 'pending' ORDER BY s.updated_at, s.id")
    return [CompanionSkill.from_row(row) for row in rows]


async def db_list_proposals(conn: asyncpg.Connection, user_id: uuid.UUID) -> list[CompanionSkill]:
    """Ce que cette personne a proposé, dans tous ses états (en attente, refusé, validé),
    dans l'ordre où elle l'a proposé."""
    rows = await conn.fetch(_SKILLS + "WHERE s.author_id = $1 ORDER BY s.created_at, s.id", user_id)
    return [CompanionSkill.from_row(row) for row in rows]


async def db_get_skill(conn: asyncpg.Connection, skill_id: uuid.UUID) -> CompanionSkill | None:
    row = await conn.fetchrow(_SKILLS + "WHERE s.id = $1", skill_id)
    return CompanionSkill.from_row(row) if row is not None else None


async def _fetched(conn: asyncpg.Connection, skill_id: uuid.UUID) -> CompanionSkill:
    skill = await db_get_skill(conn, skill_id)
    assert skill is not None
    return skill


# --- Catalogue : l'administrateur --------------------------------------------------------


async def db_create_public(conn: asyncpg.Connection, skill: SkillInput) -> CompanionSkill:
    """Lève SkillError(SKILL_NAME_TAKEN) : l'unicité est tranchée par l'index, pas par
    une lecture préalable (deux créations simultanées n'en laissent qu'une)."""
    try:
        skill_id = await conn.fetchval(
            "INSERT INTO companion_skills (name, description, instructions, status) "
            "VALUES ($1, $2, $3, 'public') RETURNING id",
            skill.name,
            skill.description,
            skill.instructions,
        )
    except asyncpg.UniqueViolationError as exc:
        raise SkillError(SKILL_NAME_TAKEN, name=skill.name) from exc
    return await _fetched(conn, skill_id)


async def db_update_public(
    conn: asyncpg.Connection, skill_id: uuid.UUID, skill: SkillInput
) -> CompanionSkill | None:
    """Rend la skill publique modifiée, ou None si elle n'est pas (ou plus) au catalogue.
    Lève SkillError(SKILL_NAME_TAKEN)."""
    try:
        found = await conn.fetchval(
            "UPDATE companion_skills SET name = $2, description = $3, instructions = $4, "
            "revision = revision + 1, updated_at = now() "
            "WHERE id = $1 AND status = 'public' RETURNING id",
            skill_id,
            skill.name,
            skill.description,
            skill.instructions,
        )
    except asyncpg.UniqueViolationError as exc:
        raise SkillError(SKILL_NAME_TAKEN, name=skill.name) from exc
    return await _fetched(conn, skill_id) if found is not None else None


async def db_delete_public(conn: asyncpg.Connection, skill_id: uuid.UUID) -> tuple[str, int] | None:
    """Retire la skill du catalogue ; rend son nom et le nombre de personnes qui
    l'avaient cochée (leur choix part avec elle : `ON DELETE CASCADE`), ou None si elle
    n'est pas au catalogue.

    La skill est verrouillée avant le décompte : une personne qui la coche au même
    moment attend la fin du retrait, et son choix est alors refusé — le nombre rendu est
    donc exact."""
    async with conn.transaction():
        name = await conn.fetchval(
            "SELECT name FROM companion_skills WHERE id = $1 AND status = 'public' FOR UPDATE",
            skill_id,
        )
        if name is None:
            return None
        users = await conn.fetchval(
            "SELECT count(*) FROM companion_skill_choices WHERE skill_id = $1", skill_id
        )
        await conn.execute("DELETE FROM companion_skills WHERE id = $1", skill_id)
    return str(name), int(users)


async def db_decide(
    conn: asyncpg.Connection, skill_id: uuid.UUID, revision: int, accepted: bool, reason: str
) -> CompanionSkill:
    """Valide (la skill devient publique pour tous) ou refuse (avec un motif) une
    proposition en attente, telle que l'administrateur l'a lue (`revision`).

    Lève SkillError : SKILL_NOT_FOUND ; SKILL_NOT_PENDING (déjà décidée) ; SKILL_CHANGED
    (modifiée par son auteur depuis la lecture) ; SKILL_NAME_TAKEN (une skill publique a
    pris ce nom entre-temps : c'est l'index qui tranche, la proposition reste en attente).
    """
    async with conn.transaction():
        row = await conn.fetchrow(
            "SELECT name, status, revision FROM companion_skills WHERE id = $1 FOR UPDATE",
            skill_id,
        )
        if row is None:
            raise SkillError(SKILL_NOT_FOUND)
        if row["status"] != PENDING:
            raise SkillError(SKILL_NOT_PENDING)
        if row["revision"] != revision:
            raise SkillError(SKILL_CHANGED)
        if not accepted:
            await conn.execute(
                "UPDATE companion_skills SET status = 'refused', refusal_reason = $2, "
                "updated_at = now() WHERE id = $1",
                skill_id,
                reason,
            )
        else:
            try:
                await conn.execute(
                    "UPDATE companion_skills SET status = 'public', owner_id = NULL, "
                    "refusal_reason = '', updated_at = now() WHERE id = $1",
                    skill_id,
                )
            except asyncpg.UniqueViolationError as exc:
                raise SkillError(SKILL_NAME_TAKEN, name=row["name"]) from exc
    return await _fetched(conn, skill_id)


# --- Propositions : la personne ----------------------------------------------------------


async def _refuse_public_name(conn: asyncpg.Connection, name: str) -> None:
    """Une proposition ne prend pas le nom d'une skill publique : son auteur le sait tout
    de suite (le catalogue est visible de tous), sans attendre l'administrateur. Une
    lecture, pas une contrainte : si le nom est pris après coup, c'est la validation qui
    le refusera."""
    taken = await conn.fetchval(
        "SELECT 1 FROM companion_skills WHERE name = $1 AND status = 'public'", name
    )
    if taken is not None:
        raise SkillError(SKILL_NAME_TAKEN, name=name)


async def db_propose(
    conn: asyncpg.Connection, user_id: uuid.UUID, skill: SkillInput
) -> CompanionSkill:
    """Enregistre la proposition de cette personne, en attente de validation.
    Lève SkillError : SKILL_PROPOSALS_LIMIT, SKILL_NAME_TAKEN."""
    async with conn.transaction():
        # Deux propositions simultanées de la même personne ne dépassent pas la borne.
        await conn.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))",
            f"companion-skill-proposals:{user_id}",
        )
        kept = await conn.fetchval(
            "SELECT count(*) FROM companion_skills WHERE owner_id = $1", user_id
        )
        if kept >= PROPOSALS_MAX:
            raise SkillError(SKILL_PROPOSALS_LIMIT, max=PROPOSALS_MAX)
        await _refuse_public_name(conn, skill.name)
        skill_id = await conn.fetchval(
            "INSERT INTO companion_skills "
            "(name, description, instructions, status, author_id, owner_id) "
            "VALUES ($1, $2, $3, 'pending', $4, $4) RETURNING id",
            skill.name,
            skill.description,
            skill.instructions,
            user_id,
        )
    return await _fetched(conn, skill_id)


async def db_repropose(
    conn: asyncpg.Connection, user_id: uuid.UUID, skill_id: uuid.UUID, skill: SkillInput
) -> CompanionSkill:
    """Modifie la proposition de cette personne et la remet en attente de validation :
    c'est ainsi qu'une proposition refusée est reprise. Le motif du refus est effacé, la
    révision avance (l'administrateur ne décide jamais d'un texte qu'il n'a pas lu).

    Lève SkillError : SKILL_NOT_FOUND (inconnue, ou d'une autre personne — même refus,
    pour ne rien révéler) ; SKILL_ALREADY_PUBLIC (validée : elle est au catalogue, seul
    l'administrateur la modifie) ; SKILL_NAME_TAKEN."""
    async with conn.transaction():
        status = await conn.fetchval(
            "SELECT status FROM companion_skills WHERE id = $1 AND author_id = $2 FOR UPDATE",
            skill_id,
            user_id,
        )
        if status is None:
            raise SkillError(SKILL_NOT_FOUND)
        if status == PUBLIC:
            raise SkillError(SKILL_ALREADY_PUBLIC)
        await _refuse_public_name(conn, skill.name)
        await conn.execute(
            "UPDATE companion_skills SET name = $2, description = $3, instructions = $4, "
            "status = 'pending', refusal_reason = '', revision = revision + 1, "
            "updated_at = now() WHERE id = $1",
            skill_id,
            skill.name,
            skill.description,
            skill.instructions,
        )
    return await _fetched(conn, skill_id)


async def db_withdraw(conn: asyncpg.Connection, user_id: uuid.UUID, skill_id: uuid.UUID) -> None:
    """Supprime la proposition (en attente ou refusée) de cette personne.
    Lève SkillError : SKILL_NOT_FOUND, SKILL_ALREADY_PUBLIC."""
    async with conn.transaction():
        status = await conn.fetchval(
            "SELECT status FROM companion_skills WHERE id = $1 AND author_id = $2 FOR UPDATE",
            skill_id,
            user_id,
        )
        if status is None:
            raise SkillError(SKILL_NOT_FOUND)
        if status == PUBLIC:
            raise SkillError(SKILL_ALREADY_PUBLIC)
        await conn.execute("DELETE FROM companion_skills WHERE id = $1", skill_id)


# --- Skills cochées ----------------------------------------------------------------------


async def db_chosen_skills(
    conn: asyncpg.Connection, user_id: uuid.UUID
) -> list[tuple[uuid.UUID, SessionSkill]]:
    """Les skills que cette personne a cochées **et qui sont encore publiques**, par nom :
    ce que sa page montre coché, et ce que son compagnon reçoit à l'ouverture d'une
    session. Une skill retirée du catalogue n'y est plus (son choix est parti avec elle),
    une skill qui ne serait plus publique est ignorée : jamais d'erreur."""
    rows = await conn.fetch(
        "SELECT s.id, s.name, s.description, s.instructions "
        "FROM companion_skill_choices c JOIN companion_skills s ON s.id = c.skill_id "
        "WHERE c.user_id = $1 AND s.status = 'public' ORDER BY s.name",
        user_id,
    )
    return [
        (row["id"], SessionSkill(row["name"], row["description"], row["instructions"]))
        for row in rows
    ]


async def db_set_chosen_skills(
    conn: asyncpg.Connection, user_id: uuid.UUID, skill_ids: Sequence[uuid.UUID]
) -> None:
    """Remplace les skills cochées par cette personne (liste vide : aucune).

    Lève SkillError(SKILL_NOT_FOUND), sans rien écrire, si l'une n'est pas une skill
    publique : inconnue, retirée du catalogue, ou simple proposition (même la sienne).
    Les skills cochées sont verrouillées le temps de l'écriture : un retrait simultané
    attend, puis emporte le choix."""
    wanted = list(dict.fromkeys(skill_ids))
    async with conn.transaction():
        found = await conn.fetch(
            "SELECT id FROM companion_skills WHERE id = ANY($1::uuid[]) AND status = 'public' "
            "FOR SHARE",
            wanted,
        )
        if len(found) != len(wanted):
            raise SkillError(SKILL_NOT_FOUND)
        await conn.execute(
            "DELETE FROM companion_skill_choices "
            "WHERE user_id = $1 AND skill_id <> ALL($2::uuid[])",
            user_id,
            wanted,
        )
        await conn.execute(
            "INSERT INTO companion_skill_choices (user_id, skill_id) "
            "SELECT $1, unnest($2::uuid[]) ON CONFLICT DO NOTHING",
            user_id,
            wanted,
        )
