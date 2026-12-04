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

from dataclasses import dataclass, field

import asyncpg
import structlog

from ossie_studio.companions.mcp_catalog import (
    CHECK_OK,
    CHECK_REFUSED,
    CHECK_UNREACHABLE,
    OAUTH_CATEGORY,
    TOKEN_CATEGORY,
    TOKEN_FORM,
    Activation,
    McpServer,
)
from ossie_studio.companions.mcp_client import ToolListing, list_tools
from ossie_studio.crypto import CryptoService, DecryptionFailedError, SecretValue
from ossie_studio.models import Secret
from ossie_studio.secretstore.access import SecretActor, db_usable_secret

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


@dataclass(frozen=True)
class Access:
    """L'accès de la personne à un MCP, relu maintenant. `state` : `open`, `none`,
    `missing`, ou `ready` (un jeton est disponible)."""

    state: str
    # « token » (jeton saisi ou partagé) ou « oauth » (connexion obtenue par le serveur).
    kind: str = ""
    secret: Secret | None = None
    token: SecretValue | None = field(default=None, repr=False)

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
    if secret is None or secret.category != TOKEN_CATEGORY:
        # Inconnu, d'un autre, partage retiré, ou d'une catégorie qui ne part pas vers
        # un MCP : la même réponse, qui ne dit rien du secret.
        return Access(MISSING)
    try:
        token = crypto.decrypt(secret.value_encrypted)
    except DecryptionFailedError:
        log.warning("companion_mcp_secret_unreadable", server_id=str(server.id))
        return Access(MISSING)
    value = token.reveal().strip()
    if not TOKEN_FORM.fullmatch(value):
        # Vide, ou avec un caractère qui n'a pas sa place dans un en-tête HTTP.
        return Access(MISSING)
    return Access(READY, kind="token", secret=secret, token=SecretValue(value))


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
    if access.state in (NONE, MISSING):
        return access.state
    checked = activation.check_status
    if access.state == OPEN:
        # Un serveur dit « ouvert » qui a refusé ou n'a pas répondu : c'est cela qu'il
        # faut montrer.
        return checked if checked in (CHECK_REFUSED, CHECK_UNREACHABLE) else OPEN
    return checked if checked in (OK, REFUSED, EXPIRED, UNREACHABLE) else UNCHECKED


def is_oauth(secret: Secret | None) -> bool:
    return secret is not None and secret.category == OAUTH_CATEGORY
