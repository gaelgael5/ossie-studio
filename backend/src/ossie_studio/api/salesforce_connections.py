"""Connexion utilisateur à une org Salesforce (ticket 8f6ce237) : le parcours OAuth web.

Une connexion Salesforce est une connexion de base comme les autres
(`api/db_connections.py` : liste, « Tester », suppression, et l'ajout d'un **compte
technique**, vérifié avant enregistrement). Ce module ajoute ce qui est propre à la
**connexion utilisateur** : la personne part s'identifier chez Salesforce, et revient
sur une adresse de retour fixe — celle que l'administrateur Salesforce déclare dans
l'External Client App.

Tous ces points demandent `connections:write` (ou `connections:read` pour l'adresse de
retour) : un non-administrateur reçoit 403. Aucune réponse ne porte de jeton ni de
secret ; le retour est toujours une redirection vers la page, avec un code.
"""

from __future__ import annotations

import uuid
from typing import Annotated
from urllib.parse import urlencode

import structlog
from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, ConfigDict

from ossie_studio.api.common import ConnectionsRead, ConnectionsWrite
from ossie_studio.crypto import CryptoService
from ossie_studio.databases.base import DbEngineError
from ossie_studio.databases.salesforce import DEFAULT_API_VERSION, SCOPES
from ossie_studio.databases.salesforce_service import (
    CALLBACK_PATH,
    DUPLICATE,
    NOT_FOUND,
    SLUG_TAKEN,
    SPACE_FORBIDDEN,
    FlowRequest,
    SalesforceFlowError,
    finish,
    start,
)
from ossie_studio.deps import ConnDep, get_crypto
from ossie_studio.errors import ApiError
from ossie_studio.mcp_surface.guard import public_base

log = structlog.get_logger(__name__)

router = APIRouter()

CryptoDep = Annotated[CryptoService, Depends(get_crypto)]

PREFIX = "/api/db-connections/salesforce"
# La page « Forges et connexions », où revient le navigateur.
RETURN_PAGE = "/forges"

_STATUS = {NOT_FOUND: 404, SLUG_TAKEN: 409, DUPLICATE: 409, SPACE_FORBIDDEN: 403}


def callback_url(request: Request) -> str:
    """L'adresse de retour OAuth : fixe, la même pour toutes les orgs. C'est elle que
    l'administrateur Salesforce déclare dans l'External Client App."""
    return f"{public_base(request)}{CALLBACK_PATH}"


class OAuthStartBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str = ""
    slug: str = ""
    domain: str = ""
    client_id: str = ""
    secret_slug: str = ""
    # Reconnexion d'une connexion existante : les autres champs sont alors ignorés.
    reconnect: uuid.UUID | None = None
    # L'espace où la nouvelle connexion est déclarée (ticket 88bc0595).
    space_id: str = ""


@router.get(f"{PREFIX}/setup")
async def salesforce_setup(request: Request, _: ConnectionsRead) -> dict[str, object]:
    """Ce que la popup affiche pour régler l'External Client App côté Salesforce."""
    return {
        "callback_url": callback_url(request),
        "scopes": list(SCOPES),
        "api_version": DEFAULT_API_VERSION,
    }


@router.post(f"{PREFIX}/oauth/start")
async def salesforce_oauth_start(
    body: OAuthStartBody,
    conn: ConnDep,
    crypto: CryptoDep,
    request: Request,
    user: ConnectionsWrite,
) -> dict[str, object]:
    """« Se connecter avec Salesforce » : ouvre le parcours et rend l'adresse, chez
    Salesforce, où envoyer le navigateur. Rien n'est enregistré avant le retour."""
    flow = FlowRequest(
        label=body.label,
        slug=body.slug,
        domain=body.domain,
        client_id=body.client_id,
        secret_slug=body.secret_slug,
        reconnect=body.reconnect,
        space_id=body.space_id,
    )
    try:
        url = await start(conn, crypto, user, flow, callback_url(request))
    except SalesforceFlowError as exc:
        status = _STATUS.get(exc.code, 400)
        if exc.fields:
            raise ApiError(exc.code, status_code=status, fields=exc.fields) from None
        raise ApiError(exc.code, status_code=status) from None
    except DbEngineError as exc:
        raise ApiError(exc.code, status_code=400) from None
    return {"url": url}


def _back(**params: str) -> RedirectResponse:
    return RedirectResponse(f"{RETURN_PAGE}?{urlencode(params)}", status_code=303)


@router.get(CALLBACK_PATH)
async def salesforce_oauth_callback(
    conn: ConnDep,
    crypto: CryptoDep,
    request: Request,
    user: ConnectionsWrite,
    code: str = "",
    state: str = "",
    error: str = "",
) -> RedirectResponse:
    """Le retour de Salesforce. L'état est consommé quoi qu'il arrive. Succès : la
    connexion est enregistrée (ou remise en service) ; refus, abandon ou état invalide :
    rien n'est enregistré. La réponse est toujours un retour vers la page, avec le
    résultat — jamais un jeton."""
    try:
        connection = await finish(
            conn, crypto, user, callback_url(request), state=state, code=code, error=error
        )
    except (SalesforceFlowError, DbEngineError) as exc:
        log.info("salesforce_oauth_refused", code=exc.code)
        return _back(sf_error=exc.code)
    return _back(sf_connected=str(connection.id))
