"""L'accès d'une personne à un MCP supplémentaire (ticket e1c4c9ae).

L'accès est un **secret que la personne peut utiliser** : le sien (un jeton qu'elle a
saisi, ou la connexion OAuth que le serveur a obtenue pour elle), ou un jeton partagé
par l'administrateur. Il est relu et revérifié **à chaque utilisation**, pour la
personne qui agit (`secretstore/access.py`) : secret supprimé ou partage retiré, l'accès
est « absent » dès l'utilisation suivante.

Garde-fous :

- seules les catégories `mcp_token` et `mcp_oauth` partent vers l'adresse d'un MCP —
  jamais un mot de passe de base, un jeton de forge ou un secret d'import ;
- le jeton ne sert qu'aux sessions de la personne et aux vérifications qu'elle lance :
  aucune fonction d'ici ne prend le secret d'un autre ;
- il n'est jamais rendu : ce module ne rend à l'écran qu'un **état**.
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

import asyncpg
import structlog

from ossie_studio.companions.mcp_catalog import (
    ACCESS_CATEGORIES,
    CHECK_OK,
    CHECK_REFUSED,
    CHECK_UNREACHABLE,
    OAUTH_CATEGORY,
    TOKEN_FORM,
    Activation,
    McpServer,
)
from ossie_studio.companions.mcp_client import ToolListing, list_tools
from ossie_studio.crypto import CryptoService, DecryptionFailedError, SecretValue
from ossie_studio.models import Secret
from ossie_studio.secretstore.access import SecretActor, db_usable_secret
from ossie_studio.secretstore.targets import allows, http_target

log = structlog.get_logger(__name__)

# État de l'accès, tel que la page le montre.
OPEN = "open"  # serveur ouvert : aucun accès à brancher
NONE = "none"  # aucun accès branché
MISSING = "missing"  # le secret branché n'est plus utilisable (supprimé, partage retiré)
UNCHECKED = "unchecked"  # branché, pas encore vérifié
OK = "ok"
REFUSED = "refused"
EXPIRED = "expired"
UNREACHABLE = "unreachable"

READY = "ready"
# Connexion OAuth dont le jeton d'accès est échu mais qui porte de quoi le renouveler :
# `mcp_oauth.renew` la renouvelle au moment de s'en servir.
RENEWABLE = "renewable"

# Marge avant l'échéance : un jeton qui échoit dans la minute est déjà tenu pour échu.
EXPIRY_MARGIN = 60


@dataclass(frozen=True)
class OAuthGrant:
    """Ce que le serveur a obtenu pour une personne auprès d'un MCP : la valeur de son
    secret `mcp_oauth`. Lié au MCP (`server_id`), à l'émetteur et à l'application qui
    l'ont délivré — jamais à une adresse : les points d'accès sont redécouverts à chaque
    usage, on ne fait pas confiance à ce qu'un secret de la personne en dirait."""

    server_id: uuid.UUID
    issuer: str
    client_id: str
    access_token: str = field(repr=False)
    refresh_token: str | None = field(default=None, repr=False)
    # Échéance du jeton d'accès (secondes depuis l'époque) ; None : non annoncée.
    expires_at: float | None = None
    scope: str | None = None

    @property
    def expired(self) -> bool:
        return self.expires_at is not None and self.expires_at - EXPIRY_MARGIN <= time.time()

    def dump(self) -> SecretValue:
        return SecretValue(
            json.dumps(
                {
                    "v": 1,
                    "server_id": str(self.server_id),
                    "issuer": self.issuer,
                    "client_id": self.client_id,
                    "access_token": self.access_token,
                    "refresh_token": self.refresh_token,
                    "expires_at": self.expires_at,
                    "scope": self.scope,
                }
            )
        )


def parse_grant(value: SecretValue) -> OAuthGrant | None:
    """La connexion OAuth rangée dans un secret ; None si la valeur n'en est pas une
    (secret vidé ou réécrit). Ne lève pas, ne journalise rien de la valeur."""
    try:
        raw: Any = json.loads(value.reveal())
        if not isinstance(raw, dict) or raw.get("v") != 1:
            return None
        access, refresh, expires = raw["access_token"], raw.get("refresh_token"), raw["expires_at"]
        if not isinstance(access, str) or not TOKEN_FORM.fullmatch(access):
            return None
        if refresh is not None and (
            not isinstance(refresh, str) or not TOKEN_FORM.fullmatch(refresh)
        ):
            return None
        if expires is not None and (
            isinstance(expires, bool) or not isinstance(expires, int | float)
        ):
            return None
        scope = raw.get("scope")
        return OAuthGrant(
            server_id=uuid.UUID(str(raw["server_id"])),
            issuer=str(raw["issuer"]),
            client_id=str(raw["client_id"]),
            access_token=access,
            refresh_token=refresh,
            expires_at=float(expires) if expires is not None else None,
            scope=scope if isinstance(scope, str) else None,
        )
    except (ValueError, KeyError, TypeError):
        return None


