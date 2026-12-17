"""Le serveur de mail Listmonk : son réglage, le test de connexion, la synchronisation des
modèles et l'envoi (epic « Inscription », ticket 97b00ec2).

Ossie n'envoie ses mails que par Listmonk, en messages **transactionnels** (`POST
/api/tx`, documentation officielle relevée le 01/12/2026, listmonk.app/docs/apis) :
- authentification : en-tête `Authorization: token utilisateur:jeton`, la forme même du
  secret de catégorie « listmonk » (ticket 5d38be0c) ;
- destinataire : mode `external`, qui envoie à une adresse sans exiger d'abonné dans
  Listmonk — une personne qui s'inscrit n'en est pas un ;
- modèles : de type `tx`, versionnés dans `messages/<message>.<langue>.html` (première
  ligne : `<!-- sujet : … -->`), poussés par « Synchroniser les modèles » sous le nom
  `ossie-<message>-<langue>` ; les variables arrivent dans `{{ .Tx.Data.* }}`. L'aperçu
  d'un modèle, rempli avec des valeurs d'exemple, est dans `preview.py`.

L'identifiant d'API n'apparaît jamais dans une réponse, un journal ni une erreur : on
ne range que le slug du secret, et on ne relaie de Listmonk que le statut et le motif.
"""

from __future__ import annotations

import hashlib
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from email.utils import formataddr
from pathlib import Path
from typing import Any

import asyncpg
import httpx
import structlog

from ossie_studio.crypto import CryptoService
from ossie_studio.models import Secret, User
from ossie_studio.secretstore.access import db_application_secret
from ossie_studio.secretstore.service import SecretNotFoundError, resolve_secret_value
from ossie_studio.secretstore.targets import SecretTargetRefusedError, http_target

log = structlog.get_logger(__name__)

MESSAGES_DIR = Path(__file__).parent / "messages"
LANGUAGES = ("fr", "en")
FALLBACK_LANGUAGE = "fr"
LISTMONK_CATEGORY = "listmonk"
# Les messages qu'Ossie sait envoyer ; chacun a un fichier par langue.
MESSAGES = (
    "test",
    "confirmation-inscription",
    "compte-existant",
    "reinitialisation-mot-de-passe",
    "connexion-fournisseur-identite",
)
_SUBJECT = re.compile(r"^<!-- sujet : (.+?) -->\n")
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
TIMEOUT_SECONDS = 10.0


class MailError(Exception):
    """Refus nommé : `code` devient `mail_<code>` côté API ; `detail` ne porte jamais
    de secret (statut et motif renvoyés par Listmonk au plus)."""

    def __init__(self, code: str, status: int = 400, **detail: Any) -> None:
        super().__init__(code)
        self.code = code
        self.status = status
        self.detail = detail


@dataclass(frozen=True)
class MailServer:
    enabled: bool = False
    url: str = ""
    secret_slug: str | None = None
    from_email: str = ""
    from_name: str = ""

    def sender(self) -> str:
        """L'expéditeur au format attendu par Listmonk : « Nom <adresse> ». Le nom passe
        par `formataddr`, qui le met entre guillemets s'il le faut : des parenthèses
        nues seraient lues comme un commentaire et retirées (« Ossie (test) » arrivait
        « Ossie »)."""
        return formataddr((self.from_name, self.from_email)) if self.from_name else self.from_email


# --- Réglage -------------------------------------------------------------------------------


async def db_get_server(conn: asyncpg.Connection) -> MailServer:
    row = await conn.fetchrow(
        "SELECT enabled, url, secret_slug, from_email, from_name FROM mail_server WHERE id = 1"
    )
    return MailServer(**dict(row)) if row else MailServer()


def normalized_url(url: str) -> str:
    return url.strip().rstrip("/")


