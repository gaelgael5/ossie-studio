"""MCP supplémentaires des compagnons (epic « Compagnons — lot 2 », ticket e1c4c9ae).

Deux jeux de routes :

- `/api/admin/companion-mcp` — le back-office : voir les propositions, les valider ou
  les refuser (avec un motif), ajouter une entrée directement, lire la liste des outils
  d'un serveur, cocher ceux qui sont autorisés (aucun par défaut) et marquer « lecture
  seule » ceux qui partent sans confirmation, retirer une entrée. Lecture :
  `companions:read` ; le reste : `companions:write`.
- `/api/me/companion-mcp` — chacun pour soi : proposer une URL, voir ses propositions,
  activer ou désactiver un MCP du catalogue, y brancher son accès. Ces routes ne
  prennent **jamais** d'identifiant d'utilisateur : elles n'agissent que pour l'appelant.

S'y ajoute le retour du parcours OAuth (« Se connecter »), à une adresse fixe :
`/api/companion-mcp/oauth/callback` (`mcp_oauth.py`).

Aucune route ne rend un jeton : on ne rend que l'**état** d'un accès. Aucune ne touche
une session en cours : tout se lit à l'ouverture d'une session (`mcp_session.py`).

Chaque changement du catalogue est une ligne du journal d'audit (jamais une valeur de
secret : le journal les refuse).
"""

from __future__ import annotations

import secrets as random
import uuid
from typing import Annotated, Any, Literal
from urllib.parse import urlencode

import asyncpg
import structlog
from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, ConfigDict

from ossie_studio.api.common import CompanionsRead, CompanionsWrite, CurrentUser
from ossie_studio.api.companion_mcp_global import global_router, verify_global
from ossie_studio.audit.service import CREATED, DELETED, UPDATED, audited
from ossie_studio.companions.mcp_access import (
    RENEWABLE,
    Access,
    check_status,
    resolve_access,
    view_state,
)
from ossie_studio.companions.mcp_catalog import (
    CLIENT_ID_MAX,
    GLOBAL,
    INDIVIDUAL,
    LABEL_MAX,
    OAUTH_CATEGORY,
    PENDING_MAX,
    REASON_MAX,
    TOKEN_CATEGORY,
    TOKEN_FORM,
    TOKEN_MAX,
    TOOLS_MAX,
    VALIDATED,
    Activation,
    AlreadyInCatalogError,
    AlreadyProposedError,
    McpServer,
    NotPendingError,
    TooManyProposalsError,
    clean_label,
    clean_text,
    clean_tools,
    db_add_validated,
    db_catalog_label,
    db_delete_proposal,
    db_delete_server,
    db_get_activation,
    db_get_server,
    db_has_pending,
    db_list_activations,
    db_list_proposals,
    db_list_servers,
    db_propose,
    db_read_fingerprints,
    db_record_check,
    db_record_reads,
    db_refuse,
    db_set_access,
    db_set_enabled,
    db_set_tools,
    db_update_server,
    db_validate,
)
from ossie_studio.companions.mcp_client import OPERATION_TIMEOUT, ToolListing, list_tools
from ossie_studio.companions.mcp_global import (
    admin_kind,
    admin_state,
    person_state,
    resolve_global_access,
)
from ossie_studio.companions.mcp_net import URL_MAX, McpUrlError, clean_url, host_of
from ossie_studio.companions.mcp_oauth import (
    CALLBACK_PATH,
    CLIENT_ID_FORM,
    CLIENT_SECRET_CATEGORY,
    RETURN_ADMIN,
    RETURN_PERSONALIZATION,
    OAuthError,
    checked_access,
    renew,
    using,
)
from ossie_studio.companions.mcp_oauth import finish as oauth_finish
from ossie_studio.companions.mcp_oauth import start as oauth_begin
from ossie_studio.crypto import CryptoService, SecretValue
from ossie_studio.deps import ConnDep, get_crypto
from ossie_studio.errors import ApiError
from ossie_studio.mcp_surface.guard import public_base
from ossie_studio.models import User
from ossie_studio.profiles.service import load_capabilities
from ossie_studio.secretstore.access import (
    db_application_choices,
    db_application_secret,
    db_list_selectable_secrets,
    db_usable_secret,
    secret_actor,
)
from ossie_studio.secretstore.service import (
    SecretSlugTakenError,
    db_create_secret,
    db_delete_secret,
    db_get_owned_secret,
    db_replace_secret_value,
)

log = structlog.get_logger(__name__)

admin_router = APIRouter(prefix="/api/admin/companion-mcp", tags=["companions"])
me_router = APIRouter(prefix="/api/me/companion-mcp", tags=["companions"])
router = APIRouter()

CryptoDep = Annotated[CryptoService, Depends(get_crypto)]

AUDIT_TYPE = "companion_mcp"

