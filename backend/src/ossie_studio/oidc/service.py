from __future__ import annotations

import uuid
from collections.abc import Collection

import asyncpg
import structlog

from ossie_studio.auth.service import db_get_user_by_id
from ossie_studio.models import ROLE_USER, OidcConnector
from ossie_studio.oidc.claims import VerifiedClaims
from ossie_studio.oidc.forms import email_domain
from ossie_studio.oidc.linking import LinkDecision, LinkOutcome, decide_link
from ossie_studio.profiles.service import is_admin
from ossie_studio.signup.arrival import Arrival, db_join_arrival_team, db_resolve_arrival
from ossie_studio.users.emails import db_find_users_by_email, stored_email
from ossie_studio.users.service import db_touch_login, search_key

log = structlog.get_logger(__name__)


class IssuerAlreadyDeclaredError(Exception):
    """Un connecteur existe déjà sur cet issuer."""


class ConnectorSlugTakenError(Exception):
    """Le slug désigne déjà un autre connecteur."""


class EmailDomainTakenError(Exception):
    """Un domaine d'email est déjà rattaché à un autre connecteur (ticket 4cdd787d)."""

    def __init__(self, domain: str, label: str) -> None:
        super().__init__(domain)
        self.domain = domain
        self.label = label


# Verrou transactionnel des domaines des connecteurs : deux enregistrements concurrents
# vérifieraient chacun « domaine libre » puis l'écriraient tous deux.
_DOMAINS_LOCK = "oidc_connector_email_domains"


async def db_list_connectors(conn: asyncpg.Connection) -> list[OidcConnector]:
    rows = await conn.fetch("SELECT * FROM oidc_connectors ORDER BY label")
    return [OidcConnector.from_row(row) for row in rows]


async def db_get_connector(
    conn: asyncpg.Connection, connector_id: uuid.UUID
) -> OidcConnector | None:
    row = await conn.fetchrow("SELECT * FROM oidc_connectors WHERE id = $1", connector_id)
    return OidcConnector.from_row(row) if row is not None else None


async def db_create_connector(
    conn: asyncpg.Connection,
    label: str,
    issuer: str,
    client_id: str,
    client_secret_slug: str,
    scopes: str,
    slug: str | None = None,
) -> OidcConnector:
    try:
        row = await conn.fetchrow(
            "INSERT INTO oidc_connectors (label, issuer, client_id, client_secret_slug, "
            "scopes, slug) VALUES ($1, $2, $3, $4, $5, coalesce($6, gen_random_uuid()::text)) "
            "RETURNING *",
            label,
            issuer,
            client_id,
            client_secret_slug,
            scopes,
            slug,
        )
    except asyncpg.UniqueViolationError as exc:
        if exc.constraint_name == "uq_oidc_connector_slug":
            raise ConnectorSlugTakenError from exc
        raise IssuerAlreadyDeclaredError from exc
    return OidcConnector.from_row(row)


async def db_set_login_routing(
    conn: asyncpg.Connection, connector_id: uuid.UUID, email_domains: list[str], login_prompt: str
) -> None:
    """À appeler dans une transaction (celle de l'audit). Lève `EmailDomainTakenError`.

    Gael, 05/12/2026 : un connecteur avec un domaine « se matche tout seul et se redirige
    tout seul » — ce qui suppose UN connecteur par domaine. L'unicité des éléments d'un
    tableau entre lignes ne s'exprime pas en contrainte SQL : vérifiée ici, sous verrou."""
    await conn.execute("SELECT pg_advisory_xact_lock(hashtext($1))", _DOMAINS_LOCK)
    taken = await conn.fetchrow(
        "SELECT d AS domain, label FROM oidc_connectors, unnest(email_domains) AS d "
        "WHERE d = ANY($1::text[]) AND id <> $2 ORDER BY label, d LIMIT 1",
        email_domains,
        connector_id,
    )
    if taken is not None:
        raise EmailDomainTakenError(taken["domain"], taken["label"])
    await conn.execute(
        "UPDATE oidc_connectors SET email_domains = $2, login_prompt = $3 WHERE id = $1",
        connector_id,
        email_domains,
        login_prompt,
    )


async def db_connectors_for_domain(conn: asyncpg.Connection, domain: str) -> list[OidcConnector]:
    """Connecteurs qui déclarent ce domaine d'email. Un seul depuis le ticket 4cdd787d
    (refus à l'enregistrement) ; des doublons antérieurs restent possibles en base :
    l'écran de connexion les propose alors tous plutôt que d'en choisir un arbitrairement."""
    if not domain:
        return []
    rows = await conn.fetch(
        "SELECT * FROM oidc_connectors WHERE $1 = ANY(email_domains) ORDER BY label", domain
    )
    return [OidcConnector.from_row(row) for row in rows]