async def db_listmonk_secret(
    conn: asyncpg.Connection, user: User, slug: str, url: str
) -> Secret | None:
    """L'identifiant d'API que `user` peut régler pour l'adresse `url` : un secret
    Listmonk, celui déjà enregistré ou un secret qu'il a le droit de choisir (ticket
    8b109524). None sinon, comme pour un slug inconnu."""
    current = await db_get_server(conn)
    # Choisir l'adresse où part un secret, c'est le choisir (ticket 381fa462) : le secret
    # en place n'est toléré sans droit de le choisir que vers l'adresse enregistrée, sinon
    # il partirait vers un serveur saisi par l'appelant.
    same_url = normalized_url(url) == normalized_url(current.url)
    saved = current.secret_slug if same_url else None
    # Partagé, il ne part que vers ses cibles (faille H4) : refus nommé sinon.
    secret = await db_application_secret(conn, user, slug, saved=saved, target=http_target(url))
    return secret if secret is not None and secret.category == LISTMONK_CATEGORY else None


async def check_server(conn: asyncpg.Connection, server: MailServer, user: User) -> list[str]:
    """Les champs fautifs d'un réglage. Activer exige l'adresse, l'identifiant (un secret
    Listmonk existant, que `user` peut choisir) et l'expéditeur ; désactivé, seul ce qui
    est saisi est contrôlé."""
    errors: list[str] = []
    if server.url and not re.match(r"^https?://[^\s/]+", server.url):
        errors.append("mail_url_invalid")
    if server.from_email and not _EMAIL.match(server.from_email):
        errors.append("mail_from_invalid")
    if server.secret_slug:
        secret = await db_listmonk_secret(conn, user, server.secret_slug, server.url)
        if secret is None:
            errors.append("mail_secret_invalid")
    if server.enabled:
        if not server.url:
            errors.append("mail_url_required")
        if not server.secret_slug:
            errors.append("mail_secret_required")
        if not server.from_email:
            errors.append("mail_from_required")
    return list(dict.fromkeys(errors))


async def db_save_server(
    conn: asyncpg.Connection, server: MailServer, user_id: uuid.UUID | None
) -> None:
    await conn.execute(
        "INSERT INTO mail_server (id, enabled, url, secret_slug, from_email, from_name, "
        "updated_by, updated_at) VALUES (1, $1, $2, $3, $4, $5, $6, now()) "
        "ON CONFLICT (id) DO UPDATE SET enabled = $1, url = $2, secret_slug = $3, "
        "from_email = $4, from_name = $5, updated_by = $6, updated_at = now()",
        server.enabled,
        server.url,
        server.secret_slug,
        server.from_email,
        server.from_name,
        user_id,
    )


# --- Modèles -------------------------------------------------------------------------------


@dataclass(frozen=True)
class Template:
    message: str
    language: str
    subject: str
    body: str

    @property
    def name(self) -> str:
        return f"ossie-{self.message}-{self.language}"

    @property
    def fingerprint(self) -> str:
        return hashlib.sha256(f"{self.subject}\n{self.body}".encode()).hexdigest()


def load_template(message: str, language: str) -> Template:
    text = (MESSAGES_DIR / f"{message}.{language}.html").read_text(encoding="utf-8")
    found = _SUBJECT.match(text)
    if found is None:
        raise ValueError(f"modèle {message}.{language} : ligne de sujet absente")
    return Template(message, language, found.group(1), text[found.end() :])


def all_templates() -> list[Template]:
    return [load_template(m, lang) for m in MESSAGES for lang in LANGUAGES]


def find_template(message: str, language: str) -> Template | None:
    """Le modèle d'un message dans une langue ; None s'il n'existe pas. Seuls les messages
    et les langues connus sont lus : ce qu'on demande ne sert jamais de chemin de fichier."""
    if message not in MESSAGES or language not in LANGUAGES:
        return None
    return load_template(message, language)


