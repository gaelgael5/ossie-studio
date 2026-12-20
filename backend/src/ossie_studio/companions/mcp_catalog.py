"""MCP supplémentaires des compagnons : propositions, catalogue, outils autorisés et
activations (epic « Compagnons — lot 2 », ticket e1c4c9ae).

Gael : « L'admin valide. L'utilisateur pose son lien mais si l'admin ne valide pas ça ne
passe pas. » / « Pour tout le monde. Il valide surtout l'URL et le catalogue. »

Une ligne de `companion_mcp_servers` est une **proposition** (`pending`, puis `refused`)
ou une **entrée du catalogue** (`validated`). Seule une entrée validée est branchée sur
une session, avec les seuls outils que l'administrateur a cochés — par défaut aucun, et
un MCP sans outil coché n'est pas branché.

Décisions tenues ici :

- **deux propositions de la même URL** : une ligne par personne (chacune voit la
  sienne) ; la décision de l'administrateur vaut pour toutes — valider l'une en fait
  l'entrée du catalogue et retire les autres ; en refuser une les refuse toutes, avec le
  même motif ;
- **URL déjà au catalogue** : la proposition est refusée d'emblée, en nommant l'entrée ;
- **MCP retiré du catalogue** : la ligne part, avec ses outils et les activations de
  tous (la base cascade). Les sessions ouvertes ne changent pas ; les suivantes ne le
  voient plus.

Ticket 8ef749fc (Gael, 20/12/2026) : la description et le schéma d'entrée de chaque outil
permis sont **figés** quand l'administrateur l'enregistre, d'après la liste qu'il vient de
lire (`db_record_reads`, puis `db_set_tools`). Un outil que le serveur change ensuite est
**suspendu** (`AllowedTool.suspended`) jusqu'à ce que l'administrateur l'enregistre à
nouveau ; les autres outils du MCP restent branchés.

Rien ici ne touche aux sessions en cours : tout est lu à l'ouverture d'une session
(`mcp_session.py`). Aucun appel réseau non plus (`mcp_client.py`).
"""

from __future__ import annotations

import re
import secrets as random
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import asyncpg

from ossie_studio.companions.mcp_client import TOOL_NAME, RemoteTool
from ossie_studio.companions.mcp_net import url_key

# Bornes de saisie, rendues à l'écran (`limits`).
LABEL_MAX = 80
REASON_MAX = 500
TOKEN_MAX = 4096
# Un jeton part dans un en-tête HTTP : caractères ASCII imprimables seulement, sans
# espace ni retour à la ligne (un jeton qui en contiendrait pourrait forger un en-tête).
TOKEN_FORM = re.compile(r"^[\x21-\x7e]{1,4096}$")
CLIENT_ID_MAX = 300
# Propositions en attente par personne : au-delà, elle attend une décision.
PENDING_MAX = 10
# Outils autorisés par MCP.
TOOLS_MAX = 200

PENDING = "pending"
VALIDATED = "validated"
REFUSED = "refused"

# Nom du MCP d'Ossie-studio dans une session : aucun MCP supplémentaire ne le porte.
RESERVED_SESSION_NAME = "ossie"

# Catégories de secrets acceptées comme accès à un MCP : un jeton envoyé en
# `Authorization: Bearer` (saisi par la personne, ou partagé par l'administrateur), et
# la connexion OAuth obtenue par le serveur pour la personne. Aucune autre catégorie ne
# part vers l'adresse d'un MCP.
TOKEN_CATEGORY = "mcp_token"  # noqa: S105 — nom d'une catégorie, pas un secret
OAUTH_CATEGORY = "mcp_oauth"
ACCESS_CATEGORIES = (TOKEN_CATEGORY, OAUTH_CATEGORY)

# Résultat de la dernière vérification d'un accès.
CHECK_OK = "ok"
CHECK_REFUSED = "refused"
CHECK_EXPIRED = "expired"
CHECK_UNREACHABLE = "unreachable"
CHECK_INVALID = "invalid"