LIMITS = {
    "label": LABEL_MAX,
    "url": URL_MAX,
    "reason": REASON_MAX,
    "token": TOKEN_MAX,
    "proposals": PENDING_MAX,
    "tools": TOOLS_MAX,
    "client_id": CLIENT_ID_MAX,
}

# Où le retour du parcours OAuth ramène la personne : deux pages connues, jamais une
# adresse libre.
_RETURN_PAGES = {
    RETURN_PERSONALIZATION: "/companion-personalization",
    RETURN_ADMIN: "/compagnons",
}

# Ce que la sonde d'une adresse a montré → le refus rendu à l'écran.
_PROBE_REFUSALS = {
    "blocked": "companion_mcp_url_private",
    "unreachable": "companion_mcp_unreachable",
    "redirect": "companion_mcp_redirect",
    "too_large": "companion_mcp_not_mcp",
    "not_mcp": "companion_mcp_not_mcp",
}


class ServerBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Rien d'autre qu'un libellé et une URL : ni type de transport, ni commande. Un MCP
    # local n'a pas de forme ici (tout autre champ est refusé).
    label: str = ""
    url: str = ""


class SettingsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str = ""
    open_access: bool = False
    # L'application OAuth enregistrée chez l'éditeur du MCP, quand il n'accepte pas
    # l'enregistrement automatique : son identifiant, et le slug du secret de
    # l'administrateur qui porte son secret (jamais le secret lui-même). Absents :
    # inchangés ; vides : retirés.
    oauth_client_id: str | None = None
    oauth_secret_slug: str | None = None


class OAuthStartBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # La page où revenir après s'être identifié chez l'éditeur.
    return_to: Literal["personalization", "admin"] = "personalization"


class DecisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["validate", "refuse"]
    reason: str = ""


class ToolChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    read_only: bool = False


class ToolsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tools: list[ToolChoice] = []
    # La liste de quel mode d'accès (ticket 21ea221f) ; absent : l'individuel, la seule
    # liste d'avant, pour que les appels d'avant gardent leur sens.
    mode: Literal["individual", "global"] = "individual"


class ActivationBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool


class AccessBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    secret_slug: str


class TokenBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = ""


# --- Aides ---------------------------------------------------------------------------------


def _not_found() -> ApiError:
    return ApiError("companion_mcp_not_found", status_code=404)


def _label(raw: str) -> str:
    label = clean_label(raw)
    if not label:
        raise ApiError("companion_mcp_label_required", status_code=400)
    if len(label) > LABEL_MAX:
        raise ApiError("companion_mcp_label_too_long", status_code=400, max=LABEL_MAX)
    return label


def _url(raw: str) -> str:
    try:
        return clean_url(raw)
    except McpUrlError as exc:
        raise ApiError(exc.code, status_code=400, max=URL_MAX) from None


def _refuse_probe(listing: ToolListing) -> ApiError:
    return ApiError(_PROBE_REFUSALS.get(listing.outcome, "companion_mcp_not_mcp"), status_code=400)


async def _require_reachable(url: str) -> None:
    """L'adresse doit répondre comme un MCP **maintenant** : soit elle donne sa liste
    d'outils, soit elle demande un accès (cas le plus courant). Tout le reste — adresse
    interne, injoignable, redirection, page qui n'est pas un MCP — est refusé avec un
    message. L'appel part sans aucun accès."""
    listing = await list_tools(url, None, first_page_only=True)
    if listing.outcome not in ("ok", "denied"):
        raise _refuse_probe(listing)


async def _in_catalog(conn: asyncpg.Connection, url: str) -> None:
    existing = await db_catalog_label(conn, url)
    if existing is not None:
        raise ApiError("companion_mcp_already_in_catalog", status_code=409, label=existing)


def _tools_payload(server: McpServer, mode: str = INDIVIDUAL) -> list[dict[str, Any]]:
    # `suspended` (ticket 8ef749fc) : le serveur a changé l'outil depuis sa validation ;
    # il n'est plus branché tant que l'administrateur ne l'a pas enregistré à nouveau.
    return [
        {"name": tool.name, "read_only": tool.read_only, "suspended": tool.suspended}
        for tool in server.tools_for(mode)
    ]


