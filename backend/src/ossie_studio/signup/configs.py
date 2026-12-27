"""Configurations d'inscription (epic 0b93ce3a, ticket 572f1c2e) : le paramétrage.

Gael, 05/12/2026 : « on commence par faire "ajouter" une config d'inscription. spécifier
les noms de domaines qui matchent avec cette config. si pas de nom de domaine c est qu il
n'y a pas de restriction sur la population. puis on précise l'équipe dans laquelle on
place les nouveaux arrivants. si pas dans une équipe alors on applique un profil. »

Règles d'enregistrement (la page enregistre la liste entière) :
- même normalisation de domaine que les anciens « Domaines permis » ;
- un domaine dans une seule configuration, au plus une configuration sans domaine :
  sinon le choix à l'arrivée serait arbitraire ;
- au plus une équipe OU un profil, jamais les deux ; profil non administrateur, équipe
  dont le profil global n'est pas administrateur (ticket ffdb14e7). Ni l'un
  ni l'autre est permis — Gael, 05/12/2026 : « il faut ajouter une assignation
  automatique à une team non obligatoire. s'il n'y en a pas il ne voit rien. »
- la liste ne fait pas naître de comptes plus puissants que son auteur
  (`resolve_own_rights_refusal`, appliquée par `db_replace_configs`).
Le choix d'une configuration à l'arrivée est dans `signup/arrival.py`.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import asyncpg
import structlog

from ossie_studio.models import User
from ossie_studio.profiles.service import is_admin
from ossie_studio.signup.own_rights import OwnRightsError, resolve_given_refusal
from ossie_studio.signup.settings import db_get, normalized_domains

log = structlog.get_logger(__name__)


@dataclass(frozen=True)
class ConfigInput:
    domains: tuple[str, ...]
    team_id: uuid.UUID | None
    profile_id: uuid.UUID | None


class ConfigError(Exception):
    """Refus nommé d'une liste de configurations : `code` (code d'erreur de l'API) et ses
    paramètres de message (la valeur fautive telle que saisie)."""

    def __init__(self, code: str, **params: str) -> None:
        super().__init__(code)
        self.code = code
        self.params = params


def _normalized(config: ConfigInput, seen: set[str]) -> tuple[str, ...]:
    kept: list[str] = []
    for raw in config.domains:
        domains, refused = normalized_domains([raw])
        if refused:
            raise ConfigError("signup_domain_invalid", domain=raw.strip())
        if not domains:
            continue
        if domains[0] in seen:
            raise ConfigError("signup_config_domain_duplicate", domain=domains[0])
        seen.add(domains[0])
        kept.append(domains[0])
    return tuple(kept)


async def resolve_configs(conn: asyncpg.Connection, wanted: list[ConfigInput]) -> list[ConfigInput]:
    """La liste normalisée, ou le premier refus."""
    kept: list[ConfigInput] = []
    seen: set[str] = set()
    without_domain = 0
    for config in wanted:
        if config.team_id is not None and config.profile_id is not None:
            raise ConfigError("signup_config_target_invalid")
        domains = _normalized(config, seen)
        if not domains:
            without_domain += 1
            if without_domain > 1:
                raise ConfigError("signup_config_default_duplicate")
        kept.append(ConfigInput(domains, config.team_id, config.profile_id))
    await _check_targets(conn, kept)
    return kept


async def _check_targets(conn: asyncpg.Connection, configs: list[ConfigInput]) -> None:
    team_ids = [c.team_id for c in configs if c.team_id is not None]
    profile_ids = [c.profile_id for c in configs if c.profile_id is not None]
    teams = {
        r["id"]: r
        for r in await conn.fetch(
            "SELECT t.id, COALESCE(NULLIF(t.label, ''), t.name) AS name, "
            "coalesce(p.is_admin, false) AS is_admin FROM teams t "
            "LEFT JOIN profiles p ON p.id = t.profile_id WHERE t.id = ANY($1)",
            team_ids,
        )
    }
    profiles = {
        r["id"]: r["is_admin"]
        for r in await conn.fetch(
            "SELECT id, is_admin FROM profiles WHERE id = ANY($1)", profile_ids
        )
    }
    for config in configs:
        if config.team_id is not None:
            if config.team_id not in teams:
                raise ConfigError("signup_config_team_unknown", team=str(config.team_id))
            # Ticket ffdb14e7 : le profil global d'une équipe vaut pour tous ses membres
            # (`profiles/service.py`, `_global_capabilities`). Désigner une équipe qui
            # porte le profil Administrateur ferait donc naître des administrateurs, ce
            # que le refus du profil, plus bas, interdit déjà. Le même profil rattaché à
            # un espace (`space_team_profiles`) n'est PAS refusé, volontairement : il ne
            # donne que les capacités de cet espace (cas laissé à la décision de Gael).
            if teams[config.team_id]["is_admin"]:
                raise ConfigError("signup_config_team_admin", team=teams[config.team_id]["name"])
        if config.profile_id is not None:
            if config.profile_id not in profiles:
                raise ConfigError("signup_config_profile_unknown", profile=str(config.profile_id))
            # Comme le « Profil attribué » : une inscription ne fait jamais un administrateur.
            if profiles[config.profile_id]:
                raise ConfigError("signup_config_profile_admin")


async def db_list_configs(conn: asyncpg.Connection) -> list[dict[str, object]]:
    """Les configurations dans l'ordre de la page, avec leurs domaines (triés), le nom de
    l'équipe ou du profil, et les accès que donne l'équipe (« Espace X (Lecteur) »)."""
    rows = await conn.fetch(
        # `team_name` est affiché : libellé de l'équipe (ticket 9b3c392d).
        "SELECT c.id, c.team_id, COALESCE(NULLIF(t.label, ''), t.name) AS team_name, "
        "c.profile_id, p.name AS profile_name, "
        "coalesce(array_agg(d.domain ORDER BY d.domain) FILTER (WHERE d.domain IS NOT NULL), "
        "'{}') AS domains FROM signup_configs c LEFT JOIN teams t ON t.id = c.team_id "
        "LEFT JOIN profiles p ON p.id = c.profile_id "
        "LEFT JOIN signup_config_domains d ON d.config_id = c.id "
        "GROUP BY c.id, t.name, t.label, p.name ORDER BY c.position, c.created_at"
    )
    access = await db_team_access(conn, [r["team_id"] for r in rows if r["team_id"]])
    return [
        {
            "id": str(r["id"]),
            "domains": list(r["domains"]),
            "team_id": str(r["team_id"]) if r["team_id"] else None,
            "team_name": r["team_name"],
            "profile_id": str(r["profile_id"]) if r["profile_id"] else None,
            "profile_name": r["profile_name"],
            "spaces": access.get(r["team_id"], []) if r["team_id"] else [],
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


# --- Ne pas faire naître de comptes plus puissants que soi (`signup/own_rights.py`) --------

# Clé des adresses dont aucune configuration ne nomme le domaine.
OTHER_DOMAINS = ""


@dataclass(frozen=True)
class Received:
    """Ce que reçoit un compte qui naît d'une adresse : l'équipe de sa configuration, et
    son profil personnel (celui de la configuration, sinon un profil de repli)."""

    team_id: uuid.UUID | None
    profile_ids: frozenset[uuid.UUID]


def received_by_domain(
    configs: Sequence[ConfigInput], fallback: frozenset[uuid.UUID]
) -> dict[str, Received]:
    """Ce que reçoit un nouveau compte selon le domaine de son adresse, avec le choix de
    `signup/arrival.py` : la configuration qui nomme le domaine ; sinon (clé
    `OTHER_DOMAINS`) la configuration sans domaine ; sinon, sans aucune configuration,
    aucune contrainte. Un domaine refusé est absent du résultat.

    `fallback` : les profils personnels donnés quand la configuration n'en porte pas
    (`_db_fallback_profiles`)."""

    def given(config: ConfigInput) -> Received:
        profiles = frozenset({config.profile_id}) if config.profile_id is not None else fallback
        return Received(config.team_id, profiles)

    found = {domain: given(config) for config in configs for domain in config.domains}
    default = next((config for config in configs if not config.domains), None)
    if default is not None:
        found[OTHER_DOMAINS] = given(default)
    elif not configs:
        found[OTHER_DOMAINS] = Received(None, fallback)
    return found


def newly_given(
    before: Mapping[str, Received], after: Mapping[str, Received]
) -> tuple[list[uuid.UUID], list[uuid.UUID]]:
    """Les équipes et les profils personnels qu'au moins une adresse reçoit après et ne
    recevait pas avant, parce qu'elle était refusée ou recevait autre chose. Une adresse
    qui devient refusée ne reçoit rien : restreindre ne donne jamais rien à vérifier."""
    teams: dict[uuid.UUID, None] = {}
    profiles: dict[uuid.UUID, None] = {}
    # Un domaine qu'un seul des deux états nomme se compare aux « autres » du second.
    for domain in dict.fromkeys([*after, *before, OTHER_DOMAINS]):
        now = after.get(domain, after.get(OTHER_DOMAINS))
        if now is None:
            continue
        was = before.get(domain, before.get(OTHER_DOMAINS))
        if now.team_id is not None and (was is None or was.team_id != now.team_id):
            teams[now.team_id] = None
        already = was.profile_ids if was is not None else frozenset()
        for profile_id in sorted(now.profile_ids - already, key=str):
            profiles[profile_id] = None
    return list(teams), list(profiles)


async def db_current_configs(conn: asyncpg.Connection) -> list[ConfigInput]:
    """Les configurations en place, dans l'ordre de la page."""
    rows = await conn.fetch(
        "SELECT c.team_id, c.profile_id, "
        "coalesce(array_agg(d.domain ORDER BY d.domain) FILTER (WHERE d.domain IS NOT NULL), "
        "'{}') AS domains FROM signup_configs c "
        "LEFT JOIN signup_config_domains d ON d.config_id = c.id "
        "GROUP BY c.id ORDER BY c.position, c.created_at"
    )
    return [ConfigInput(tuple(r["domains"]), r["team_id"], r["profile_id"]) for r in rows]