@dataclass(frozen=True)
class Access:
    """L'accès de la personne à un MCP, relu maintenant. `state` : `open`, `none`,
    `missing`, `expired`, `renewable`, ou `ready` (un jeton est disponible)."""

    state: str
    # « token » (jeton saisi ou partagé) ou « oauth » (connexion obtenue par le serveur).
    kind: str = ""
    secret: Secret | None = None
    token: SecretValue | None = field(default=None, repr=False)
    grant: OAuthGrant | None = field(default=None, repr=False)

    @property
    def usable(self) -> bool:
        """Le MCP peut être appelé : serveur ouvert, ou jeton disponible."""
        return self.state in (OPEN, READY)


async def resolve_access(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    actor: SecretActor,
    server: McpServer,
    secret_slug: str | None,
) -> Access:
    """L'accès de `actor` à ce MCP. Aucun appel réseau."""
    if secret_slug is None:
        return Access(OPEN if server.open_access else NONE)
    secret = await db_usable_secret(conn, actor, secret_slug)
    if secret is None or secret.category not in ACCESS_CATEGORIES:
        # Inconnu, d'un autre, partage retiré, ou d'une catégorie qui ne part pas vers
        # un MCP : la même réponse, qui ne dit rien du secret.
        return Access(MISSING)
    if not allows(secret, http_target(server.url)):
        # Un jeton partagé ne part que vers ses cibles (faille H4) : l'admin a pu en
        # retirer ce serveur depuis le choix. Sans appel réseau, l'accès se dit absent ;
        # le refus nommé est dans le journal, et un nouveau choix le dira à la personne.
        log.warning(
            "companion_mcp_secret_target_refused",
            server_id=str(server.id),
            secret=secret.slug,
            target=http_target(server.url),
        )
        return Access(MISSING)
    try:
        token = crypto.decrypt(secret.value_encrypted)
    except DecryptionFailedError:
        log.warning("companion_mcp_secret_unreadable", server_id=str(server.id))
        return Access(MISSING)
    if secret.category == OAUTH_CATEGORY:
        return _oauth_access(actor, server, secret, token)
    value = token.reveal().strip()
    if not TOKEN_FORM.fullmatch(value):
        # Vide, ou avec un caractère qui n'a pas sa place dans un en-tête HTTP.
        return Access(MISSING)
    return Access(READY, kind="token", secret=secret, token=SecretValue(value))


def _oauth_access(
    actor: SecretActor, server: McpServer, secret: Secret, value: SecretValue
) -> Access:
    """Une connexion OAuth ne sert qu'à la personne pour qui elle a été obtenue, et
    qu'au MCP pour lequel elle l'a été : jamais partagée, jamais portée sur un autre."""
    grant = parse_grant(value)
    if secret.owner_id != actor.user_id or grant is None or grant.server_id != server.id:
        return Access(MISSING)
    if not grant.expired:
        return Access(
            READY, kind="oauth", secret=secret, token=SecretValue(grant.access_token), grant=grant
        )
    state = RENEWABLE if grant.refresh_token else EXPIRED
    return Access(state, kind="oauth", secret=secret, grant=grant)


def check_status(listing: ToolListing) -> str:
    """Ce qu'une lecture de la liste des outils dit de l'accès."""
    if listing.ok:
        return CHECK_OK
    if listing.outcome == "denied":
        return CHECK_REFUSED
    return CHECK_UNREACHABLE


async def probe(server: McpServer, access: Access, *, max_seconds: float) -> str:
    """Vérifie l'accès auprès du serveur (première page de la liste des outils) ; rend
    le résultat à noter. Ne lève pas."""
    listing = await list_tools(
        server.url, access.token, first_page_only=True, max_seconds=max_seconds
    )
    return check_status(listing)


def view_state(access: Access, activation: Activation) -> str:
    """L'état affiché : celui de l'accès relu, précisé par la dernière vérification."""
    if access.state in (NONE, MISSING, EXPIRED):
        return access.state
    checked = activation.check_status
    if access.state == OPEN:
        # Un serveur dit « ouvert » qui a refusé ou n'a pas répondu : c'est cela qu'il
        # faut montrer.
        return checked if checked in (CHECK_REFUSED, CHECK_UNREACHABLE) else OPEN
    return checked if checked in (OK, REFUSED, EXPIRED, UNREACHABLE) else UNCHECKED


def is_oauth(secret: Secret | None) -> bool:
    return secret is not None and secret.category == OAUTH_CATEGORY
