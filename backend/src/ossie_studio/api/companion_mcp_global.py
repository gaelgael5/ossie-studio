"""MCP supplémentaires : accès global, individuel ou les deux (ticket 21ea221f).

Routes du back-office, sous `/api/admin/companion-mcp/{id}` comme les autres réglages
d'un MCP du catalogue, et gardées de la même façon : `companions:write`, relu à chaque
requête ; une entrée du journal d'audit par changement de mode ou d'accès global (les
outils permis de chaque mode passent par la route des outils, `companion_mcp.py`).

- `PUT …/modes` : accès individuel, global, ou les deux (au moins un) ;
- `PUT …/global/token` : le jeton de l'accès global, saisi une fois, jamais rendu ;
- `POST …/global/oauth/start` : l'accès global par OAuth, avec le compte que
  l'administrateur choisit (le retour passe par l'adresse fixe du lot 2) ;
- `DELETE …/global` : retire l'accès global fourni ;
- `POST …/global/check` : revérifie l'accès global auprès du serveur.

Aucune route ne rend le secret de l'accès global, ni son nom dans le coffre : seulement
son genre (jeton ou OAuth) et son état.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any

import asyncpg
import structlog
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from ossie_studio.api.common import CompanionsWrite
from ossie_studio.audit.service import UPDATED, audited
from ossie_studio.companions.mcp_access import RENEWABLE
from ossie_studio.companions.mcp_catalog import (
    GLOBAL,
    TOKEN_FORM,
    TOKEN_MAX,
    VALIDATED,
    McpServer,
    db_get_server,
)
from ossie_studio.companions.mcp_client import OPERATION_TIMEOUT
from ossie_studio.companions.mcp_global import (
    AUDIT_TYPE,
    db_record_global_check,
    db_set_modes,
    remove_global_access,
    resolve_global_access,
    store_global_token,
)
from ossie_studio.companions.mcp_oauth import RETURN_ADMIN, OAuthError, checked_access, using
from ossie_studio.companions.mcp_oauth import start as oauth_begin
from ossie_studio.crypto import CryptoService
from ossie_studio.deps import ConnDep, get_crypto
from ossie_studio.errors import ApiError

log = structlog.get_logger(__name__)

global_router = APIRouter(prefix="/api/admin/companion-mcp", tags=["companions"])

CryptoDep = Annotated[CryptoService, Depends(get_crypto)]


class ModesBody(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    individual: bool
    # « global » est un mot réservé de Python : nommé autrement ici, pas dans l'API.
    glob: bool = Field(alias="global")


class GlobalTokenBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = ""


def _payload(server: McpServer) -> dict[str, Any]:
    # Import tardif : `companion_mcp` inclut ce routeur, et ses aides servent ici.
    from ossie_studio.api.companion_mcp import _server_payload

    return _server_payload(server)


async def _catalog_entry(conn: asyncpg.Connection, server_id: uuid.UUID) -> McpServer:
    server = await db_get_server(conn, server_id)
    if server is None:
        raise ApiError("companion_mcp_not_found", status_code=404)
    if server.status != VALIDATED:
        raise ApiError("companion_mcp_not_in_catalog", status_code=409)
    return server


async def verify_global(
    conn: asyncpg.Connection, crypto: CryptoService, server_id: uuid.UUID
) -> None:
    """Vérifie l'accès global auprès du serveur (une connexion OAuth échue est renouvelée
    d'abord) et note le résultat sur la ligne du MCP. Sans accès utilisable, rien n'est
    appelé."""
    server = await db_get_server(conn, server_id)
    if server is None or server.global_secret_slug is None:
        return
    access = await resolve_global_access(conn, crypto, server)
    if not (access.usable or access.state == RENEWABLE):
        return
    # Propriétaire None : le secret de l'accès global n'est à personne.
    _, status = await checked_access(
        using(conn), crypto, None, server, access, max_seconds=OPERATION_TIMEOUT
    )
    if status:
        await db_record_global_check(conn, server.id, status)
        log.info("companion_mcp_global_checked", server=server.session_name, status=status)


@global_router.put("/{server_id}/modes")
async def set_modes(
    server_id: uuid.UUID, body: ModesBody, conn: ConnDep, user: CompanionsWrite
) -> dict[str, Any]:
    """Accès individuel, global, ou les deux. Vaut pour les sessions suivantes : les
    accès individuels déjà branchés ne sont pas effacés, ils ne servent simplement plus
    tant que l'individuel n'est pas recoché (ceux qui en avaient un retombent sur
    l'accès global, s'il est coché)."""
    if not body.individual and not body.glob:
        raise ApiError("companion_mcp_access_mode_required", status_code=400)
    before = await _catalog_entry(conn, server_id)
    if (before.individual_access, before.global_access) == (body.individual, body.glob):
        return _payload(before)
    detail = {"change": "access_modes", "individual": body.individual, "global": body.glob}
    async with audited(conn, user, UPDATED, AUDIT_TYPE, server_id, before.label, detail):
        server = await db_set_modes(conn, server_id, individual=body.individual, glob=body.glob)
        if server is None:  # retiré entre la lecture et l'écriture
            raise ApiError("companion_mcp_not_found", status_code=404)
    log.info(
        "companion_mcp_modes_set",
        server=server.session_name,
        individual=body.individual,
        glob=body.glob,
    )
    return _payload(server)


@global_router.put("/{server_id}/global/token")
async def set_global_token(
    server_id: uuid.UUID,
    body: GlobalTokenBody,
    conn: ConnDep,
    crypto: CryptoDep,
    user: CompanionsWrite,
) -> dict[str, Any]:
    """Le jeton de l'accès global : il devient un secret sans propriétaire, que personne
    ne peut choisir comme accès individuel, puis il est vérifié. Jamais rendu."""
    token = body.token.strip()
    if not token:
        raise ApiError("companion_mcp_token_required", status_code=400)
    if not TOKEN_FORM.fullmatch(token):
        raise ApiError("companion_mcp_token_invalid", status_code=400, max=TOKEN_MAX)
    server = await _catalog_entry(conn, server_id)
    action = await store_global_token(conn, crypto, user, server, token)
    log.info("companion_mcp_global_set", server=server.session_name, kind="token", action=action)
    await verify_global(conn, crypto, server_id)
    return _payload(await _catalog_entry(conn, server_id))


@global_router.delete("/{server_id}/global")
async def delete_global_access(
    server_id: uuid.UUID, conn: ConnDep, user: CompanionsWrite
) -> dict[str, Any]:
    """Retire l'accès global fourni : il n'est plus branché pour personne à la session
    suivante. Le mode « accès global » reste coché tant que l'administrateur ne le
    décoche pas."""
    server = await _catalog_entry(conn, server_id)
    if await remove_global_access(conn, user, server):
        log.info("companion_mcp_global_removed", server=server.session_name)
    return _payload(await _catalog_entry(conn, server_id))


@global_router.post("/{server_id}/global/oauth/start")
async def start_global_oauth(
    server_id: uuid.UUID,
    conn: ConnDep,
    crypto: CryptoDep,
    request: Request,
    user: CompanionsWrite,
) -> dict[str, Any]:
    """L'accès global par OAuth : le même parcours que « Se connecter » (`mcp_oauth.py`),
    ouvert sur l'accès global. L'administrateur s'identifie chez l'éditeur avec le compte
    qu'il choisit — en général un compte de service : ce que le compagnon fera dans le
    service distant apparaîtra sous l'identité de ce compte."""
    from ossie_studio.api.companion_mcp import _callback_url

    server = await _catalog_entry(conn, server_id)
    try:
        url = await oauth_begin(
            conn, crypto, user.id, server, _callback_url(request), RETURN_ADMIN, target=GLOBAL
        )
    except OAuthError as exc:
        raise ApiError(exc.code, status_code=400) from None
    return {"url": url}


@global_router.post("/{server_id}/global/check")
async def check_global(
    server_id: uuid.UUID, conn: ConnDep, crypto: CryptoDep, user: CompanionsWrite
) -> dict[str, Any]:
    """Revérifie l'accès global auprès du serveur."""
    await _catalog_entry(conn, server_id)
    await verify_global(conn, crypto, server_id)
    return _payload(await _catalog_entry(conn, server_id))