def _server_payload(server: McpServer) -> dict[str, Any]:
    """Une ligne, pour le back-office."""
    return {
        "id": str(server.id),
        "label": server.label,
        "url": server.url,
        "status": server.status,
        "refusal_reason": server.refusal_reason,
        "proposed_by": server.proposer_label,
        "proposed_at": server.proposed_at.isoformat(),
        "decided_at": server.decided_at.isoformat() if server.decided_at else None,
        "open_access": server.open_access,
        # L'application OAuth réglée par l'administrateur : son identifiant et le slug
        # de son secret ; `oauth_registered` : un enregistrement automatique existe.
        "oauth_client_id": server.oauth_client_id,
        "oauth_secret_slug": server.oauth_secret_slug,
        "oauth_registered": server.has_registration,
        "tools": _tools_payload(server),
        # Modes d'accès (ticket 21ea221f), les outils permis de l'accès global, et l'état
        # de cet accès : son genre et sa dernière vérification, jamais le secret ni son
        # nom dans le coffre.
        "individual_access": server.individual_access,
        "global_access": server.global_access,
        "global_tools": _tools_payload(server, GLOBAL),
        "global": {
            "kind": admin_kind(server),
            "state": admin_state(server),
            "checked_at": (
                server.global_checked_at.isoformat() if server.global_checked_at else None
            ),
        },
        # Personnes qui ont activé ce MCP : affiché avant de le retirer.
        "users": server.users,
        # Son nom dans les sessions et les journaux (jamais le libellé libre).
        "session_name": server.session_name,
    }


def _proposal_payload(server: McpServer) -> dict[str, Any]:
    """Une proposition, pour son auteur."""
    return {
        "id": str(server.id),
        "label": server.label,
        "url": server.url,
        "status": server.status,
        "refusal_reason": server.refusal_reason,
        "proposed_at": server.proposed_at.isoformat(),
    }


def _entry_payload(activation: Activation, access: Access) -> dict[str, Any]:
    """Une entrée du catalogue, pour la personne : ce qu'elle en a fait, et l'**état** de
    son accès — jamais le jeton."""
    server = activation.server
    secret = access.secret
    return {
        "id": str(server.id),
        "label": server.label,
        "url": server.url,
        "tools": _tools_payload(server),
        "open": server.open_access,
        # Allumé pour la personne : son choix, ou — jamais choisi — l'accès global.
        "enabled": activation.enabled,
        # Ticket 21ea221f : ce que la personne peut faire et ce qu'elle aura, jamais les
        # réglages de l'administrateur ni rien du secret de l'accès global.
        "individual": server.individual_access,
        "global": (
            {"state": person_state(server), "tools": _tools_payload(server, GLOBAL)}
            if server.global_access
            else None
        ),
        "uses": _uses(activation, access),
        "access": {
            "state": view_state(access, activation),
            "kind": access.kind,
            "secret": (
                {"slug": secret.slug, "label": secret.label, "mine": secret.owner_id is not None}
                if secret is not None
                else None
            ),
            "checked_at": activation.checked_at.isoformat() if activation.checked_at else None,
        },
    }


def _uses(activation: Activation, access: Access) -> str | None:
    """L'accès que la prochaine session essaiera d'abord : l'individuel s'il est branché
    et n'a pas été refusé, sinon le global (décision 4 du ticket 21ea221f)."""
    server = activation.server
    if not activation.enabled:
        return None
    individual = server.individual_access and activation.branched
    if individual and view_state(access, activation) in ("ok", "unchecked", "open"):
        return INDIVIDUAL
    if server.global_access:
        return GLOBAL
    return INDIVIDUAL if individual else None


async def _mine(conn: asyncpg.Connection, crypto: CryptoService, user: User) -> dict[str, Any]:
    """Tout ce que la section de la page de personnalisation montre à la personne."""
    actor = await secret_actor(conn, user)
    entries = []
    for activation in await db_list_activations(conn, user.id):
        access = await resolve_access(
            conn, crypto, actor, activation.server, activation.secret_slug
        )
        entries.append(_entry_payload(activation, access))
    choices = await db_list_selectable_secrets(conn, actor, TOKEN_CATEGORY, personal=True)
    return {
        "catalog": entries,
        "proposals": [_proposal_payload(p) for p in await db_list_proposals(conn, user.id)],
        # Les jetons que la personne peut brancher : les siens et ceux que
        # l'administrateur partage. Slug et libellé, jamais de valeur.
        "secrets": [
            {"slug": s.slug, "label": s.label, "mine": s.owner_id is not None} for s in choices
        ],
        "limits": LIMITS,
    }


async def _entry(conn: asyncpg.Connection, user: User, server_id: uuid.UUID) -> Activation:
    """L'entrée du catalogue visée ; une proposition (même la sienne) ou une ligne
    inconnue répondent pareil : introuvable."""
    activation = await db_get_activation(conn, user.id, server_id)
    if activation is None:
        raise _not_found()
    return activation


async def _individual_entry(
    conn: asyncpg.Connection, user: User, server_id: uuid.UUID
) -> Activation:
    """L'entrée du catalogue, quand on veut y brancher un accès individuel : refusé si
    l'administrateur n'a coché que l'accès global (ticket 21ea221f). Débrancher, lui,
    reste toujours possible."""
    activation = await _entry(conn, user, server_id)
    if not activation.server.individual_access:
        raise ApiError("companion_mcp_individual_not_allowed", status_code=409)
    return activation


