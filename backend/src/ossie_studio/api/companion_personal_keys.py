"""Clés personnelles des connexions de modèles, section de la page « Personnalisation du
compagnon » (`/api/me/companion-keys`, epic « Compagnons — lot 3 », ticket cbcd24b2).

Toujours pour la personne connectée : aucune route ne prend l'identifiant d'un autre
compte, seulement celui d'une connexion. Aucune route ne rend une clé enregistrée, ni
le slug de son secret : l'écran sait seulement qu'il y en a une (`has_key`) et si elle
sert (`state`). Chaque enregistrement, remplacement et suppression est une ligne du
journal d'audit (un secret de la personne), sans la clé.

Comme la section des MCP supplémentaires, celle-ci ne passe pas par le bouton
« Enregistrer » de la page : chaque geste s'applique tout de suite et vaut pour la
prochaine session du compagnon.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Annotated, Any

import asyncpg
import httpx
import structlog
from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict

from ossie_studio.api.common import CurrentUser
from ossie_studio.audit.service import CREATED, DELETED, UPDATED, audited
from ossie_studio.companions.connection_probe import KEY_REFUSED, ModelsProbeError, list_models
from ossie_studio.companions.connections import (
    FIELD_KEY_INVALID,
    KEY_MAX,
    PERSONAL_KEY_CATEGORY,
    db_get_connection,
    key_is_valid,
)
from ossie_studio.companions.personal_keys import (
    ConnectionGoneError,
    PersonalKeyLine,
    PersonalKeysNotAllowedError,
    db_delete_personal_key,
    db_list_personal_key_lines,
    db_save_personal_key,
    resolve_personal_key,
)
from ossie_studio.crypto import CryptoService
from ossie_studio.deps import ConnDep, get_crypto, get_http_client_factory
from ossie_studio.errors import ApiError
from ossie_studio.models import User

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/api/me/companion-keys", tags=["companions"])

CryptoDep = Annotated[CryptoService, Depends(get_crypto)]
HttpDep = Annotated[Callable[[], httpx.AsyncClient], Depends(get_http_client_factory)]


class KeyBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # La longueur et la forme sont vérifiées par `key_is_valid`, pour un refus nommé.
    key: str = ""


class ProbeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # La clé saisie, pas encore enregistrée ; absente ou vide : la clé enregistrée.
    # Ni adresse ni protocole : ce sont ceux de la connexion, jamais ceux du navigateur.
    key: str | None = None


def _line(line: PersonalKeyLine) -> dict[str, Any]:
    return {
        "connection_id": str(line.connection_id),
        "label": line.label,
        "protocol": line.protocol,
        # L'adresse où part la clé de la personne : elle a le droit de la connaître.
        "base_url": line.base_url,
        "allowed": line.allowed,
        "has_key": line.has_key,
        "state": line.state,
        "saved_at": line.saved_at.isoformat() if line.saved_at else None,
    }


async def _payload(conn: asyncpg.Connection, user: User) -> dict[str, Any]:
    lines = await db_list_personal_key_lines(conn, user.id)
    return {"connections": [_line(line) for line in lines], "limits": {"key": KEY_MAX}}


def _clean_key(raw: str) -> str:
    key = raw.strip()
    if not key:
        raise ApiError("companion_personal_key_required", status_code=400)
    if not key_is_valid(key):
        raise ApiError("invalid_request", status_code=400, fields=[FIELD_KEY_INVALID])
    return key


def _not_allowed() -> ApiError:
    return ApiError("companion_personal_keys_not_allowed", status_code=403)


def _no_key() -> ApiError:
    return ApiError("companion_personal_key_not_found", status_code=404)


@router.get("")
async def list_my_keys(conn: ConnDep, user: CurrentUser) -> dict[str, Any]:
    return await _payload(conn, user)


@router.put("/{connection_id}")
async def save_my_key(
    connection_id: uuid.UUID, body: KeyBody, conn: ConnDep, crypto: CryptoDep, user: CurrentUser
) -> dict[str, Any]:
    key = _clean_key(body.key)
    detail = {"category": PERSONAL_KEY_CATEGORY, "personal": True}
    try:
        async with audited(conn, user, CREATED, "secret", detail=detail) as entry:
            saved = await db_save_personal_key(conn, crypto, user.id, connection_id, key)
            entry.target(saved.slug, saved.label)
            if not saved.created:
                entry.action = UPDATED
                entry.detail = {"change": "value_replaced", "personal": True}
    except ConnectionGoneError:
        raise ApiError("companion_connection_not_found", status_code=404) from None
    except PersonalKeysNotAllowedError:
        raise _not_allowed() from None
    log.info(
        "companion_personal_key_saved",
        connection_id=str(connection_id),
        user_id=str(user.id),
        replaced=not saved.created,
    )
    return await _payload(conn, user)


@router.delete("/{connection_id}")
async def delete_my_key(
    connection_id: uuid.UUID, conn: ConnDep, user: CurrentUser
) -> dict[str, Any]:
    detail = {"category": PERSONAL_KEY_CATEGORY, "personal": True}
    async with audited(conn, user, DELETED, "secret", detail=detail) as entry:
        slug = await db_delete_personal_key(conn, user.id, connection_id)
        entry.skip = slug is None
        if slug is not None:
            entry.target(slug)
    if slug is None:
        raise _no_key()
    log.info(
        "companion_personal_key_deleted", connection_id=str(connection_id), user_id=str(user.id)
    )
    return await _payload(conn, user)


@router.post("/{connection_id}/models")
async def probe_my_key(
    connection_id: uuid.UUID,
    body: ProbeBody,
    conn: ConnDep,
    crypto: CryptoDep,
    http: HttpDep,
    user: CurrentUser,
) -> dict[str, Any]:
    """« Tester » : les modèles que la connexion annonce **pour la clé de la personne** —
    la clé saisie, ou à défaut celle enregistrée. Décision 4 du ticket : avec sa propre
    clé, la personne voit les modèles de sa clé ; la liste des modèles autorisés de la
    connexion ne vaut que pour la clé commune, elle n'est donc pas appliquée ici."""
    typed = _clean_key(body.key) if body.key and body.key.strip() else None
    connection = await db_get_connection(conn, connection_id)
    if connection is None:
        raise ApiError("companion_connection_not_found", status_code=404)
    # Sans permission, rien ne part, pas même une clé saisie : le serveur n'est pas un
    # moyen d'éprouver des clés contre une connexion fermée aux clés personnelles. Et la
    # clé commune ne sert jamais ici.
    if not connection.personal_keys:
        raise _not_allowed()
    if typed is not None:
        key = typed
    else:
        saved = await resolve_personal_key(conn, crypto, user.id, connection_id)
        if saved is None:
            raise _no_key()
        key = saved.reveal()
    try:
        models = await list_models(http, connection.protocol, connection.base_url, key)
    except ModelsProbeError as exc:
        # Clé refusée : le code de l'écran des connexions dit la chose. Les autres échecs
        # (injoignable, délai, liste illisible) ont là-bas un texte pour l'administrateur
        # (« vous pouvez tout de même enregistrer la connexion ») : un code à part ici.
        code = KEY_REFUSED if exc.code == KEY_REFUSED else "companion_personal_key_test_failed"
        raise ApiError(code, status_code=502, status=exc.status) from None
    return {"models": [{"id": m.id, "display_name": m.display_name} for m in models]}
