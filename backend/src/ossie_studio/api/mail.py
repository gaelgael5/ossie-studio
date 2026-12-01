"""Page « Serveur de mail (Listmonk) » (epic « Inscription », ticket 97b00ec2) : lire et
modifier le réglage, tester la connexion, synchroniser les modèles, envoyer un mail de
test. Lecture : `settings:read` ; tout le reste : `settings:write`. Chaque changement
du réglage est une ligne du journal d'audit, sans secret (le slug seulement)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any

import httpx
from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from ossie_studio.api.common import SettingsRead, SettingsWrite
from ossie_studio.audit.service import UPDATED, audited
from ossie_studio.crypto import CryptoService
from ossie_studio.deps import ConnDep, get_crypto, get_http_client_factory
from ossie_studio.errors import ApiError
from ossie_studio.mail import service
from ossie_studio.mail.service import MailError, MailServer
from ossie_studio.secretstore.service import db_list_secrets_by_category

router = APIRouter(prefix="/api/mail")

CryptoDep = Annotated[CryptoService, Depends(get_crypto)]
HttpDep = Annotated[Callable[[], httpx.AsyncClient], Depends(get_http_client_factory)]


class ServerBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool = False
    url: str = Field(default="", max_length=500)
    secret_slug: str | None = Field(default=None, max_length=200)
    from_email: str = Field(default="", max_length=320)
    from_name: str = Field(default="", max_length=200)


class TestBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    to: str = Field(default="", max_length=320)
    language: str = "fr"


def _error(exc: MailError) -> ApiError:
    return ApiError(f"mail_{exc.code}", status_code=exc.status, **exc.detail)


async def _payload(conn: Any, server: MailServer) -> dict[str, Any]:
    secrets = await db_list_secrets_by_category(conn, service.LISTMONK_CATEGORY)
    synced = await conn.fetch(
        "SELECT message, language, synced_at FROM mail_templates ORDER BY message, language"
    )
    return {
        "enabled": server.enabled,
        "url": server.url,
        "secret_slug": server.secret_slug,
        "from_email": server.from_email,
        "from_name": server.from_name,
        # Les identifiants à choisir : slug et libellé, jamais la valeur.
        "secrets": [{"slug": s.slug, "label": s.label} for s in secrets],
        "templates": {
            "expected": len(service.MESSAGES) * len(service.LANGUAGES),
            "synced": [
                {
                    "message": r["message"],
                    "language": r["language"],
                    "synced_at": r["synced_at"].isoformat(),
                }
                for r in synced
            ],
        },
    }


@router.get("/server")
async def get_server(conn: ConnDep, _user: SettingsRead) -> dict[str, Any]:
    return await _payload(conn, await service.db_get_server(conn))


@router.put("/server")
async def save_server(conn: ConnDep, user: SettingsWrite, body: ServerBody) -> dict[str, Any]:
    server = MailServer(
        enabled=body.enabled,
        url=service.normalized_url(body.url),
        secret_slug=(body.secret_slug or "").strip() or None,
        from_email=body.from_email.strip(),
        from_name=body.from_name.strip(),
    )
    errors = await service.check_server(conn, server)
    if errors:
        raise ApiError("invalid_request", status_code=400, fields=errors)
    # Pas de clé « secret… » : le journal d'audit les refuse par principe, même un slug.
    detail = {"enabled": server.enabled, "url": server.url, "from_email": server.from_email}
    async with audited(conn, user, UPDATED, "mail_server", "listmonk", "Serveur de mail", detail):
        await service.db_save_server(conn, server, user.id)
    # Désactivé : les fonctions qui en dépendent cessent d'être proposées (ticket 3).
    return await _payload(conn, server)


@router.post("/server/test")
async def test_server(
    conn: ConnDep, crypto: CryptoDep, http: HttpDep, _user: SettingsWrite, body: ServerBody
) -> dict[str, Any]:
    """Teste le réglage SAISI (pas forcément enregistré) : on éprouve avant d'enregistrer."""
    server = MailServer(
        enabled=True,
        url=service.normalized_url(body.url),
        secret_slug=(body.secret_slug or "").strip() or None,
    )
    try:
        await service.test_connection(conn, crypto, http, server)
    except MailError as exc:
        raise _error(exc) from None
    return {"ok": True}


@router.post("/templates/sync")
async def sync_templates(
    conn: ConnDep, crypto: CryptoDep, http: HttpDep, user: SettingsWrite
) -> dict[str, Any]:
    server = await service.db_get_server(conn)
    try:
        async with audited(
            conn, user, UPDATED, "mail_server", "listmonk", "Modèles de mail"
        ) as entry:
            counts = await service.sync_templates(conn, crypto, http, server)
            entry.detail = counts
    except MailError as exc:
        raise _error(exc) from None
    return {**counts, **(await _payload(conn, server))}


@router.post("/test")
async def send_test(
    conn: ConnDep, crypto: CryptoDep, http: HttpDep, _user: SettingsWrite, body: TestBody
) -> dict[str, Any]:
    """Un mail de test : prouve toute la chaîne (connexion, modèle, expéditeur, envoi)."""
    if not service.is_email(body.to):
        raise ApiError("invalid_request", status_code=400, fields=["mail_to_invalid"])
    try:
        await service.send(conn, crypto, http, body.to.strip(), "test", body.language)
    except MailError as exc:
        raise _error(exc) from None
    return {"ok": True}
