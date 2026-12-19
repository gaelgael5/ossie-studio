"""Page « Serveur de mail (Listmonk) » (epic « Inscription », ticket 97b00ec2) : lire et
modifier le réglage, tester la connexion, synchroniser les modèles, les consulter (liste
et aperçu), envoyer un mail de test. Lecture : `settings:read`. Enregistrer et tester le
serveur : administrateur seulement. Les mails de réinitialisation portent un jeton :
qui choisit le serveur les reçoit (un compte de réglages y mettait le sien, et prenait le
compte de l'administrateur sans un clic) ; et le test part vers l'adresse saisie, une
sonde du réseau interne. Synchroniser les modèles et envoyer un mail de test, qui se
servent du serveur enregistré : `settings:write`. Chaque changement du réglage est une
ligne du journal d'audit, sans secret (le slug seulement)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Annotated, Any

import httpx
from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from ossie_studio.api.common import AdminUser, SettingsRead, SettingsWrite
from ossie_studio.audit.service import UPDATED, audited
from ossie_studio.crypto import CryptoService
from ossie_studio.deps import ConnDep, get_crypto, get_http_client_factory
from ossie_studio.errors import ApiError
from ossie_studio.mail import service
from ossie_studio.mail.preview import preview
from ossie_studio.mail.service import MailError, MailServer
from ossie_studio.models import User
from ossie_studio.secretstore.access import db_application_choices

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


async def _payload(conn: Any, server: MailServer, user: User) -> dict[str, Any]:
    # Les secrets Listmonk que `user` peut choisir (ticket 8b109524), et celui en place.
    secrets = await db_application_choices(
        conn, user, service.LISTMONK_CATEGORY, saved=[server.secret_slug]
    )
    sync = await service.db_template_sync(conn)
    return {
        "enabled": server.enabled,
        "url": server.url,
        "secret_slug": server.secret_slug,
        "from_email": server.from_email,
        "from_name": server.from_name,
        # Les identifiants à choisir : slug et libellé, jamais la valeur.
        "secrets": secrets,
        "templates": {
            "expected": len(sync),
            # Synchronisé : poussé ET inchangé depuis. Un modèle qui a changé depuis sa
            # dernière synchronisation n'est plus compté (modèles de messages : aperçu).
            "synced": [
                {"message": message, "language": language, "synced_at": _iso(found.synced_at)}
                for (message, language), found in sync.items()
                if found.state == service.SYNCED
            ],
        },
    }


def _iso(moment: datetime | None) -> str | None:
    return moment.isoformat() if moment else None


@router.get("/server")
async def get_server(conn: ConnDep, user: SettingsRead) -> dict[str, Any]:
    return await _payload(conn, await service.db_get_server(conn), user)


@router.put("/server")
async def save_server(conn: ConnDep, user: AdminUser, body: ServerBody) -> dict[str, Any]:
    server = MailServer(
        enabled=body.enabled,
        url=service.normalized_url(body.url),
        secret_slug=(body.secret_slug or "").strip() or None,
        from_email=body.from_email.strip(),
        from_name=body.from_name.strip(),
    )
    errors = await service.check_server(conn, server, user)
    if errors:
        raise ApiError("invalid_request", status_code=400, fields=errors)
    # Pas de clé « secret… » : le journal d'audit les refuse par principe, même un slug.
    detail = {"enabled": server.enabled, "url": server.url, "from_email": server.from_email}
    async with audited(conn, user, UPDATED, "mail_server", "listmonk", "Serveur de mail", detail):
        await service.db_save_server(conn, server, user.id)
    # Désactivé : les fonctions qui en dépendent cessent d'être proposées (ticket 3).
    return await _payload(conn, server, user)


@router.post("/server/test")
async def test_server(
    conn: ConnDep, crypto: CryptoDep, http: HttpDep, user: AdminUser, body: ServerBody
) -> dict[str, Any]:
    """Teste le réglage SAISI (pas forcément enregistré) : on éprouve avant d'enregistrer.
    Le secret saisi part vers l'adresse saisie : l'appelant doit avoir le droit de le
    choisir (ticket 8b109524), sinon il répond comme un secret inconnu."""
    server = MailServer(
        enabled=True,
        url=service.normalized_url(body.url),
        secret_slug=(body.secret_slug or "").strip() or None,
    )
    if server.secret_slug and not await service.db_listmonk_secret(
        conn, user, server.secret_slug, server.url
    ):
        raise _error(MailError("secret_invalid"))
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
    return {**counts, **(await _payload(conn, server, user))}


@router.get("/templates")
async def list_templates(conn: ConnDep, _user: SettingsRead) -> dict[str, Any]:
    """Les modèles de messages d'Ossie : chaque message, puis ses langues, avec l'état de
    chacune dans Listmonk. Lecture seule : un modèle ne se modifie pas d'ici."""
    sync = await service.db_template_sync(conn)
    return {
        "messages": [
            {
                "message": message,
                "templates": [
                    {
                        "language": language,
                        "state": sync[message, language].state,
                        "synced_at": _iso(sync[message, language].synced_at),
                    }
                    for language in service.LANGUAGES
                ],
            }
            for message in service.MESSAGES
        ]
    }


@router.get("/templates/{message}/{language}")
async def get_template(
    conn: ConnDep, _user: SettingsRead, message: str, language: str
) -> dict[str, Any]:
    """Un modèle : tel qu'il est synchronisé (nom dans Listmonk, sujet, source avec ses
    variables) et tel que le destinataire le verra (`preview`, avec des valeurs d'exemple)."""
    template = service.find_template(message, language)
    if template is None:
        raise ApiError("not_found", status_code=404)
    sync = (await service.db_template_sync(conn))[message, language]
    shown = preview(template)
    return {
        "message": template.message,
        "language": template.language,
        "name": template.name,
        "subject": template.subject,
        "body": template.body,
        "state": sync.state,
        "synced_at": _iso(sync.synced_at),
        "preview": {"subject": shown.subject, "html": shown.html},
    }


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