async def _db_fallback_profiles(conn: asyncpg.Connection) -> frozenset[uuid.UUID]:
    """Les profils personnels donnés à un compte dont la configuration n'en porte pas : le
    « Profil attribué » à l'inscription (`signup/service.py`), le profil par défaut à la
    première connexion OIDC (`oidc/service.py`). Le « Profil attribué » est retenu même
    inscriptions fermées, comme il est vérifié dès qu'il change : un administrateur qui les
    rouvre ne relit pas ce qui a été élargi entre-temps."""
    assigned = (await db_get(conn)).profile_id
    default = await conn.fetchval("SELECT id FROM profiles WHERE is_default LIMIT 1")
    return frozenset(found for found in (assigned, default) if found is not None)


async def resolve_own_rights_refusal(
    conn: asyncpg.Connection, author: User, configs: Sequence[ConfigInput]
) -> str | None:
    """Pourquoi `author` ne peut pas enregistrer cette liste à la place des configurations
    en place, ou None : elle ferait naître des comptes plus puissants que lui
    (`signup/own_rights.py`). Deux lectures, un même refus :

    - décision de Gael du 11/12/2026 (ticket fe7a46f9) : l'équipe ou le profil de chaque
      configuration **nouvelle ou modifiée** est vérifié. Une configuration posée par un
      administrateur et laissée telle quelle (mêmes domaines, même cible) ne donne rien de
      plus, et n'empêche pas d'enregistrer le reste de la page ;
    - ticket 6f6c2eb4 : ce que reçoit chaque adresse est comparé avant et après
      (`newly_given`). Retirer une configuration peut élargir : sans aucune configuration
      toute adresse est admise, et un domaine privé de la sienne tombe dans la
      configuration sans domaine. Une adresse nouvellement admise reçoit aussi un profil de
      repli, que la liste ne nomme pas.

    L'administrateur n'est pas concerné."""
    if await is_admin(conn, author):
        return None
    before = await db_current_configs(conn)
    known = {(frozenset(c.domains), c.team_id, c.profile_id) for c in before}
    # Des couples (équipe, profil) à vérifier, chacun une fois, dans l'ordre de la liste.
    to_check: dict[tuple[uuid.UUID | None, uuid.UUID | None], None] = {
        (c.team_id, c.profile_id): None
        for c in configs
        if (frozenset(c.domains), c.team_id, c.profile_id) not in known
    }
    fallback = await _db_fallback_profiles(conn)
    teams, profiles = newly_given(
        received_by_domain(before, fallback), received_by_domain(configs, fallback)
    )
    to_check |= {(team_id, None): None for team_id in teams}
    to_check |= {(None, profile_id): None for profile_id in profiles}
    for team_id, profile_id in to_check:
        refusal = await resolve_given_refusal(conn, author, team_id=team_id, profile_id=profile_id)
        if refusal is not None:
            log.warning(
                "signup_config_refused",
                reason=refusal,
                team=str(team_id) if team_id else None,
                profile=str(profile_id) if profile_id else None,
                author=author.email,
            )
            return refusal
    return None


