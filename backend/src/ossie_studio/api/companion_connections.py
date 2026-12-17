"""Connexions de modèles, section du back-office des compagnons
(`/api/admin/companion-connections`, epic « Compagnons — lot 3 », ticket 4c851115) :
créer, modifier, supprimer une connexion, et lire les modèles qu'elle annonce (bouton
« Tester »). Lecture : `companions:read` ; le reste : `companions:write`, comme le reste
du back-office des compagnons.

Aucune route ne rend la clé commune : l'écran sait seulement qu'il y en a une
(`has_key`). Chaque changement est une ligne du journal d'audit, sans la clé.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Annotated, Any

import httpx
import structlog
from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict

from ossie_studio.api.common import CompanionsRead, CompanionsWrite
from ossie_studio.audit.service import CREATED, DELETED, UPDATED, audited
from ossie_studio.companions.choice_rules import Citing, db_rules_citing
from ossie_studio.companions.connection_probe import ModelsProbeError, list_models
from ossie_studio.companions.connections import (
    FIELD_KEY_INVALID,
    FIELD_KEY_REENTER,
    FIELD_PROTOCOL_INVALID,
    FIELD_URL_INVALID,
    FIELD_URL_REQUIRED,
    HEADER_MAX,
    KEY_MAX,
    LABEL_MAX,
    MODEL_MAX,
    MODELS_MAX,
    PROTOCOLS,
    URL_MAX,
    Connection,
    ConnectionInput,
    ConnectionLabelTakenError,
    clean_base_url,
    clean_connection,
    db_create_connection,
    db_delete_connection,
    db_get_connection,
    db_list_connections,
    db_update_connection,
    invalid_fields,
    key_is_valid,
    url_is_valid,
)
from ossie_studio.crypto import CryptoService
from ossie_studio.deps import ConnDep, get_crypto, get_http_client_factory
from ossie_studio.errors import ApiError
from ossie_studio.secretstore.service import resolve_secret_value
from ossie_studio.secretstore.targets import http_target

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/api/admin/companion-connections", tags=["companions"])

AUDIT_TYPE = "companion_connection"

CryptoDep = Annotated[CryptoService, Depends(get_crypto)]
HttpDep = Annotated[Callable[[], httpx.AsyncClient], Depends(get_http_client_factory)]


class ConnectionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Les bornes sont vérifiées par `invalid_fields`, pour un refus nommé et traduit.
    label: str = ""
    protocol: str = ""
    base_url: str = ""
    # Une nouvelle clé commune ; absente ou vide : celle en place est gardée.
    key: str | None = None
    # Retirer la clé commune en place (la connexion doit alors permettre les clés
    # personnelles).
    remove_key: bool = False
    personal_keys: bool = False
    models: list[str] = []
    identity_header: str = ""
    portal_url: str = ""


class ProbeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    protocol: str = ""
    base_url: str = ""
    # La clé saisie à l'écran ; absente : la clé commune de `connection_id`, si elle
    # existe et que l'adresse est restée celle de la connexion.
    key: str | None = None
    connection_id: uuid.UUID | None = None


def _payload(connection: Connection, citing: Citing | None = None) -> dict[str, Any]:
    # Les règles de choix qui citent la connexion (ticket ecde63ad) : la confirmation de
    # suppression les nomme, puisque la connexion en sortira (cascade de la base). None :
    # une connexion qui vient d'être créée, qu'aucune règle ne peut encore citer.
    rules = (citing or {}).get(connection.id, [])
    return {
        "id": str(connection.id),
        "label": connection.label,
        "protocol": connection.protocol,
        "base_url": connection.base_url,
        # Jamais la clé ni son slug : seulement qu'il y en a une.
        "has_key": connection.has_key,
        "personal_keys": connection.personal_keys,
        "models": list(connection.models),
        "identity_header": connection.identity_header,
        "portal_url": connection.portal_url,
        "created_at": connection.created_at.isoformat(),
        "updated_at": connection.updated_at.isoformat(),
        "rules": [
            {"role_id": str(role_id) if role_id else None, "role_label": label}
            for role_id, label in rules
        ],
    }


def _input(body: ConnectionBody, before: Connection | None = None) -> ConnectionInput:
    wanted = clean_connection(
        label=body.label,
        protocol=body.protocol,
        base_url=body.base_url,
        personal_keys=body.personal_keys,
        models=body.models,
        identity_header=body.identity_header,
        portal_url=body.portal_url,
        key=body.key,
        remove_key=body.remove_key,
    )
    fields = invalid_fields(wanted, before)
    if fields:
        raise ApiError("invalid_request", status_code=400, fields=fields)
    return wanted


def _not_found() -> ApiError:
    return ApiError("companion_connection_not_found", status_code=404)


def _taken(label: str) -> ApiError:
    return ApiError("companion_connection_label_taken", status_code=409, label=label)


def _summary(connection: Connection) -> dict[str, Any]:
    """Ce que l'audit garde d'une connexion : jamais la clé."""
    return {
        "protocol": connection.protocol,
        "base_url": connection.base_url,
        "has_key": connection.has_key,
        "personal_keys": connection.personal_keys,
        "models": len(connection.models),
    }


@router.get("")
async def list_connections(conn: ConnDep, _user: CompanionsRead) -> dict[str, Any]:
    citing = await db_rules_citing(conn)
    return {
        "connections": [_payload(c, citing) for c in await db_list_connections(conn)],
        "protocols": list(PROTOCOLS),
        "limits": {
            "label": LABEL_MAX,
            "url": URL_MAX,
            "key": KEY_MAX,
            "model": MODEL_MAX,
            "models": MODELS_MAX,
            "header": HEADER_MAX,
        },
    }


@router.post("", status_code=201)
async def create_connection(
    body: ConnectionBody, conn: ConnDep, crypto: CryptoDep, user: CompanionsWrite
) -> dict[str, Any]:
    wanted = _input(body)
    try:
        async with audited(conn, user, CREATED, AUDIT_TYPE) as entry:
            connection = await db_create_connection(conn, crypto, wanted)
            entry.target(connection.id, connection.label)
            entry.detail = _summary(connection)
    except ConnectionLabelTakenError:
        raise _taken(wanted.label) from None
    log.info(
        "companion_connection_created",
        connection_id=str(connection.id),
        protocol=connection.protocol,
        author=user.email,
    )
    return _payload(connection)


@router.put("/{connection_id}")
async def update_connection(
    connection_id: uuid.UUID,
    body: ConnectionBody,
    conn: ConnDep,
    crypto: CryptoDep,
    user: CompanionsWrite,
) -> dict[str, Any]:
    before = await db_get_connection(conn, connection_id)
    if before is None:
        raise _not_found()
    wanted = _input(body, before)
    changed = [
        name
        for name in (
            "label",
            "protocol",
            "base_url",
            "personal_keys",
            "models",
            "identity_header",
            "portal_url",
        )
        if getattr(before, name) != getattr(wanted, name)
    ]
    # La clé : remplacée ou retirée, jamais sa valeur.
    if wanted.key is not None or (wanted.remove_key and before.has_key):
        changed.append("key")
    if not changed:
        return _payload(before, await db_rules_citing(conn))
    detail: dict[str, Any] = {"changed": changed}
    if "label" in changed:
        detail["previous_label"] = before.label
    try:
        async with audited(conn, user, UPDATED, AUDIT_TYPE, connection_id, wanted.label, detail):
            connection = await db_update_connection(conn, crypto, connection_id, wanted)
            if connection is None:  # supprimée entre la lecture et l'écriture
                raise _not_found()
    except ConnectionLabelTakenError:
        raise _taken(wanted.label) from None
    log.info(
        "companion_connection_updated",
        connection_id=str(connection_id),
        changed=changed,
        author=user.email,
    )
    return _payload(connection, await db_rules_citing(conn))


@router.delete("/{connection_id}")
async def delete_connection(
    connection_id: uuid.UUID, conn: ConnDep, user: CompanionsWrite
) -> dict[str, Any]:
    async with audited(conn, user, DELETED, AUDIT_TYPE, connection_id) as entry:
        # Ticket ecde63ad : la connexion sort des règles de choix qui la citaient (cascade de
        # la base) ; la ligne d'audit de la suppression le garde, faute d'une ligne par règle.
        cited = (await db_rules_citing(conn)).get(connection_id, [])
        label = await db_delete_connection(conn, connection_id)
        if label is None:
            raise _not_found()
        entry.target(connection_id, label)
        if cited:
            entry.detail = {"choice_rules": [role or "everyone" for _, role in cited]}
    log.info("companion_connection_deleted", connection_id=str(connection_id), author=user.email)
    return {"ok": True}


@router.post("/models")
async def probe_models(
    body: ProbeBody, conn: ConnDep, crypto: CryptoDep, http: HttpDep, _user: CompanionsWrite
) -> dict[str, Any]:
    """Les modèles que l'adresse annonce, lus avec la clé saisie ou la clé commune
    enregistrée. Réservé à `companions:write` : l'appel envoie une clé."""
    protocol = body.protocol.strip().lower()
    base_url = clean_base_url(body.base_url, protocol)
    key = body.key.strip() if body.key else ""
    fields: list[str] = []
    if protocol not in PROTOCOLS:
        fields.append(FIELD_PROTOCOL_INVALID)
    if not base_url:
        fields.append(FIELD_URL_REQUIRED)
    elif not url_is_valid(base_url):
        fields.append(FIELD_URL_INVALID)
    if key and not key_is_valid(key):
        fields.append(FIELD_KEY_INVALID)
    saved: Connection | None = None
    if not key and body.connection_id is not None:
        saved = await db_get_connection(conn, body.connection_id)
        if saved is None:
            raise _not_found()
        if saved.has_key and saved.base_url != base_url:
            # La clé enregistrée ne part qu'à l'adresse pour laquelle elle a été saisie.
            fields.append(FIELD_KEY_REENTER)
    if fields:
        raise ApiError("invalid_request", status_code=400, fields=fields)
    if saved is not None and saved.secret_slug is not None:
        key = (
            await resolve_secret_value(
                conn, crypto, saved.secret_slug, target=http_target(base_url)
            )
        ).reveal()
    try:
        models = await list_models(http, protocol, base_url, key or None)
    except ModelsProbeError as exc:
        raise ApiError(exc.code, status_code=502, status=exc.status) from None
    return {"models": [{"id": m.id, "display_name": m.display_name} for m in models]}