async def _verify(
    conn: asyncpg.Connection, crypto: CryptoService, user: User, server_id: uuid.UUID
) -> None:
    """Vérifie l'accès de la personne auprès du serveur et note le résultat. Sans accès
    utilisable, rien n'est appelé : l'état « absent » se lit sur le secret lui-même.
    Une connexion OAuth échue est renouvelée d'abord."""
    activation = await _entry(conn, user, server_id)
    access = await resolve_access(
        conn, crypto, await secret_actor(conn, user), activation.server, activation.secret_slug
    )
    _, status = await checked_access(
        using(conn), crypto, user.id, activation.server, access, max_seconds=OPERATION_TIMEOUT
    )
    if not status:
        return
    await db_record_check(conn, user.id, server_id, status)
    log.info("companion_mcp_access_checked", server=activation.server.session_name, status=status)


def _callback_url(request: Request) -> str:
    """L'adresse de retour du parcours OAuth : fixe, la même pour tous les MCP. C'est
    elle que l'administrateur déclare chez l'éditeur."""
    return f"{public_base(request)}{CALLBACK_PATH}"


def _back(return_to: str | None, **params: str) -> RedirectResponse:
    page = _RETURN_PAGES.get(return_to or "", _RETURN_PAGES[RETURN_PERSONALIZATION])
    return RedirectResponse(f"{page}?{urlencode(params)}", status_code=303)


async def _drop_connection(conn: asyncpg.Connection, user: User, slug: str | None) -> None:
    """Supprime la connexion OAuth que la personne vient de débrancher ou de remplacer :
    ce secret, créé par le serveur pour un seul MCP, ne sert à rien d'autre. Un jeton
    saisi, lui, reste dans « Mes secrets »."""
    if slug is None:
        return
    owned = await db_get_owned_secret(conn, slug, user.id)
    if owned is None or owned.category != OAUTH_CATEGORY:
        return
    detail = {"category": OAUTH_CATEGORY, "personal": True}
    async with audited(conn, user, DELETED, "secret", owned.slug, owned.label, detail):
        await db_delete_secret(conn, owned.slug, user.id)


# --- Back-office ---------------------------------------------------------------------------


@admin_router.get("")
async def list_servers(conn: ConnDep, request: Request, user: CompanionsRead) -> dict[str, Any]:
    servers = await db_list_servers(conn)
    return {
        "servers": [_server_payload(server) for server in servers],
        "limits": LIMITS,
        # L'adresse de retour à déclarer chez l'éditeur quand on y enregistre une
        # application OAuth.
        "callback_url": _callback_url(request),
        # Les secrets de l'administrateur qui peuvent porter le secret d'une telle
        # application : slug et libellé, jamais de valeur.
        "oauth_secrets": await db_application_choices(
            conn, user, CLIENT_SECRET_CATEGORY, saved=[s.oauth_secret_slug for s in servers]
        ),
    }


@admin_router.post("", status_code=201)
async def add_server(body: ServerBody, conn: ConnDep, user: CompanionsWrite) -> dict[str, Any]:
    """Ajout direct au catalogue : l'entrée est validée d'emblée, sans outil autorisé."""
    label, url = _label(body.label), _url(body.url)
    await _in_catalog(conn, url)
    await _require_reachable(url)
    try:
        async with audited(conn, user, CREATED, AUDIT_TYPE) as entry:
            server, absorbed = await db_add_validated(conn, user.id, label, url)
            entry.target(server.id, server.label)
            entry.detail = {"url": server.url, "status": VALIDATED, "absorbed": absorbed}
    except AlreadyInCatalogError as exc:
        raise ApiError(
            "companion_mcp_already_in_catalog", status_code=409, label=exc.label
        ) from None
    log.info("companion_mcp_added", server=server.session_name, host=host_of(url))
    return _server_payload(server)


@admin_router.put("/{server_id}")
async def update_server(
    server_id: uuid.UUID, body: SettingsBody, conn: ConnDep, user: CompanionsWrite
) -> dict[str, Any]:
    label = _label(body.label)
    before = await db_get_server(conn, server_id)
    if before is None:
        raise _not_found()
    client_id = (
        before.oauth_client_id if body.oauth_client_id is None else body.oauth_client_id.strip()
    )
    secret_slug = (
        before.oauth_secret_slug
        if body.oauth_secret_slug is None
        else body.oauth_secret_slug.strip() or None
    )
    if client_id and not CLIENT_ID_FORM.fullmatch(client_id):
        raise ApiError("companion_mcp_oauth_client_invalid", status_code=400, max=CLIENT_ID_MAX)
    if secret_slug is not None:
        if not client_id:
            # Un secret d'application sans identifiant d'application ne veut rien dire.
            raise ApiError("companion_mcp_oauth_client_invalid", status_code=400, max=CLIENT_ID_MAX)
        # Un secret de l'administrateur, de la catégorie des applications OAuth : jamais
        # le secret d'une personne, jamais un autre genre de secret.
        secret = await db_application_secret(
            conn, user, secret_slug, saved=before.oauth_secret_slug
        )
        if secret is None or secret.category != CLIENT_SECRET_CATEGORY:
            raise ApiError("companion_mcp_secret_unavailable", status_code=400)
    changed = [
        name
        for name, old, new in (
            ("label", before.label, label),
            ("open_access", before.open_access, body.open_access),
            ("oauth_client_id", before.oauth_client_id, client_id),
            ("oauth_secret_slug", before.oauth_secret_slug, secret_slug),
        )
        if old != new
    ]
    if not changed:
        return _server_payload(before)
    detail: dict[str, Any] = {"changed": changed}
    if "label" in changed:
        detail["previous_label"] = before.label
    async with audited(conn, user, UPDATED, AUDIT_TYPE, server_id, label, detail):
        server = await db_update_server(
            conn,
            server_id,
            label=label,
            open_access=body.open_access,
            oauth_client_id=client_id,
            oauth_secret_slug=secret_slug,
        )
        if server is None:  # retiré entre la lecture et l'écriture
            raise _not_found()
    log.info("companion_mcp_updated", server=server.session_name, changed=changed)
    return _server_payload(server)