async def db_list_unrouted_connectors(conn: asyncpg.Connection) -> list[OidcConnector]:
    """Connecteurs SANS domaine d'email : les seuls de la liste de l'écran de connexion.
    Gael, 05/12/2026 : « un connecteur avec un domaine ne s'affiche jamais dans la liste
    des sso de connexion, il se matche tout seul et se redirige tout seul »."""
    rows = await conn.fetch(
        "SELECT * FROM oidc_connectors WHERE cardinality(email_domains) = 0 ORDER BY label"
    )
    return [OidcConnector.from_row(row) for row in rows]


async def db_delete_connector(conn: asyncpg.Connection, connector_id: uuid.UUID) -> None:
    await conn.execute("DELETE FROM oidc_connectors WHERE id = $1", connector_id)


async def db_count_identities_for_issuer(conn: asyncpg.Connection, issuer: str) -> int:
    value = await conn.fetchval("SELECT count(*) FROM user_identities WHERE issuer = $1", issuer)
    return int(value)


async def db_get_identity_user_id(
    conn: asyncpg.Connection, issuer: str, subject: str
) -> uuid.UUID | None:
    user_id: uuid.UUID | None = await conn.fetchval(
        "SELECT user_id FROM user_identities WHERE issuer = $1 AND subject = $2",
        issuer,
        subject,
    )
    return user_id


async def db_email_taken(conn: asyncpg.Connection, email: str) -> bool:
    """Un compte porte-t-il déjà cette adresse (sans tenir compte de la casse) ?"""
    found = await conn.fetchval("SELECT 1 FROM users WHERE lower(email) = lower($1) LIMIT 1", email)
    return found is not None


async def db_find_user_ids_by_email(conn: asyncpg.Connection, email: str) -> list[uuid.UUID]:
    """Comptes que désigne l'adresse vérifiée, quelle que soit sa casse (ticket 75931cee) :
    un fournisseur qui émet « Jean.Dupont@… » retrouve le compte « jean.dupont@… » au lieu
    d'en créer un second. Plusieurs comptes (doublons à la casse près, sans saisie exacte)
    → `decide_link` refuse de choisir (AMBIGUOUS_EMAIL)."""
    return [row["id"] for row in await db_find_users_by_email(conn, email)]


async def resolve_federated_login(
    conn: asyncpg.Connection,
    issuer: str,
    claims: VerifiedClaims,
    *,
    email_domains: Collection[str] = (),
    after_conflict: bool = False,
) -> LinkDecision:
    """Rattache une identité fédérée à un compte et applique l'effet de bord.

    Pour LINKED_EXISTING et CREATED_NEW, `user_id` pointe le compte connecté,
    le couple (issuer, sub) étant désormais épinglé.

    `email_domains` : les domaines d'email que le connecteur déclare (« Connexion par
    domaine »), ceux sur lesquels ce fournisseur fait autorité. Seul un domaine déclaré
    permet au pont email d'atteindre un compte administrateur (`_bridge_to_admin_refused`).
    """
    pinned_user_id = await db_get_identity_user_id(conn, issuer, claims.subject)
    matched = (
        await db_find_user_ids_by_email(conn, claims.email)
        if claims.email and claims.email_verified
        else []
    )
    taken = (
        await db_email_taken(conn, claims.email)
        if pinned_user_id is None and claims.email and not claims.email_verified
        else True
    )
    decision = decide_link(pinned_user_id, matched, claims, email_taken=taken)

    if decision.outcome is LinkOutcome.LINKED_EXISTING and pinned_user_id is None:
        assert decision.user_id is not None
        if await _bridge_to_admin_refused(conn, decision.user_id, claims, email_domains):
            log.warning("oidc_admin_bridge_refused", issuer=issuer, user_id=str(decision.user_id))
            return LinkDecision(LinkOutcome.REFUSED_ADMIN_BRIDGE)
        await _db_pin_identity(conn, decision.user_id, issuer, claims.subject)
    elif decision.outcome is LinkOutcome.CREATED_NEW:
        assert claims.email is not None
        # Configurations d'inscription (ticket 572f1c2e) : la même décision que pour
        # l'inscription ; une adresse non vérifiée ne matche jamais un domaine.
        arrival = await db_resolve_arrival(conn, claims.email, verified=claims.email_verified)
        if arrival is None:
            log.info("oidc_arrival_refused", issuer=issuer, verified=claims.email_verified)
            refused = (
                LinkOutcome.REFUSED_ARRIVAL
                if claims.email_verified
                else LinkOutcome.REFUSED_UNVERIFIED
            )
            return LinkDecision(refused)
        try:
            new_id = await _db_provision_user(conn, issuer, claims, arrival)
        except asyncpg.UniqueViolationError:
            # La base a tranché (ticket 75931cee) : un compte porte déjà cette adresse à la
            # casse près, ou cette identité — né entre la lecture ci-dessus et l'écriture.
            # On relit une fois : la réponse est celle d'une adresse déjà prise
            # (rattachement, ou refus si elle n'est pas vérifiée), jamais une erreur 500.
            if after_conflict:
                raise
            log.info("oidc_provision_conflict_retried", issuer=issuer)
            return await resolve_federated_login(
                conn, issuer, claims, email_domains=email_domains, after_conflict=True
            )
        await db_touch_login(conn, new_id)
        return LinkDecision(LinkOutcome.CREATED_NEW, new_id)
    if decision.outcome is LinkOutcome.LINKED_EXISTING and decision.user_id is not None:
        await db_touch_login(conn, decision.user_id)
        await _db_refresh_display_name(conn, decision.user_id, claims)
    return decision


