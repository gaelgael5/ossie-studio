"""Règles d'arrivée par domaine (epic 0b93ce3a « Arrivée des nouveaux comptes », ticket
462a6bf1). Gael, 04/12/2026 : « quand un utilisateur d'un domaine arrive pour la première
fois […] ton domaine c'est ça, tu as accès à cet espace en lecteur ou en contributeur ».

Une règle « domaine → équipe » : le nouveau compte entre dans l'équipe, qui porte ses
accès aux espaces (`space_team_profiles`). Règles :
- même normalisation que « Domaines permis » (`settings.normalized_domains`) ;
  comparaison exacte, un sous-domaine n'est concerné que s'il a sa propre règle ;
- une règle par domaine ; une équipe peut servir à plusieurs domaines ;
- seulement à la **création** du compte : modifier ou retirer une règle ne touche aucun
  compte existant (décision du ticket : pas de rattrapage, pas de retrait).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import asyncpg
import structlog

from ossie_studio.signup.settings import normalized_domains

log = structlog.get_logger(__name__)

# Origine du rattachement posé par une règle (contrainte `user_teams_origin_check`).
DOMAIN_ORIGIN = "domain"


@dataclass(frozen=True)
class RuleInput:
    domain: str
    team_id: uuid.UUID


class RuleError(Exception):
    """Refus nommé d'une liste de règles : `code` (code d'erreur de l'API), le nom du
    paramètre de son message (`domain` ou `team`) et la valeur fautive telle que saisie."""

    def __init__(self, code: str, param: str, value: str) -> None:
        super().__init__(code)
        self.code = code
        self.param = param
        self.value = value


def email_domain(email: str) -> str:
    return email.rsplit("@", 1)[-1].strip().lower()


async def resolve_rules(conn: asyncpg.Connection, wanted: list[RuleInput]) -> list[RuleInput]:
    """La liste normalisée, ou le premier refus : domaine invalide, domaine en double,
    équipe inconnue."""
    kept: list[RuleInput] = []
    seen: set[str] = set()
    for rule in wanted:
        domains, refused = normalized_domains([rule.domain])
        if refused or not domains:
            raise RuleError("signup_domain_invalid", "domain", rule.domain.strip())
        if domains[0] in seen:
            raise RuleError("signup_rule_domain_duplicate", "domain", domains[0])
        seen.add(domains[0])
        kept.append(RuleInput(domains[0], rule.team_id))
    team_ids = list({rule.team_id for rule in kept})
    known = {r["id"] for r in await conn.fetch("SELECT id FROM teams WHERE id = ANY($1)", team_ids)}
    for rule in kept:
        if rule.team_id not in known:
            raise RuleError("signup_rule_team_unknown", "team", str(rule.team_id))
    return kept


async def db_list_rules(conn: asyncpg.Connection) -> list[dict[str, object]]:
    """Les règles, triées par domaine, avec le nom de l'équipe et les accès qu'elle donne
    (« exemple.fr → Espace X (lecteur) »)."""
    rows = await conn.fetch(
        "SELECT r.domain, t.id AS team_id, t.name AS team_name FROM domain_team_rules r "
        "JOIN teams t ON t.id = r.team_id ORDER BY r.domain"
    )
    access = await db_team_access(conn, [r["team_id"] for r in rows])
    return [
        {
            "domain": r["domain"],
            "team_id": str(r["team_id"]),
            "team_name": r["team_name"],
            "spaces": access.get(r["team_id"], []),
        }
        for r in rows
    ]


async def db_team_access(
    conn: asyncpg.Connection, team_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[dict[str, str]]]:
    """Pour chaque équipe, ses espaces et le profil qu'elle y porte, triés par espace."""
    rows = await conn.fetch(
        "SELECT stp.team_id, s.id AS space_id, s.name AS space_name, p.name AS profile_name "
        "FROM space_team_profiles stp JOIN git_spaces s ON s.id = stp.space_id "
        "JOIN profiles p ON p.id = stp.profile_id WHERE stp.team_id = ANY($1) "
        "ORDER BY lower(s.name)",
        team_ids,
    )
    out: dict[uuid.UUID, list[dict[str, str]]] = {}
    for r in rows:
        out.setdefault(r["team_id"], []).append(
            {"space_id": str(r["space_id"]), "space": r["space_name"], "profile": r["profile_name"]}
        )
    return out


async def db_replace_rules(
    conn: asyncpg.Connection, rules: list[RuleInput], user_id: uuid.UUID
) -> None:
    """Remplace toutes les règles (la page enregistre la liste entière). À appeler dans
    la transaction de l'audit."""
    await conn.execute("DELETE FROM domain_team_rules")
    await conn.executemany(
        "INSERT INTO domain_team_rules (domain, team_id, updated_by) VALUES ($1, $2, $3)",
        [(rule.domain, rule.team_id, user_id) for rule in rules],
    )


async def db_apply_rule(
    conn: asyncpg.Connection, user_id: uuid.UUID, email: str
) -> uuid.UUID | None:
    """Rattache un compte qui vient d'être créé à l'équipe de son domaine. Rend l'équipe,
    ou None quand le domaine n'a pas de règle (compte sans équipe ni espace : décision de
    Gael, « accepté sans espace »). Un rattachement déjà présent est laissé tel quel."""
    team_id = await conn.fetchval(
        "SELECT team_id FROM domain_team_rules WHERE domain = $1", email_domain(email)
    )
    if team_id is None:
        return None
    await conn.execute(
        "INSERT INTO user_teams (user_id, team_id, origin) VALUES ($1, $2, $3) "
        "ON CONFLICT (user_id, team_id) DO NOTHING",
        user_id,
        team_id,
        DOMAIN_ORIGIN,
    )
    log.info("domain_rule_applied", user_id=str(user_id), team_id=str(team_id))
    assert isinstance(team_id, uuid.UUID)
    return team_id