@admin_router.put("/{server_id}/decision")
async def decide(
    server_id: uuid.UUID, body: DecisionBody, conn: ConnDep, user: CompanionsWrite
) -> dict[str, Any]:
    """Valide ou refuse une proposition. La décision vaut pour toutes les demandes de la
    même URL ; un refus porte un motif, que l'auteur lira."""
    reason = clean_text(body.reason)
    if body.decision == "refuse":
        if not reason:
            raise ApiError("companion_mcp_reason_required", status_code=400)
        if len(reason) > REASON_MAX:
            raise ApiError("companion_mcp_reason_too_long", status_code=400, max=REASON_MAX)
    try:
        async with audited(conn, user, UPDATED, AUDIT_TYPE, server_id) as entry:
            if body.decision == "validate":
                done = await db_validate(conn, server_id, user.id)
            else:
                done = await db_refuse(conn, server_id, user.id, reason)
            if done is None:
                raise _not_found()
            server, others = done
            entry.target(server.id, server.label)
            entry.detail = {"decision": server.status, "url": server.url, "others": others}
            if body.decision == "refuse":
                entry.detail["reason"] = reason
    except NotPendingError:
        raise ApiError("companion_mcp_not_pending", status_code=409) from None
    except AlreadyInCatalogError as exc:
        raise ApiError(
            "companion_mcp_already_in_catalog", status_code=409, label=exc.label
        ) from None
    log.info("companion_mcp_decided", server=server.session_name, decision=server.status)
    return _server_payload(server)


@admin_router.post("/{server_id}/tools/read")
async def read_tools(
    server_id: uuid.UUID,
    conn: ConnDep,
    crypto: CryptoDep,
    user: CompanionsWrite,
    mode: Literal["individual", "global"] = "individual",
) -> dict[str, Any]:
    """Lit la liste des outils que le serveur expose, avec l'accès que l'administrateur
    a lui-même branché sur ce MCP (ou sans accès s'il n'en a pas) — ou, pour composer les
    outils de l'accès global (`mode=global`), avec cet accès s'il est utilisable : le
    compte de service ne voit pas forcément les mêmes outils. Rien n'est coché par cette
    lecture : elle ne fait que montrer ce qu'il y a à cocher."""
    server = await db_get_server(conn, server_id)
    if server is None:
        raise _not_found()
    activation = await db_get_activation(conn, user.id, server_id)
    owner: uuid.UUID | None = user.id
    access = await resolve_access(
        conn,
        crypto,
        await secret_actor(conn, user),
        server,
        activation.secret_slug if activation is not None else None,
    )
    if mode == GLOBAL:
        shared = await resolve_global_access(conn, crypto, server)
        if shared.usable or shared.state == RENEWABLE:
            # L'état de l'accès personnel de l'administrateur n'est pas noté : ce n'est
            # pas lui qui a servi.
            access, owner, activation = shared, None, None
    if access.state == RENEWABLE and access.secret is not None:
        # La connexion OAuth est échue : renouvelée avant de lire.
        access, _ = await renew(using(conn), crypto, owner, server, access.secret.slug)
    listing = await list_tools(server.url, access.token)
    if activation is not None and access.usable:
        await db_record_check(conn, user.id, server_id, check_status(listing))
    if listing.outcome == "denied":
        code = (
            "companion_mcp_access_required"
            if access.token is None
            else "companion_mcp_access_refused"
        )
        raise ApiError(code, status_code=409)
    if not listing.ok:
        raise _refuse_probe(listing)
    # Ce que l'administrateur a sous les yeux : c'est ce qu'enregistrer figera (ticket
    # 8ef749fc), et non ce que le serveur dirait au moment d'enregistrer.
    await db_record_reads(conn, server_id, mode, listing.tools)
    allowed = {tool.name: tool for tool in server.tools_for(mode)}
    exposed = {tool.name for tool in listing.tools}
    return {
        "tools": [
            {
                "name": tool.name,
                "description": tool.description,
                # Ce que dit le serveur : une indication, que l'administrateur confirme
                # ou non en cochant « lecture seule ».
                "read_only_hint": tool.read_only_hint,
                "allowed": tool.name in allowed,
                "read_only": tool.name in allowed and allowed[tool.name].read_only,
                # Permis, mais changé par le serveur depuis sa validation : enregistrer
                # valide la version affichée ici (ticket 8ef749fc).
                "changed": tool.name in allowed
                and (
                    allowed[tool.name].suspended
                    or allowed[tool.name].fingerprint not in (None, tool.fingerprint)
                ),
            }
            for tool in listing.tools
        ],
        # Cochés auparavant, mais que le serveur n'expose plus : ils restent sans effet
        # tant qu'ils sont absents, et l'administrateur peut les décocher.
        "missing": sorted(name for name in allowed if name not in exposed),
        "ignored": listing.ignored,
        "truncated": listing.truncated,
    }