async def _bridge_to_admin_refused(
    conn: asyncpg.Connection,
    user_id: uuid.UUID,
    claims: VerifiedClaims,
    email_domains: Collection[str],
) -> bool:
    """Le pont email doit-il renoncer à ce compte ?

    Le pont fait confiance au fournisseur sur l'adresse « vérifiée » qu'il affirme. Pour un
    compte administrateur (profil personnel ou d'équipe), cette confiance donnerait
    l'installation entière à quiconque contrôle un fournisseur déclaré, ou y fait affirmer
    une adresse : elle n'est accordée que si le connecteur déclare le domaine de l'adresse
    (« Connexion par domaine »), réglage que seul un administrateur pose. Sans lui, le compte
    administrateur se connecte par son mot de passe. Les comptes ordinaires gardent le pont
    tel quel. Une identité déjà épinglée (issuer, sub) ne passe pas par ici."""
    if email_domain(claims.email or "") in email_domains:
        return False
    user = await db_get_user_by_id(conn, user_id)
    return user is not None and await is_admin(conn, user)


async def _db_refresh_display_name(
    conn: asyncpg.Connection, user_id: uuid.UUID, claims: VerifiedClaims
) -> None:
    """Le nom affiché suit l'annuaire à chaque connexion : c'est lui qui signe
    les commits publiés. Un claim absent ne l'efface pas."""
    name = (claims.name or "").strip()
    if not name:
        return
    await conn.execute(
        "UPDATE users SET display_name = $2, search_key = $3 "
        "WHERE id = $1 AND display_name IS DISTINCT FROM $2",
        user_id,
        name,
        search_key(name, claims.email or ""),
    )


async def _db_pin_identity(
    conn: asyncpg.Connection, user_id: uuid.UUID, issuer: str, subject: str
) -> None:
    await conn.execute(
        "INSERT INTO user_identities (user_id, issuer, subject) VALUES ($1, $2, $3)",
        user_id,
        issuer,
        subject,
    )
    log.info("oidc_identity_pinned", user_id=str(user_id), issuer=issuer)


async def _db_provision_user(
    conn: asyncpg.Connection, issuer: str, claims: VerifiedClaims, arrival: Arrival
) -> uuid.UUID:
    assert claims.email is not None
    async with conn.transaction():
        # Un compte créé à la première connexion reçoit le profil de sa configuration
        # d'inscription si elle en donne un, sinon le profil par défaut (« Sans accès » à
        # l'installation). Le rattachement d'un compte existant garde son profil (il ne
        # passe pas par ici). Le nom d'affichage vient des claims OIDC (s'il y en a un).
        display_name = (claims.name or "").strip()
        user_id = await conn.fetchval(
            "INSERT INTO users (email, password_hash, role, profile_id, display_name, search_key) "
            "VALUES ($1, NULL, $2, coalesce($5, (SELECT id FROM profiles WHERE is_default)), "
            "$3, $4) RETURNING id",
            # En minuscules (ticket 75931cee) : l'adresse du fournisseur telle quelle ne vaut
            # que pour la comparaison, jamais pour le compte créé.
            stored_email(claims.email),
            ROLE_USER,
            display_name,
            search_key(display_name, claims.email),
            arrival.profile_id,
        )
        await conn.execute(
            "INSERT INTO user_identities (user_id, issuer, subject) VALUES ($1, $2, $3)",
            user_id,
            issuer,
            claims.subject,
        )
        # Équipe de la configuration d'inscription (tickets 161e83c7, 572f1c2e) : la même
        # définition que pour l'inscription, dans la transaction de la création. La garde
        # « adresse non vérifiée → jamais une configuration à domaine » est dans
        # `db_resolve_arrival`. Origine `domain` : la synchro des groupes OIDC
        # (`teams.service`) ne retire que l'origine `oidc`, jamais ce rattachement.
        await db_join_arrival_team(conn, user_id, arrival)
    log.info("oidc_user_provisioned", user_id=str(user_id), issuer=issuer)
    assert isinstance(user_id, uuid.UUID)
    return user_id
