"""Règles de choix du moteur du compagnon (epic « Compagnons — lot 3 », ticket ecde63ad).

L'administrateur décide de ce que chacun peut choisir dans le volet : rien (tout ce qui est
ouvert est permis), une règle pour tout le monde, ou une règle propre à un rôle d'agent, qui
remplace celle de tout le monde pour les personnes de ce rôle (décision 2). Une règle permet
Copilot ou non, en entier (décision 6), et pour chaque connexion citée tous ses modèles ou
une sélection ; une connexion qu'elle ne cite pas n'est pas permise.

Ce module dit seulement quelle règle vaut pour qui. Elle s'applique côté serveur dans
`connections.resolve_usable_connections` (la liste des choix utilisables d'une personne,
qui sert au sélecteur comme au refus à l'ouverture d'une session) et, pour Copilot, par
`resolve_companion_permitted` : jamais seulement à l'écran (interdit du ticket).

Le rôle étant choisi par la personne, seule la règle de tout le monde est un vrai verrou
(décision 8, assumée par Gael) : changer de rôle change de règle.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime

import asyncpg

from ossie_studio.companions.catalog import GITHUB_COPILOT

# Ce que le volet dit de la règle qui s'applique à la personne (jamais son contenu).
EVERYONE = "everyone"
ROLE = "role"

# Refus de saisie, nommés pour l'écran (clés i18n `fields.<code>`).
FIELD_MODELS_REQUIRED = "companion_choice_rule_models_required"
FIELD_CONNECTION_TWICE = "companion_choice_rule_connection_twice"

# Par connexion, les règles qui la citent : (rôle, libellé du rôle) ; (None, None) pour celle
# de tout le monde.
Citing = dict[uuid.UUID, list[tuple[uuid.UUID | None, str | None]]]

_RULES = (
    "SELECT r.id, r.role_id, ro.label AS role_label, r.copilot, r.updated_at "
    "FROM companion_choice_rules r LEFT JOIN companion_roles ro ON ro.id = r.role_id "
)


@dataclass(frozen=True)
class RuleConnection:
    connection_id: uuid.UUID
    label: str
    # None : tous les modèles de la connexion (ou de la clé personnelle) ; sinon la sélection,
    # jamais vide (contrainte de la migration 0105).
    models: tuple[str, ...] | None


@dataclass(frozen=True)
class ChoiceRule:
    id: uuid.UUID
    role_id: uuid.UUID | None
    role_label: str | None
    copilot: bool
    updated_at: datetime
    connections: tuple[RuleConnection, ...] = field(default=())

    @property
    def scope(self) -> str:
        return EVERYONE if self.role_id is None else ROLE

    def models_for(self, connection_id: uuid.UUID) -> tuple[str, ...] | None:
        for c in self.connections:
            if c.connection_id == connection_id:
                return c.models
        raise KeyError(connection_id)

    def cites(self, connection_id: uuid.UUID) -> bool:
        return any(c.connection_id == connection_id for c in self.connections)


@dataclass(frozen=True)
class RuleInput:
    role_id: uuid.UUID | None
    copilot: bool
    # (connexion, modèles) ; modèles None : tous.
    connections: tuple[tuple[uuid.UUID, tuple[str, ...] | None], ...]


async def _with_connections(
    conn: asyncpg.Connection, rows: list[asyncpg.Record]
) -> list[ChoiceRule]:
    if not rows:
        return []
    cited = await conn.fetch(
        "SELECT rc.rule_id, rc.connection_id, c.label, rc.models "
        "FROM companion_choice_rule_connections rc "
        "JOIN companion_connections c ON c.id = rc.connection_id "
        "WHERE rc.rule_id = ANY($1::uuid[]) ORDER BY lower(c.label), c.id",
        [r["id"] for r in rows],
    )
    by_rule: dict[uuid.UUID, list[RuleConnection]] = {}
    for c in cited:
        models = tuple(c["models"]) if c["models"] is not None else None
        by_rule.setdefault(c["rule_id"], []).append(
            RuleConnection(c["connection_id"], c["label"], models)
        )
    return [
        ChoiceRule(
            id=r["id"],
            role_id=r["role_id"],
            role_label=r["role_label"],
            copilot=r["copilot"],
            updated_at=r["updated_at"],
            connections=tuple(by_rule.get(r["id"], ())),
        )
        for r in rows
    ]


async def db_list_rules(conn: asyncpg.Connection) -> list[ChoiceRule]:
    """La règle de tout le monde d'abord, puis celles des rôles par libellé."""
    rows = await conn.fetch(_RULES + "ORDER BY r.role_id IS NOT NULL, lower(ro.label), r.id")
    return await _with_connections(conn, rows)