async def _repins(conn: asyncpg.Connection, server: McpServer, mode: str) -> bool:
    """Enregistrer la même liste changerait-il ce qui est figé (ticket 8ef749fc) ? Oui
    pour un outil suspendu, ou dont la dernière liste lue diffère de ce qui est figé :
    l'enregistrer à nouveau est alors la nouvelle validation."""
    read = await db_read_fingerprints(conn, server.id, mode)
    return any(
        tool.suspended or (tool.name in read and read[tool.name] != tool.fingerprint)
        for tool in server.tools_for(mode)
    )


@admin_router.put("/{server_id}/tools")
async def set_tools(
    server_id: uuid.UUID, body: ToolsBody, conn: ConnDep, user: CompanionsWrite
) -> dict[str, Any]:
    """Les outils autorisés de ce MCP : la liste donnée remplace l'ancienne. Un outil
    absent de la liste ne peut pas être appelé, même si le serveur l'expose."""
    tools = clean_tools([(choice.name, choice.read_only) for choice in body.tools])
    if tools is None:
        raise ApiError("companion_mcp_tool_invalid", status_code=400, max=TOOLS_MAX)
    before = await db_get_server(conn, server_id)
    if before is None:
        raise _not_found()
    if before.status != VALIDATED:
        raise ApiError("companion_mcp_not_in_catalog", status_code=409)
    if before.tools_for(body.mode) == tools and not await _repins(conn, before, body.mode):
        return _server_payload(before)
    detail: dict[str, Any] = {"change": "tools"}
    if body.mode == GLOBAL:
        # Les deux listes sont gardées à part : l'audit dit laquelle a changé (rien
        # d'ajouté pour l'individuel, dont les lignes d'avant ne le disaient pas).
        detail["mode"] = GLOBAL
    detail |= {
        "tools": [tool.name for tool in tools],
        "read_only": [tool.name for tool in tools if tool.read_only],
    }
    async with audited(conn, user, UPDATED, AUDIT_TYPE, server_id, before.label, detail):
        server = await db_set_tools(conn, server_id, tools, body.mode)
        if server is None:
            raise _not_found()
    log.info(
        "companion_mcp_tools_set", server=server.session_name, tools=len(tools), mode=body.mode
    )
    return _server_payload(server)


@admin_router.delete("/{server_id}")
async def delete_server(
    server_id: uuid.UUID, conn: ConnDep, user: CompanionsWrite
) -> dict[str, Any]:
    """Retire la ligne. Une entrée du catalogue disparaît pour tout le monde : les
    sessions suivantes ne la voient plus ; celles qui sont ouvertes ne changent pas."""
    async with audited(conn, user, DELETED, AUDIT_TYPE, server_id) as entry:
        deleted = await db_delete_server(conn, server_id)
        if deleted is None:
            raise _not_found()
        server, users, connections = deleted
        entry.target(server.id, server.label)
        entry.detail = {
            "url": server.url,
            "status": server.status,
            "users": users,
            # Connexions OAuth des personnes, supprimées avec le MCP.
            "connections": connections,
        }
    log.info(
        "companion_mcp_deleted", server=server.session_name, users=users, connections=connections
    )
    return {"ok": True, "users": users}


# --- Chacun pour soi -----------------------------------------------------------------------


@me_router.get("")
async def my_mcp(conn: ConnDep, crypto: CryptoDep, user: CurrentUser) -> dict[str, Any]:
    return await _mine(conn, crypto, user)