# Où en est un modèle dans Listmonk, d'après la dernière synchronisation.
SYNCED = "synced"  # poussé, et le modèle n'a pas changé depuis
OUTDATED = "outdated"  # poussé, mais le modèle a changé depuis : à synchroniser de nouveau
MISSING = "missing"  # jamais poussé


@dataclass(frozen=True)
class TemplateSync:
    state: str
    synced_at: datetime | None = None


async def db_template_sync(conn: asyncpg.Connection) -> dict[tuple[str, str], TemplateSync]:
    """L'état de chaque modèle d'Ossie, par (message, langue), dans l'ordre de `MESSAGES`.
    L'empreinte rangée à la synchronisation dit si le contenu poussé est encore le bon."""
    pushed = {
        (r["message"], r["language"]): r
        for r in await conn.fetch(
            "SELECT message, language, fingerprint, synced_at FROM mail_templates"
        )
    }
    states: dict[tuple[str, str], TemplateSync] = {}
    for template in all_templates():
        row = pushed.get((template.message, template.language))
        if row is None:
            states[template.message, template.language] = TemplateSync(MISSING)
        else:
            state = SYNCED if row["fingerprint"] == template.fingerprint else OUTDATED
            states[template.message, template.language] = TemplateSync(state, row["synced_at"])
    return states


# --- Listmonk ------------------------------------------------------------------------------

HttpFactory = Callable[[], httpx.AsyncClient]


async def _credentials(conn: asyncpg.Connection, crypto: CryptoService, server: MailServer) -> str:
    if not server.secret_slug:
        raise MailError("secret_required")
    try:
        return (
            await resolve_secret_value(
                conn, crypto, server.secret_slug, target=http_target(server.url)
            )
        ).reveal()
    except SecretTargetRefusedError as exc:
        # Partagé, il ne part que vers ses cibles (faille H4). L'envoi peut venir d'une
        # inscription anonyme : le refus nommé (secret, cible) reste dans le journal.
        log.warning("mail_secret_target_refused", secret=exc.slug, target=exc.target)
        raise MailError("secret_invalid") from None
    except SecretNotFoundError:
        raise MailError("secret_invalid") from None


async def _call(
    http: HttpFactory,
    server: MailServer,
    token: str,
    method: str,
    path: str,
    body: dict[str, Any] | None = None,
) -> Any:
    """Un appel authentifié à Listmonk. Trois issues distinctes : la réponse ; refusé
    (`listmonk_refused`, avec le statut et le motif renvoyés) ; injoignable
    (`listmonk_unreachable`). Jamais l'identifiant dans une erreur ni un journal."""
    headers = {"Authorization": f"token {token}"}
    try:
        async with http() as client:
            response = await client.request(
                method, f"{server.url}{path}", headers=headers, json=body, timeout=TIMEOUT_SECONDS
            )
    except httpx.HTTPError as exc:
        log.warning("listmonk_unreachable", url=server.url, error=type(exc).__name__)
        raise MailError("listmonk_unreachable", status=502, url=server.url) from None
    if 300 <= response.status_code < 400:
        # Une redirection (typiquement http → https) n'est pas suivie : un POST redirigé
        # en 301 devient un GET, et l'envoi échouerait. On dit l'adresse à utiliser.
        location = response.headers.get("location", "")
        log.warning("listmonk_redirect", status=response.status_code, location=location)
        target = location.split("/api/")[0] if "/api/" in location else location
        raise MailError("listmonk_redirect", status=502, location=target)
    if response.status_code >= 400:
        reason = _reason(response)
        log.warning("listmonk_refused", status=response.status_code, reason=reason, path=path)
        raise MailError(
            "listmonk_refused", status=502, http_status=response.status_code, reason=reason
        )
    try:
        return response.json()
    except ValueError:
        raise MailError(
            "listmonk_refused",
            status=502,
            http_status=response.status_code,
            reason="réponse illisible",
        ) from None


