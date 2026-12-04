"""Catalogue des rôles d'agent (epic « Compagnons — lot 2 », ticket 35bdf5ea).

Un rôle porte un libellé, une description courte et des consignes (un prompt en
Markdown) données au compagnon au démarrage de sa session. Rien d'autre : ni skills,
ni MCP, ni droits — ceux du compagnon restent ceux du profil agent que la personne
lui accorde (`companion_links.agent_profile_id`).

Le choix d'une personne est dans `companion_personalizations` (écrit par la page de
personnalisation, ticket 89ec7140) ; ce module ne fait que le compter. Rien ici ne
touche aux sessions en cours : les consignes se lisent à l'ouverture d'une session.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

import asyncpg

# Bornes de saisie, rendues à l'écran avec le catalogue (`limits`).
LABEL_MAX = 80
DESCRIPTION_MAX = 300
INSTRUCTIONS_MAX = 20_000

# Refus de saisie, nommés pour l'écran (clés i18n `fields.<code>`).
FIELD_LABEL_REQUIRED = "companion_role_label_required"
FIELD_LABEL_TOO_LONG = "companion_role_label_too_long"
FIELD_DESCRIPTION_TOO_LONG = "companion_role_description_too_long"
FIELD_INSTRUCTIONS_TOO_LONG = "companion_role_instructions_too_long"

# Un rôle et le nombre de personnes qui l'ont choisi.
_ROLES = (
    "SELECT r.id, r.label, r.description, r.instructions, r.created_at, r.updated_at, "
    "(SELECT count(*) FROM companion_personalizations p WHERE p.role_id = r.id) AS users "
    "FROM companion_roles r "
)


class RoleLabelTakenError(Exception):
    """Un autre rôle porte déjà ce libellé (à la casse et aux espaces près)."""


@dataclass(frozen=True)
class RoleInput:
    label: str
    description: str
    instructions: str


@dataclass(frozen=True)
class CompanionRole:
    id: uuid.UUID
    label: str
    description: str
    instructions: str
    created_at: datetime
    updated_at: datetime
    # Personnes qui ont choisi ce rôle.
    users: int

    @classmethod
    def from_row(cls, row: asyncpg.Record) -> CompanionRole:
        return cls(
            id=row["id"],
            label=row["label"],
            description=row["description"],
            instructions=row["instructions"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            users=row["users"],
        )


def _one_line(text: str) -> str:
    """Sans espaces en trop : ni autour, ni répétés, ni retour à la ligne."""
    return " ".join(text.replace("\x00", "").split())


def clean_instructions(text: str) -> str:
    """Des consignes telles qu'elles seront enregistrées : leur mise en forme est
    gardée (c'est du Markdown), seules les fins de ligne sont unifiées."""
    return text.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n").strip()


def clean_role(label: str, description: str, instructions: str) -> RoleInput:
    """La saisie telle qu'elle sera enregistrée."""
    return RoleInput(_one_line(label), _one_line(description), clean_instructions(instructions))


def invalid_fields(role: RoleInput) -> list[str]:
    """Ce qui empêche d'enregistrer ; vide = saisie recevable."""
    fields: list[str] = []
    if not role.label:
        fields.append(FIELD_LABEL_REQUIRED)
    if len(role.label) > LABEL_MAX:
        fields.append(FIELD_LABEL_TOO_LONG)
    if len(role.description) > DESCRIPTION_MAX:
        fields.append(FIELD_DESCRIPTION_TOO_LONG)
    if len(role.instructions) > INSTRUCTIONS_MAX:
        fields.append(FIELD_INSTRUCTIONS_TOO_LONG)
    return fields


async def db_list_roles(conn: asyncpg.Connection) -> list[CompanionRole]:
    rows = await conn.fetch(_ROLES + "ORDER BY lower(r.label), r.id")
    return [CompanionRole.from_row(row) for row in rows]


async def db_get_role(conn: asyncpg.Connection, role_id: uuid.UUID) -> CompanionRole | None:
    row = await conn.fetchrow(_ROLES + "WHERE r.id = $1", role_id)
    return CompanionRole.from_row(row) if row is not None else None


async def db_create_role(conn: asyncpg.Connection, role: RoleInput) -> CompanionRole:
    """Lève RoleLabelTakenError : l'unicité est tranchée par l'index, pas par une
    lecture préalable (deux créations simultanées n'en laissent qu'une)."""
    try:
        role_id = await conn.fetchval(
            "INSERT INTO companion_roles (label, description, instructions) "
            "VALUES ($1, $2, $3) RETURNING id",
            role.label,
            role.description,
            role.instructions,
        )
    except asyncpg.UniqueViolationError as exc:
        raise RoleLabelTakenError from exc
    created = await db_get_role(conn, role_id)
    assert created is not None
    return created


async def db_update_role(
    conn: asyncpg.Connection, role_id: uuid.UUID, role: RoleInput
) -> CompanionRole | None:
    """Rend le rôle modifié, ou None s'il n'existe plus. Lève RoleLabelTakenError."""
    try:
        found = await conn.fetchval(
            "UPDATE companion_roles SET label = $2, description = $3, instructions = $4, "
            "updated_at = now() WHERE id = $1 RETURNING id",
            role_id,
            role.label,
            role.description,
            role.instructions,
        )
    except asyncpg.UniqueViolationError as exc:
        raise RoleLabelTakenError from exc
    return await db_get_role(conn, role_id) if found is not None else None


async def db_delete_role(conn: asyncpg.Connection, role_id: uuid.UUID) -> tuple[str, int] | None:
    """Supprime le rôle ; rend son libellé et le nombre de personnes dont le choix
    est vidé (par la base : `ON DELETE SET NULL`), ou None s'il n'existe plus.

    Le rôle est verrouillé avant le décompte : une personne qui le choisit au même
    moment attend la fin de la suppression, et son choix est alors refusé (clé
    étrangère) — le nombre rendu est donc exact."""
    async with conn.transaction():
        label = await conn.fetchval(
            "SELECT label FROM companion_roles WHERE id = $1 FOR UPDATE", role_id
        )
        if label is None:
            return None
        users = await conn.fetchval(
            "SELECT count(*) FROM companion_personalizations WHERE role_id = $1", role_id
        )
        await conn.execute("DELETE FROM companion_roles WHERE id = $1", role_id)
    return str(label), int(users)