@me_router.post("/proposals", status_code=201)
async def propose(
    body: ServerBody, conn: ConnDep, crypto: CryptoDep, user: CurrentUser
) -> dict[str, Any]:
    """Propose un MCP : il attend la validation de l'administrateur, et n'est utilisable
    par personne d'ici là — pas même par son auteur."""
    label, url = _label(body.label), _url(body.url)
    # Les refus qui ne demandent aucun appel sortant d'abord.
    await _in_catalog(conn, url)
    if await db_has_pending(conn, user.id, url):
        raise ApiError("companion_mcp_already_proposed", status_code=409)
    await _require_reachable(url)
    try:
        async with audited(conn, user, CREATED, AUDIT_TYPE) as entry:
            server = await db_propose(conn, user.id, label, url)
            entry.target(server.id, server.label)
            entry.detail = {"url": server.url, "status": server.status}
    except AlreadyInCatalogError as exc:
        raise ApiError(
            "companion_mcp_already_in_catalog", status_code=409, label=exc.label
        ) from None
    except AlreadyProposedError:
        raise ApiError("companion_mcp_already_proposed", status_code=409) from None
    except TooManyProposalsError:
        raise ApiError(
            "companion_mcp_too_many_proposals", status_code=409, max=PENDING_MAX
        ) from None
    log.info("companion_mcp_proposed", server=server.session_name, host=host_of(url))
    return await _mine(conn, crypto, user)


@me_router.delete("/proposals/{server_id}")
async def withdraw_proposal(
    server_id: uuid.UUID, conn: ConnDep, crypto: CryptoDep, user: CurrentUser
) -> dict[str, Any]:
    """La personne retire sa propre proposition (en attente, ou refusée)."""
    async with audited(conn, user, DELETED, AUDIT_TYPE, server_id) as entry:
        mine = [p for p in await db_list_proposals(conn, user.id) if p.id == server_id]
        if not mine or not await db_delete_proposal(conn, user.id, server_id):
            raise _not_found()
        entry.target(server_id, mine[0].label)
        entry.detail = {"url": mine[0].url, "status": mine[0].status, "withdrawn": True}
    return await _mine(conn, crypto, user)


@me_router.put("/servers/{server_id}/activation")
async def set_activation(
    server_id: uuid.UUID,
    body: ActivationBody,
    conn: ConnDep,
    crypto: CryptoDep,
    user: CurrentUser,
) -> dict[str, Any]:
    """Active ou désactive un MCP du catalogue. Vaut pour la prochaine session."""
    if not await db_set_enabled(conn, user.id, server_id, body.enabled):
        raise _not_found()
    log.info("companion_mcp_activation", enabled=body.enabled)
    return await _mine(conn, crypto, user)


@me_router.put("/servers/{server_id}/access")
async def choose_access(
    server_id: uuid.UUID, body: AccessBody, conn: ConnDep, crypto: CryptoDep, user: CurrentUser
) -> dict[str, Any]:
    """Branche un secret que la personne peut utiliser — le sien ou, pour l'administrateur
    de l'instance, un jeton de l'application — puis le vérifie auprès du serveur."""
    activation = await _individual_entry(conn, user, server_id)
    secret = await db_usable_secret(conn, await secret_actor(conn, user), body.secret_slug.strip())
    if secret is None or secret.category != TOKEN_CATEGORY:
        # Inconnu, d'un autre, ou d'une catégorie qui ne se choisit pas ici (une
        # connexion OAuth ne vaut que pour le MCP où elle a été obtenue) : la même
        # réponse.
        raise ApiError("companion_mcp_secret_unavailable", status_code=400)
    if not await db_set_access(conn, user.id, server_id, secret.slug):
        raise _not_found()
    await _drop_connection(conn, user, activation.secret_slug)
    await _verify(conn, crypto, user, server_id)
    return await _mine(conn, crypto, user)


@me_router.post("/servers/{server_id}/access/token")
async def enter_token(
    server_id: uuid.UUID, body: TokenBody, conn: ConnDep, crypto: CryptoDep, user: CurrentUser
) -> dict[str, Any]:
    """Saisit un jeton : il devient un secret de la personne (catégorie `mcp_token`),
    branché sur ce MCP, puis vérifié. Le jeton n'est jamais rendu."""
    token = body.token.strip()
    if not token:
        raise ApiError("companion_mcp_token_required", status_code=400)
    if not TOKEN_FORM.fullmatch(token):
        raise ApiError("companion_mcp_token_invalid", status_code=400, max=TOKEN_MAX)
    activation = await _individual_entry(conn, user, server_id)
    server = activation.server
    encrypted = crypto.encrypt(SecretValue(token))
    current = (
        await db_usable_secret(conn, await secret_actor(conn, user), activation.secret_slug)
        if activation.secret_slug is not None
        else None
    )
    reusable = (
        current is not None
        and current.owner_id == user.id
        and current.category == TOKEN_CATEGORY
        and await _only_here(conn, user, current.slug)
    )
    if reusable and current is not None:
        # Le jeton de ce MCP change : le secret de la personne garde son nom.
        detail = {"change": "value_replaced", "personal": True}
        async with audited(conn, user, UPDATED, "secret", current.slug, current.label, detail):
            await db_replace_secret_value(conn, current.slug, encrypted, user.id)
            await db_set_access(conn, user.id, server_id, current.slug)
    else:
        label = f"{server.label} (MCP)"
        for _ in range(5):
            slug = f"mcp-{server.session_name[1:]}-{random.token_hex(3)}"
            try:
                detail = {"category": TOKEN_CATEGORY, "personal": True}
                async with audited(conn, user, CREATED, "secret", slug, label, detail):
                    await db_create_secret(conn, slug, label, TOKEN_CATEGORY, encrypted, user.id)
                    await db_set_access(conn, user.id, server_id, slug)
                break
            except SecretSlugTakenError:
                continue
        else:
            raise ApiError("secret_slug_taken", status_code=409, slug=slug)
        await _drop_connection(conn, user, activation.secret_slug)
    await _verify(conn, crypto, user, server_id)
    return await _mine(conn, crypto, user)