# Modes d'accès d'un MCP du catalogue (ticket 21ea221f) : chacun a sa liste d'outils permis.
INDIVIDUAL = "individual"
GLOBAL = "global"
MODES = (INDIVIDUAL, GLOBAL)
# Le jeton de l'accès global, saisi par l'administrateur. Catégorie à part, VOLONTAIREMENT
# hors de `ACCESS_CATEGORIES` : il ne peut pas être choisi comme accès individuel, même
# par l'administrateur, et partir avec les outils de l'individuel au lieu de ceux du
# global.
GLOBAL_TOKEN_CATEGORY = "mcp_global_token"  # noqa: S105 — nom d'une catégorie

_SERVERS = (
    "SELECT s.*, "
    "COALESCE(NULLIF(btrim(u.display_name), ''), u.email, '') AS proposer_label, "
    "(SELECT count(*) FROM companion_mcp_activations a "
    " WHERE a.server_id = s.id AND a.enabled) AS users, "
    "COALESCE((SELECT jsonb_agg(jsonb_build_object("
    "'name', t.name, 'read_only', t.read_only, "
    # Ce qui en a été figé à la validation (ticket 8ef749fc), et sa suspension.
    "'description', t.description, 'input_schema', t.input_schema, "
    "'fingerprint', t.fingerprint, 'suspended', t.changed_at IS NOT NULL"
    ") ORDER BY t.name) FROM companion_mcp_allowed_tools t "
    " WHERE t.server_id = s.id AND t.mode = 'individual'), '[]'::jsonb) AS tools, "
    "COALESCE((SELECT jsonb_agg(jsonb_build_object("
    "'name', t.name, 'read_only', t.read_only, "
    "'description', t.description, 'input_schema', t.input_schema, "
    "'fingerprint', t.fingerprint, 'suspended', t.changed_at IS NOT NULL"
    ") ORDER BY t.name) FROM companion_mcp_allowed_tools t "
    " WHERE t.server_id = s.id AND t.mode = 'global'), '[]'::jsonb) AS global_tools, "
    "(SELECT g.category FROM secrets g WHERE g.slug = s.global_secret_slug) AS global_category "
    "FROM companion_mcp_servers s LEFT JOIN users u ON u.id = s.proposed_by "
)

# Le catalogue (les seules entrées validées) et ce qu'une personne ($1) en a fait.
_ACTIVATIONS = (
    "SELECT q.*, a.enabled AS choice, a.secret_slug, "
    "COALESCE(a.check_status, '') AS check_status, a.checked_at "
    "FROM (" + _SERVERS + "WHERE s.status = 'validated') q "
    "LEFT JOIN companion_mcp_activations a ON a.server_id = q.id AND a.user_id = $1 "
    "ORDER BY lower(q.label), q.created_at"
)


class AlreadyInCatalogError(Exception):
    """Cette URL est déjà une entrée du catalogue ; `label` la nomme."""

    def __init__(self, label: str) -> None:
        super().__init__(label)
        self.label = label


class AlreadyProposedError(Exception):
    """La personne a déjà proposé cette URL, et sa demande attend."""


class TooManyProposalsError(Exception):
    """La personne a déjà `PENDING_MAX` propositions en attente."""


class NotPendingError(Exception):
    """La ligne n'attend plus de décision."""


@dataclass(frozen=True)
class AllowedTool:
    """Un outil permis. Deux outils sont égaux s'ils ont le même nom et la même case
    « lecture seule » : c'est ce que l'administrateur coche ; le reste vient du serveur."""

    name: str
    read_only: bool
    # Ce qui a été figé à la validation (ticket 8ef749fc) ; None : pas encore figé (outil
    # validé avant la migration 0148, figé à la première lecture de la liste).
    description: str | None = field(default=None, compare=False)
    input_schema: dict[str, Any] | None = field(default=None, compare=False)
    fingerprint: str | None = field(default=None, compare=False)
    # Le serveur a changé l'outil depuis : il n'est plus branché.
    suspended: bool = field(default=False, compare=False)