async def db_get_rule(conn: asyncpg.Connection, rule_id: uuid.UUID) -> ChoiceRule | None:
    rows = await conn.fetch(_RULES + "WHERE r.id = $1", rule_id)
    found = await _with_connections(conn, rows)
    return found[0] if found else None


async def db_rule_by_role(conn: asyncpg.Connection, role_id: uuid.UUID | None) -> ChoiceRule | None:
    rows = await conn.fetch(_RULES + "WHERE r.role_id IS NOT DISTINCT FROM $1", role_id)
    found = await _with_connections(conn, rows)
    return found[0] if found else None


async def db_rule_for_user(conn: asyncpg.Connection, user_id: uuid.UUID) -> ChoiceRule | None:
    """La règle qui vaut pour cette personne : celle de son rôle s'il en a une, sinon celle
    de tout le monde, sinon None (tout ce qui est ouvert est permis).

    Relue en base à chaque appel, jamais gardée en mémoire : c'est ce qui fait qu'un rôle
    changé, une règle modifiée ou supprimée valent dès le tour suivant, y compris pour une
    session déjà ouverte."""
    rows = await conn.fetch(
        "SELECT r.id, r.role_id, ro.label AS role_label, r.copilot, r.updated_at "
        "FROM companion_choice_rules r LEFT JOIN companion_roles ro ON ro.id = r.role_id "
        "WHERE r.role_id IS NULL OR r.role_id = "
        "(SELECT role_id FROM companion_personalizations WHERE user_id = $1) "
        # La règle du rôle d'abord : elle remplace celle de tout le monde (décision 2).
        "ORDER BY r.role_id IS NULL LIMIT 1",
        user_id,
    )
    found = await _with_connections(conn, rows)
    return found[0] if found else None


async def db_save_rule(conn: asyncpg.Connection, rule: RuleInput) -> uuid.UUID:
    """Crée ou remplace la règle de ce périmètre (tout le monde, ou ce rôle) ; rend son id.
    Lève `asyncpg.ForeignKeyViolationError` : rôle ou connexion inconnus."""
    async with conn.transaction():
        # L'unicité du périmètre est tranchée par la base (NULLS NOT DISTINCT), pas par une
        # lecture préalable : deux enregistrements simultanés aboutissent à une seule règle.
        rule_id: uuid.UUID = await conn.fetchval(
            "INSERT INTO companion_choice_rules (role_id, copilot) VALUES ($1, $2) "
            "ON CONFLICT ON CONSTRAINT companion_choice_rules_role_key DO UPDATE SET "
            "copilot = EXCLUDED.copilot, updated_at = now() RETURNING id",
            rule.role_id,
            rule.copilot,
        )
        await conn.execute(
            "DELETE FROM companion_choice_rule_connections WHERE rule_id = $1", rule_id
        )
        if rule.connections:
            await conn.executemany(
                "INSERT INTO companion_choice_rule_connections (rule_id, connection_id, models) "
                "VALUES ($1, $2, $3)",
                [
                    (rule_id, connection_id, list(models) if models is not None else None)
                    for connection_id, models in rule.connections
                ],
            )
    return rule_id


async def db_delete_rule(conn: asyncpg.Connection, rule_id: uuid.UUID) -> bool:
    found = await conn.fetchval(
        "DELETE FROM companion_choice_rules WHERE id = $1 RETURNING true", rule_id
    )
    return bool(found)


async def db_rules_citing(conn: asyncpg.Connection) -> Citing:
    """Par connexion, les règles qui la citent (rôle et libellé ; None : tout le monde) :
    ce que la confirmation de suppression d'une connexion nomme (écueil du ticket)."""
    rows = await conn.fetch(
        "SELECT rc.connection_id, r.role_id, ro.label AS role_label "
        "FROM companion_choice_rule_connections rc "
        "JOIN companion_choice_rules r ON r.id = rc.rule_id "
        "LEFT JOIN companion_roles ro ON ro.id = r.role_id "
        "ORDER BY r.role_id IS NOT NULL, lower(ro.label), r.id"
    )
    citing: Citing = {}
    for row in rows:
        citing.setdefault(row["connection_id"], []).append((row["role_id"], row["role_label"]))
    return citing


def companion_permitted(rule: ChoiceRule | None, companion_id: str) -> bool:
    """Un moteur sans connexion est-il permis ? Seul Copilot en est un : il se permet en
    entier, ses modèles ne se filtrent pas (décision 6). Les moteurs sur connexion sont
    filtrés connexion par connexion (`resolve_usable_connections`)."""
    if rule is None or companion_id != GITHUB_COPILOT:
        return True
    return rule.copilot


async def resolve_companion_permitted(
    conn: asyncpg.Connection, user_id: uuid.UUID, companion_id: str
) -> bool:
    return companion_permitted(await db_rule_for_user(conn, user_id), companion_id)