async def db_replace_configs(
    conn: asyncpg.Connection, configs: list[ConfigInput], author: User
) -> None:
    """Remplace toutes les configurations. À appeler dans la transaction de l'audit.

    Lève `OwnRightsError`, sans rien écrire, quand la liste ferait naître des comptes plus
    puissants que `author` (`resolve_own_rights_refusal`)."""
    refusal = await resolve_own_rights_refusal(conn, author, configs)
    if refusal is not None:
        raise OwnRightsError(refusal)
    await conn.execute("DELETE FROM signup_configs")
    for position, config in enumerate(configs):
        config_id = await conn.fetchval(
            "INSERT INTO signup_configs (position, team_id, profile_id, updated_by) "
            "VALUES ($1, $2, $3, $4) RETURNING id",
            position,
            config.team_id,
            config.profile_id,
            author.id,
        )
        await conn.executemany(
            "INSERT INTO signup_config_domains (domain, config_id) VALUES ($1, $2)",
            [(domain, config_id) for domain in config.domains],
        )


async def db_count_configs_for_team(conn: asyncpg.Connection, team_id: uuid.UUID) -> int:
    value = await conn.fetchval("SELECT count(*) FROM signup_configs WHERE team_id = $1", team_id)
    return int(value or 0)


async def db_report_admin_signup_teams(conn: asyncpg.Connection) -> list[dict[str, object]]:
    """Équipes au profil global Administrateur visées par une configuration d'inscription,
    signalées dans le journal (niveau avertissement, une ligne par équipe).

    Décision de Gael, ticket ffdb14e7 : on refuse désormais de donner ce profil à une telle
    équipe (`api/teams.py`, `set_team_profile`), mais les cas déjà en base sont seulement
    signalés au démarrage : ni la configuration ni l'équipe ne sont modifiées, et un compte
    qui arrive par elle naît encore administrateur tant qu'un administrateur n'a pas tranché.
    """
    rows = await conn.fetch(
        "SELECT t.name, count(*) AS configs FROM signup_configs c "
        "JOIN teams t ON t.id = c.team_id JOIN profiles p ON p.id = t.profile_id "
        "WHERE p.is_admin GROUP BY t.name ORDER BY t.name"
    )
    found: list[dict[str, object]] = []
    for row in rows:
        log.warning("signup_config_admin_team", team=row["name"], configs=row["configs"])
        found.append({"team": row["name"], "configs": row["configs"]})
    return found


async def db_count_configs_for_profile(conn: asyncpg.Connection, profile_id: uuid.UUID) -> int:
    value = await conn.fetchval(
        "SELECT count(*) FROM signup_configs WHERE profile_id = $1", profile_id
    )
    return int(value or 0)