@dataclass(frozen=True)
class McpServer:
    id: uuid.UUID
    session_name: str
    label: str
    url: str
    url_key: str
    status: str
    refusal_reason: str
    proposed_by: uuid.UUID | None
    proposer_label: str
    proposed_at: datetime
    decided_at: datetime | None
    open_access: bool
    oauth_client_id: str
    oauth_secret_slug: str | None
    has_registration: bool
    # Les outils permis de l'accès individuel (la seule liste d'avant le ticket 21ea221f,
    # d'où son nom inchangé) et ceux de l'accès global.
    tools: tuple[AllowedTool, ...]
    # Personnes qui ont activé ce MCP.
    users: int
    created_at: datetime
    updated_at: datetime
    individual_access: bool = True
    global_access: bool = False
    global_tools: tuple[AllowedTool, ...] = ()
    global_secret_slug: str | None = None
    global_check_status: str = ""
    global_checked_at: datetime | None = None
    # Catégorie du secret de l'accès global (pour dire « jeton » ou « OAuth » à
    # l'administrateur, jamais la valeur) ; None : aucun.
    global_category: str | None = None

    def tools_for(self, mode: str) -> tuple[AllowedTool, ...]:
        return self.global_tools if mode == GLOBAL else self.tools

    @classmethod
    def from_row(cls, row: asyncpg.Record) -> McpServer:
        return cls(
            id=row["id"],
            session_name=row["session_name"],
            label=row["label"],
            url=row["url"],
            url_key=row["url_key"],
            status=row["status"],
            refusal_reason=row["refusal_reason"],
            proposed_by=row["proposed_by"],
            proposer_label=row["proposer_label"],
            proposed_at=row["proposed_at"],
            decided_at=row["decided_at"],
            open_access=row["open_access"],
            oauth_client_id=row["oauth_client_id"],
            oauth_secret_slug=row["oauth_secret_slug"],
            has_registration=row["oauth_registration"] is not None,
            tools=_tools(row["tools"]),
            users=row["users"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            individual_access=row["individual_access"],
            global_access=row["global_access"],
            global_tools=_tools(row["global_tools"]),
            global_secret_slug=row["global_secret_slug"],
            global_check_status=row["global_check_status"],
            global_checked_at=row["global_checked_at"],
            global_category=row["global_category"],
        )


@dataclass(frozen=True)
class Activation:
    """Ce qu'une personne a fait d'un MCP du catalogue."""

    server: McpServer
    # Son interrupteur : allumé, éteint, ou None — jamais choisi.
    choice: bool | None
    secret_slug: str | None
    check_status: str
    checked_at: datetime | None

    @property
    def enabled(self) -> bool:
        """Le MCP est allumé pour la personne. Jamais choisi : allumé s'il offre l'accès
        global (décision 2 du ticket 21ea221f : disponible pour tout le monde sans
        démarche), éteint sinon — en accès individuel seul, il faut l'activer, comme
        avant le ticket."""
        return self.choice if self.choice is not None else self.server.global_access

    @property
    def branched(self) -> bool:
        """La personne a branché son accès individuel : un secret, ou — serveur ouvert,
        qui n'en demande pas — l'activation explicite (comme avant le ticket 21ea221f)."""
        return self.secret_slug is not None or (self.server.open_access and self.choice is True)


def _tools(raw: Any) -> tuple[AllowedTool, ...]:
    return tuple(
        AllowedTool(
            str(t["name"]),
            bool(t["read_only"]),
            description=t.get("description"),
            input_schema=t.get("input_schema"),
            fingerprint=t.get("fingerprint"),
            suspended=bool(t.get("suspended")),
        )
        for t in raw or []
    )


def clean_label(text: str) -> str:
    """Sans espaces en trop : ni autour, ni répétés, ni retour à la ligne."""
    return " ".join(text.replace("\x00", "").split())


def clean_text(text: str) -> str:
    return text.replace("\x00", "").strip()


def new_session_name() -> str:
    """Nom du serveur dans une session : « x » et huit chiffres hexadécimaux tirés au
    hasard. Jamais dérivé du libellé, et jamais « ossie » (sa forme l'exclut)."""
    return f"x{random.token_hex(4)}"


def clean_tools(tools: Sequence[tuple[str, bool]]) -> tuple[AllowedTool, ...] | None:
    """La liste d'outils autorisés, sans doublon ; None si un nom n'est pas acceptable
    ou si la liste est trop longue."""
    cleaned: dict[str, AllowedTool] = {}
    for name, read_only in tools:
        if not TOOL_NAME.fullmatch(name):
            return None
        cleaned[name] = AllowedTool(name, bool(read_only))
    if len(cleaned) > TOOLS_MAX:
        return None
    return tuple(sorted(cleaned.values(), key=lambda t: t.name))


# --- Lecture -------------------------------------------------------------------------------


async def db_get_server(conn: asyncpg.Connection, server_id: uuid.UUID) -> McpServer | None:
    row = await conn.fetchrow(_SERVERS + "WHERE s.id = $1", server_id)
    return McpServer.from_row(row) if row is not None else None


async def db_list_servers(conn: asyncpg.Connection) -> list[McpServer]:
    """Tout, pour le back-office : les demandes en attente d'abord, puis le catalogue,
    puis les refus."""
    rows = await conn.fetch(
        _SERVERS + "ORDER BY CASE s.status WHEN 'pending' THEN 0 WHEN 'validated' THEN 1 "
        "ELSE 2 END, lower(s.label), s.created_at"
    )
    return [McpServer.from_row(row) for row in rows]


async def db_list_proposals(conn: asyncpg.Connection, user_id: uuid.UUID) -> list[McpServer]:
    """Les propositions de la personne qui ne sont pas (ou pas encore) au catalogue."""
    rows = await conn.fetch(
        _SERVERS + "WHERE s.proposed_by = $1 AND s.status <> 'validated' "
        "ORDER BY s.proposed_at DESC",
        user_id,
    )
    return [McpServer.from_row(row) for row in rows]


async def db_list_activations(conn: asyncpg.Connection, user_id: uuid.UUID) -> list[Activation]:
    """Le catalogue (les seules entrées validées), avec ce que la personne en a fait."""
    rows = await conn.fetch(_ACTIVATIONS, user_id)
    return [
        Activation(
            server=McpServer.from_row(row),
            choice=row["choice"],
            secret_slug=row["secret_slug"],
            check_status=row["check_status"],
            checked_at=row["checked_at"],
        )
        for row in rows
    ]


async def db_get_activation(
    conn: asyncpg.Connection, user_id: uuid.UUID, server_id: uuid.UUID
) -> Activation | None:
    """L'entrée du catalogue et ce que la personne en a fait ; None si la ligne n'est
    pas (ou plus) au catalogue."""
    for activation in await db_list_activations(conn, user_id):
        if activation.server.id == server_id:
            return activation
    return None


# --- Propositions et catalogue -------------------------------------------------------------


async def _insert(
    conn: asyncpg.Connection,
    label: str,
    url: str,
    status: str,
    author: uuid.UUID,
) -> uuid.UUID:
    decided = status == VALIDATED
    for _ in range(5):
        try:
            # Point de reprise : un nom de session déjà pris ne doit pas annuler la
            # transaction de l'appelant.
            async with conn.transaction():
                server_id: uuid.UUID = await conn.fetchval(
                    "INSERT INTO companion_mcp_servers "
                    "(session_name, label, url, url_key, status, proposed_by, decided_by, "
                    " decided_at) "
                    "VALUES ($1, $2, $3, $4, $5, $6::uuid, "
                    " CASE WHEN $7::boolean THEN $6::uuid END, "
                    " CASE WHEN $7::boolean THEN now() END) RETURNING id",
                    new_session_name(),
                    label,
                    url,
                    url_key(url),
                    status,
                    author,
                    decided,
                )
            return server_id
        except asyncpg.UniqueViolationError as exc:
            if exc.constraint_name != "companion_mcp_servers_session_name_key":
                raise
    raise RuntimeError("aucun nom de session libre")


async def db_has_pending(conn: asyncpg.Connection, user_id: uuid.UUID, url: str) -> bool:
    """La personne a déjà proposé cette URL, et sa demande attend."""
    found = await conn.fetchval(
        "SELECT 1 FROM companion_mcp_servers "
        "WHERE url_key = $1 AND proposed_by = $2 AND status = 'pending'",
        url_key(url),
        user_id,
    )
    return found is not None


async def db_propose(
    conn: asyncpg.Connection, user_id: uuid.UUID, label: str, url: str
) -> McpServer:
    """Enregistre la proposition d'une personne (`url` déjà passée par `clean_url`)."""
    async with conn.transaction():
        existing = await db_catalog_label(conn, url)
        if existing is not None:
            raise AlreadyInCatalogError(existing)
        pending = await conn.fetchval(
            "SELECT count(*) FROM companion_mcp_servers "
            "WHERE proposed_by = $1 AND status = 'pending'",
            user_id,
        )
        if pending >= PENDING_MAX:
            raise TooManyProposalsError
        try:
            server_id = await _insert(conn, label, url, PENDING, user_id)
        except asyncpg.UniqueViolationError:
            raise AlreadyProposedError from None
    server = await db_get_server(conn, server_id)
    assert server is not None
    return server


async def db_add_validated(
    conn: asyncpg.Connection, admin_id: uuid.UUID, label: str, url: str
) -> tuple[McpServer, int]:
    """Ajout direct au catalogue par l'administrateur. Les propositions de la même URL
    (en attente ou refusées) n'ont plus lieu d'être : elles sont retirées ; rend leur
    nombre avec l'entrée."""
    async with conn.transaction():
        try:
            server_id = await _insert(conn, label, url, VALIDATED, admin_id)
        except asyncpg.UniqueViolationError:
            raise AlreadyInCatalogError(await db_catalog_label(conn, url) or "") from None
        absorbed = await _drop_other_requests(conn, server_id, url_key(url))
    server = await db_get_server(conn, server_id)
    assert server is not None
    return server, absorbed


async def db_catalog_label(conn: asyncpg.Connection, url: str) -> str | None:
    """Le libellé de l'entrée du catalogue qui porte déjà cette URL ; None : aucune."""
    label: str | None = await conn.fetchval(
        "SELECT label FROM companion_mcp_servers WHERE url_key = $1 AND status = 'validated'",
        url_key(url),
    )
    return label


async def _drop_other_requests(conn: asyncpg.Connection, kept: uuid.UUID, key: str) -> int:
    result: str = await conn.execute(
        "DELETE FROM companion_mcp_servers WHERE url_key = $1 AND id <> $2 "
        "AND status <> 'validated'",
        key,
        kept,
    )
    return int(result.split()[-1])


async def db_validate(
    conn: asyncpg.Connection, server_id: uuid.UUID, admin_id: uuid.UUID
) -> tuple[McpServer, int] | None:
    """La proposition devient l'entrée du catalogue ; les autres demandes de la même URL
    sont retirées (leur nombre est rendu). None : ligne inconnue. Lève `NotPendingError`
    si elle n'attend plus de décision, `AlreadyInCatalogError` si l'URL y est déjà."""
    async with conn.transaction():
        row = await conn.fetchrow(
            "SELECT status, url, url_key FROM companion_mcp_servers WHERE id = $1 FOR UPDATE",
            server_id,
        )
        if row is None:
            return None
        if row["status"] != PENDING:
            raise NotPendingError
        try:
            async with conn.transaction():
                await conn.execute(
                    "UPDATE companion_mcp_servers SET status = 'validated', "
                    "refusal_reason = '', decided_by = $2, decided_at = now(), "
                    "updated_at = now() WHERE id = $1",
                    server_id,
                    admin_id,
                )
        except asyncpg.UniqueViolationError:
            raise AlreadyInCatalogError(await db_catalog_label(conn, row["url"]) or "") from None
        absorbed = await _drop_other_requests(conn, server_id, row["url_key"])
    server = await db_get_server(conn, server_id)
    assert server is not None
    return server, absorbed


async def db_refuse(
    conn: asyncpg.Connection, server_id: uuid.UUID, admin_id: uuid.UUID, reason: str
) -> tuple[McpServer, int] | None:
    """Refuse la proposition, et avec elle les autres demandes en attente de la même
    URL (même motif) ; rend la ligne et le nombre des autres. None : ligne inconnue."""
    async with conn.transaction():
        row = await conn.fetchrow(
            "SELECT status, url_key FROM companion_mcp_servers WHERE id = $1 FOR UPDATE",
            server_id,
        )
        if row is None:
            return None
        if row["status"] != PENDING:
            raise NotPendingError
        result: str = await conn.execute(
            "UPDATE companion_mcp_servers SET status = 'refused', refusal_reason = $3, "
            "decided_by = $2, decided_at = now(), updated_at = now() "
            "WHERE url_key = $1 AND status = 'pending'",
            row["url_key"],
            admin_id,
            reason,
        )
    server = await db_get_server(conn, server_id)
    assert server is not None
    return server, int(result.split()[-1]) - 1


async def db_update_server(
    conn: asyncpg.Connection,
    server_id: uuid.UUID,
    *,
    label: str,
    open_access: bool,
    oauth_client_id: str,
    oauth_secret_slug: str | None,
) -> McpServer | None:
    """Les réglages d'une ligne. L'URL ne se modifie pas : une autre adresse est un
    autre serveur, à valider pour lui-même. Changer l'application OAuth oublie
    l'enregistrement automatique obtenu auparavant."""
    result: str = await conn.execute(
        "UPDATE companion_mcp_servers SET label = $2, open_access = $3, "
        "oauth_registration = CASE WHEN oauth_client_id = $4 THEN oauth_registration END, "
        "oauth_client_id = $4, oauth_secret_slug = $5, updated_at = now() WHERE id = $1",
        server_id,
        label,
        open_access,
        oauth_client_id,
        oauth_secret_slug,
    )
    if result == "UPDATE 0":
        return None
    return await db_get_server(conn, server_id)


async def db_set_tools(
    conn: asyncpg.Connection,
    server_id: uuid.UUID,
    tools: Sequence[AllowedTool],
    mode: str = INDIVIDUAL,
) -> McpServer | None:
    """Remplace la liste des outils autorisés d'un mode d'accès (`mode`) d'une entrée du
    catalogue ; l'autre liste n'est pas touchée. None si la ligne n'est pas au
    catalogue."""
    async with conn.transaction():
        found = await conn.fetchval(
            "SELECT 1 FROM companion_mcp_servers WHERE id = $1 AND status = 'validated' FOR UPDATE",
            server_id,
        )
        if found is None:
            return None
        await conn.execute(
            "DELETE FROM companion_mcp_allowed_tools WHERE server_id = $1 AND mode = $2",
            server_id,
            mode,
        )
        # Figé d'après la dernière liste lue par un administrateur (ticket 8ef749fc) : ce
        # qu'il a eu sous les yeux. Un outil absent de cette liste n'est pas figé ici ; il
        # le sera à la première lecture, à l'ouverture d'une session. Enregistrer lève
        # la suspension : c'est la nouvelle validation.
        await conn.executemany(
            "INSERT INTO companion_mcp_allowed_tools "
            "(server_id, mode, name, read_only, description, input_schema, fingerprint) "
            "SELECT $1, $2, $3, $4, r.description, r.input_schema, r.fingerprint "
            "FROM (SELECT 1) one LEFT JOIN companion_mcp_tool_reads r "
            "ON r.server_id = $1 AND r.mode = $2 AND r.name = $3",
            [(server_id, mode, tool.name, tool.read_only) for tool in tools],
        )
        await conn.execute(
            "UPDATE companion_mcp_servers SET updated_at = now() WHERE id = $1", server_id
        )
    return await db_get_server(conn, server_id)


async def db_record_reads(
    conn: asyncpg.Connection, server_id: uuid.UUID, mode: str, tools: Sequence[RemoteTool]
) -> None:
    """La liste qu'un administrateur vient de lire pour ce mode d'accès : c'est elle que
    l'enregistrement des outils figera (ticket 8ef749fc). Remplace la précédente."""
    async with conn.transaction():
        await conn.execute(
            "DELETE FROM companion_mcp_tool_reads WHERE server_id = $1 AND mode = $2",
            server_id,
            mode,
        )
        await conn.executemany(
            "INSERT INTO companion_mcp_tool_reads "
            "(server_id, mode, name, description, input_schema, fingerprint) "
            "VALUES ($1, $2, $3, $4, $5, $6)",
            [
                (
                    server_id,
                    mode,
                    tool.name,
                    tool.description,
                    tool.input_schema,
                    tool.fingerprint,
                )
                for tool in tools
            ],
        )


async def db_read_fingerprints(
    conn: asyncpg.Connection, server_id: uuid.UUID, mode: str
) -> Mapping[str, str]:
    """Les empreintes de la dernière liste lue par un administrateur, par outil."""
    rows = await conn.fetch(
        "SELECT name, fingerprint FROM companion_mcp_tool_reads WHERE server_id = $1 AND mode = $2",
        server_id,
        mode,
    )
    return {row["name"]: row["fingerprint"] for row in rows}


async def db_pin_tool(
    conn: asyncpg.Connection, server_id: uuid.UUID, mode: str, tool: RemoteTool
) -> bool:
    """Fige un outil validé avant la migration 0148 sur ce que le serveur en dit
    maintenant. Faux : il était déjà figé (une autre session l'a fait entre-temps)."""
    result: str = await conn.execute(
        "UPDATE companion_mcp_allowed_tools SET description = $4, input_schema = $5, "
        "fingerprint = $6 WHERE server_id = $1 AND mode = $2 AND name = $3 "
        "AND fingerprint IS NULL",
        server_id,
        mode,
        tool.name,
        tool.description,
        tool.input_schema,
        tool.fingerprint,
    )
    return result == "UPDATE 1"


async def db_suspend_tool(
    conn: asyncpg.Connection, server_id: uuid.UUID, mode: str, name: str
) -> bool:
    """Suspend un outil que le serveur a changé depuis sa validation. Faux : il l'était
    déjà."""
    result: str = await conn.execute(
        "UPDATE companion_mcp_allowed_tools SET changed_at = now() "
        "WHERE server_id = $1 AND mode = $2 AND name = $3 AND changed_at IS NULL",
        server_id,
        mode,
        name,
    )
    return result == "UPDATE 1"


async def db_delete_server(
    conn: asyncpg.Connection, server_id: uuid.UUID
) -> tuple[McpServer, int, int] | None:
    """Retire la ligne (proposition, refus ou entrée du catalogue) ; rend ce qu'elle
    était, le nombre de personnes qui l'avaient activée et celui des connexions OAuth
    supprimées. Les activations partent avec elle (CASCADE)."""
    async with conn.transaction():
        server = await db_get_server(conn, server_id)
        if server is None:
            return None
        users: int = await conn.fetchval(
            "SELECT count(*) FROM companion_mcp_activations WHERE server_id = $1 AND enabled",
            server_id,
        )
        # Les connexions OAuth obtenues pour ce MCP ne servent à rien d'autre : leurs
        # jetons ne restent pas en base après lui. Un jeton saisi, lui, est un secret
        # que la personne a créé : il reste dans « Mes secrets ».
        dropped: str = await conn.execute(
            "DELETE FROM secrets s USING companion_mcp_activations a "
            "WHERE a.server_id = $1 AND a.secret_slug = s.slug "
            "AND s.owner_id = a.user_id AND s.category = $2",
            server_id,
            OAUTH_CATEGORY,
        )
        await conn.execute("DELETE FROM companion_mcp_servers WHERE id = $1", server_id)
        # L'accès global (ticket 21ea221f) a été créé par le serveur pour ce seul MCP : il
        # part avec lui. Seul un secret sans propriétaire de ses catégories peut partir
        # ainsi (après la ligne : la référence l'aurait sinon remis à NULL).
        if server.global_secret_slug is not None:
            await conn.execute(
                "DELETE FROM secrets WHERE slug = $1 AND owner_id IS NULL "
                "AND category = ANY($2::text[])",
                server.global_secret_slug,
                [GLOBAL_TOKEN_CATEGORY, OAUTH_CATEGORY],
            )
    return server, users, int(dropped.split()[-1])


async def db_delete_proposal(
    conn: asyncpg.Connection, user_id: uuid.UUID, server_id: uuid.UUID
) -> bool:
    """La personne retire sa propre proposition (en attente ou refusée). Jamais une
    entrée du catalogue, jamais la proposition d'un autre."""
    result: str = await conn.execute(
        "DELETE FROM companion_mcp_servers WHERE id = $1 AND proposed_by = $2 "
        "AND status <> 'validated'",
        server_id,
        user_id,
    )
    return result != "DELETE 0"


# --- Activations ---------------------------------------------------------------------------


async def db_set_enabled(
    conn: asyncpg.Connection, user_id: uuid.UUID, server_id: uuid.UUID, enabled: bool
) -> bool:
    """Active ou désactive un MCP du catalogue pour la personne ; False si la ligne
    n'est pas au catalogue (une proposition ne s'active pas, même par son auteur)."""
    done = await conn.fetchval(
        "INSERT INTO companion_mcp_activations (user_id, server_id, enabled) "
        "SELECT $1, s.id, $3 FROM companion_mcp_servers s "
        "WHERE s.id = $2 AND s.status = 'validated' "
        "ON CONFLICT (user_id, server_id) DO UPDATE "
        "SET enabled = EXCLUDED.enabled, updated_at = now() RETURNING true",
        user_id,
        server_id,
        enabled,
    )
    return done is True


async def db_set_access(
    conn: asyncpg.Connection, user_id: uuid.UUID, server_id: uuid.UUID, secret_slug: str | None
) -> bool:
    """Branche (ou débranche, `secret_slug` nul) l'accès de la personne à un MCP du
    catalogue. L'accès n'a pas encore été vérifié : son état repart de zéro."""
    done = await conn.fetchval(
        "INSERT INTO companion_mcp_activations (user_id, server_id, secret_slug) "
        "SELECT $1, s.id, $3 FROM companion_mcp_servers s "
        "WHERE s.id = $2 AND s.status = 'validated' "
        "ON CONFLICT (user_id, server_id) DO UPDATE "
        "SET secret_slug = EXCLUDED.secret_slug, check_status = '', checked_at = NULL, "
        "updated_at = now() RETURNING true",
        user_id,
        server_id,
        secret_slug,
    )
    return done is True


async def db_record_check(
    conn: asyncpg.Connection, user_id: uuid.UUID, server_id: uuid.UUID, status: str
) -> None:
    """Note le résultat d'une vérification de l'accès (affiché dans la page)."""
    await conn.execute(
        "UPDATE companion_mcp_activations SET check_status = $3, checked_at = now() "
        "WHERE user_id = $1 AND server_id = $2",
        user_id,
        server_id,
        status,
    )