async def _only_here(conn: asyncpg.Connection, user: User, slug: str) -> bool:
    """Ce secret n'est branché que sur un MCP de la personne (le remplacer ne casse pas
    l'accès à un autre)."""
    count: int = await conn.fetchval(
        "SELECT count(*) FROM companion_mcp_activations WHERE user_id = $1 AND secret_slug = $2",
        user.id,
        slug,
    )
    return count <= 1


@me_router.delete("/servers/{server_id}/access")
async def remove_access(
    server_id: uuid.UUID, conn: ConnDep, crypto: CryptoDep, user: CurrentUser
) -> dict[str, Any]:
    """Débranche l'accès. Un jeton saisi reste dans « Mes secrets », où il se supprime ;
    une connexion OAuth est supprimée avec le débranchement (elle ne sert qu'ici)."""
    activation = await _entry(conn, user, server_id)
    await db_set_access(conn, user.id, server_id, None)
    await _drop_connection(conn, user, activation.secret_slug)
    return await _mine(conn, crypto, user)


@me_router.post("/servers/{server_id}/oauth/start")
async def oauth_start(
    server_id: uuid.UUID,
    body: OAuthStartBody,
    conn: ConnDep,
    crypto: CryptoDep,
    request: Request,
    user: CurrentUser,
) -> dict[str, Any]:
    """« Se connecter » : ouvre le parcours OAuth de la personne pour ce MCP du
    catalogue et rend l'adresse, chez l'éditeur, où envoyer son navigateur. Une
    proposition non validée répond « introuvable », comme partout."""
    activation = await _individual_entry(conn, user, server_id)
    try:
        url = await oauth_begin(
            conn, crypto, user.id, activation.server, _callback_url(request), body.return_to
        )
    except OAuthError as exc:
        raise ApiError(exc.code, status_code=400) from None
    return {"url": url}


@router.get(CALLBACK_PATH)
async def oauth_callback(
    conn: ConnDep,
    crypto: CryptoDep,
    request: Request,
    user: CurrentUser,
    code: str = "",
    state: str = "",
    iss: str | None = None,
    error: str = "",
) -> RedirectResponse:
    """Le retour de l'éditeur. L'état est consommé quoi qu'il arrive ; les jetons obtenus
    deviennent un secret de la personne, branché sur le MCP, puis vérifié. La réponse
    est toujours un retour vers la page, avec le résultat — jamais un jeton."""
    # Un parcours ouvert sur l'accès global (ticket 21ea221f) n'aboutit que si la personne
    # administre encore les compagnons au retour : relu ici, comme le ferait la garde
    # d'une route d'administration.
    may_global = "companions:write" in await load_capabilities(conn, user)
    try:
        done = await oauth_finish(
            conn,
            crypto,
            user,
            _callback_url(request),
            state=state,
            code=code,
            iss=iss,
            error=error,
            may_global=may_global,
        )
    except OAuthError as exc:
        log.info("companion_mcp_oauth_refused", code=exc.code)
        return _back(exc.return_to, mcp_error=exc.code)
    if done.target == GLOBAL:
        # C'est l'accès global qui vient d'être fourni : c'est lui qu'on vérifie, pas
        # l'accès personnel de l'administrateur.
        await verify_global(conn, crypto, done.server.id)
    else:
        await _verify(conn, crypto, user, done.server.id)
    return _back(done.return_to, mcp_connected=str(done.server.id))


@me_router.post("/servers/{server_id}/check")
async def check_access(
    server_id: uuid.UUID, conn: ConnDep, crypto: CryptoDep, user: CurrentUser
) -> dict[str, Any]:
    """Revérifie l'accès de la personne auprès du serveur."""
    await _verify(conn, crypto, user, server_id)
    return await _mine(conn, crypto, user)


router.include_router(admin_router)
router.include_router(me_router)
# Les routes de l'accès global (ticket 21ea221f), à part pour ne pas alourdir ce module.
router.include_router(global_router)