def _reason(response: httpx.Response) -> str:
    try:
        message = response.json().get("message")
    except (ValueError, AttributeError):
        message = None
    return str(message or response.reason_phrase or "")[:200]


async def test_connection(
    conn: asyncpg.Connection, crypto: CryptoService, http: HttpFactory, server: MailServer
) -> None:
    """Un appel AUTHENTIFIÉ (liste des listes) : un 200 sans identifiant ne prouverait
    rien (écueil vu en développement, bug 90cfaca8)."""
    if not server.url:
        raise MailError("url_required")
    token = await _credentials(conn, crypto, server)
    await _call(http, server, token, "GET", "/api/lists?per_page=1")


async def sync_templates(
    conn: asyncpg.Connection, crypto: CryptoService, http: HttpFactory, server: MailServer
) -> dict[str, int]:
    """Pousse les modèles d'Ossie dans Listmonk : met à jour ceux qui existent (même nom,
    ou identifiant déjà connu), crée les autres. Rejouée, elle ne double rien."""
    if not server.url:
        raise MailError("url_required")
    token = await _credentials(conn, crypto, server)
    listed = await _call(http, server, token, "GET", "/api/templates?no_body=true")
    by_name = {str(t.get("name")): int(t["id"]) for t in (listed.get("data") or []) if "id" in t}
    known = {
        (r["message"], r["language"]): int(r["listmonk_id"])
        for r in await conn.fetch("SELECT message, language, listmonk_id FROM mail_templates")
    }
    existing_ids = set(by_name.values())
    counts = {"created": 0, "updated": 0}
    for template in all_templates():
        body = {
            "name": template.name,
            "type": "tx",
            "subject": template.subject,
            "body": template.body,
        }
        tid = by_name.get(template.name) or known.get((template.message, template.language))
        if tid is not None and tid in existing_ids:
            await _call(http, server, token, "PUT", f"/api/templates/{tid}", body)
            counts["updated"] += 1
        else:
            created = await _call(http, server, token, "POST", "/api/templates", body)
            data = created.get("data")
            tid = int((data[0] if isinstance(data, list) else data)["id"])
            counts["created"] += 1
        await conn.execute(
            "INSERT INTO mail_templates (message, language, listmonk_id, fingerprint, synced_at) "
            "VALUES ($1, $2, $3, $4, now()) ON CONFLICT (message, language) DO UPDATE SET "
            "listmonk_id = $3, fingerprint = $4, synced_at = now()",
            template.message,
            template.language,
            tid,
            template.fingerprint,
        )
    log.info("mail_templates_synced", **counts)
    return counts


async def send(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    http: HttpFactory,
    to: str,
    message: str,
    language: str = FALLBACK_LANGUAGE,
    data: dict[str, Any] | None = None,
    *,
    server: MailServer | None = None,
) -> None:
    """Envoie un message d'Ossie. Refus nommés : serveur désactivé (`disabled`), modèle
    jamais synchronisé (`template_missing`), Listmonk refusé ou injoignable."""
    server = server or await db_get_server(conn)
    if not server.enabled:
        raise MailError("disabled", status=409)
    lang = language if language in LANGUAGES else FALLBACK_LANGUAGE
    tid = await conn.fetchval(
        "SELECT listmonk_id FROM mail_templates WHERE message = $1 AND language = $2", message, lang
    )
    if tid is None:
        raise MailError("template_missing", status=409, message=message, language=lang)
    token = await _credentials(conn, crypto, server)
    await _call(
        http,
        server,
        token,
        "POST",
        "/api/tx",
        {
            "subscriber_mode": "external",
            "subscriber_emails": [to],
            "template_id": int(tid),
            "from_email": server.sender(),
            "data": data or {},
            "content_type": "html",
        },
    )
    log.info("mail_sent", message=message, language=lang)


def is_email(value: str) -> bool:
    return bool(_EMAIL.match(value.strip()))
