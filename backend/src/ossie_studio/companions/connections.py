"""Connexions de modèles (epic « Compagnons — lot 3 », ticket 4c851115).

Une connexion est ce que les moteurs du compagnon (Claude, puis « OpenAI et
compatibles ») utiliseront pour parler à un modèle : un protocole (`anthropic` ou
`openai`, le moteur s'en déduit), une adresse, une clé commune et/ou des clés
personnelles permises, les modèles autorisés pour la clé commune, et deux réglages
pour une passerelle (l'en-tête d'identité, le lien vers sa console).

La clé commune est un secret **sans propriétaire et non partagé**, de la catégorie
`KEY_CATEGORY` : le serveur le crée avec la connexion, en remplace la valeur quand
l'administrateur en saisit une autre, et le supprime avec la connexion. Aucune personne
ne le choisit ; aucune route ne rend sa valeur. Ce module ne lit jamais la valeur : il ne
fait que l'écrire, chiffrée.

Le moteur Claude s'en sert (ticket 9ab86ed6) : tout choix de la clé d'une personne passe
par `resolve_connection_key`, et la liste des connexions qu'elle peut utiliser — celle du
sélecteur du volet comme celle du refus côté serveur — par `resolve_usable_connections`.
Ce sont les deux seuls points où la clé personnelle (ticket cbcd24b2) se branche.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import urlsplit

import asyncpg
import structlog

from ossie_studio.crypto import CryptoService, DecryptionFailedError, SecretValue
from ossie_studio.secretstore.service import (
    SecretNotFoundError,
    db_create_secret,
    db_replace_secret_value,
    db_update_secret_label,
    resolve_secret_value,
)
from ossie_studio.secretstore.targets import SecretTargetRefusedError, http_target

log = structlog.get_logger(__name__)

ANTHROPIC = "anthropic"
OPENAI = "openai"
PROTOCOLS: tuple[str, ...] = (ANTHROPIC, OPENAI)

# Catégorie du secret qui porte la clé commune (`secretstore/categories.py`).
KEY_CATEGORY = "companion_connection_key"
# Catégorie du secret qui porte la clé personnelle d'une personne sur une connexion
# (ticket cbcd24b2, `personal_keys.py`). Déclarée ici, et non dans `personal_keys.py`,
# parce que la suppression d'une connexion l'emporte (`db_delete_connection`) et que
# `personal_keys.py` importe déjà ce module.
PERSONAL_KEY_CATEGORY = "companion_personal_key"

# Bornes de saisie, rendues à l'écran avec la liste (`limits`).
LABEL_MAX = 80
URL_MAX = 500
KEY_MAX = 4096
MODEL_MAX = 200
MODELS_MAX = 500
HEADER_MAX = 100

# Refus de saisie, nommés pour l'écran (clés i18n `fields.<code>`).
FIELD_LABEL_REQUIRED = "companion_connection_label_required"
FIELD_LABEL_TOO_LONG = "companion_connection_label_too_long"
FIELD_PROTOCOL_INVALID = "companion_connection_protocol_invalid"
FIELD_URL_REQUIRED = "companion_connection_url_required"
FIELD_URL_INVALID = "companion_connection_url_invalid"
FIELD_KEY_INVALID = "companion_connection_key_invalid"
FIELD_KEY_OR_PERSONAL = "companion_connection_key_or_personal_required"
FIELD_KEY_REENTER = "companion_connection_key_reenter"
FIELD_MODEL_INVALID = "companion_connection_model_invalid"
FIELD_MODELS_TOO_MANY = "companion_connection_models_too_many"
FIELD_HEADER_INVALID = "companion_connection_header_invalid"
FIELD_PORTAL_INVALID = "companion_connection_portal_invalid"

# Un nom d'en-tête HTTP ordinaire (lettres, chiffres, tirets).
_HEADER_NAME = re.compile(r"^[a-z0-9][a-z0-9-]*$")
# En-têtes que les moteurs posent eux-mêmes : l'identifiant d'une personne n'y va pas.
_RESERVED_HEADERS = frozenset(
    {
        "authorization",
        "proxy-authorization",
        "x-api-key",
        "api-key",
        "anthropic-version",
        "anthropic-beta",
        "openai-organization",
        "openai-project",
        "content-type",
        "content-length",
        "content-encoding",
        "transfer-encoding",
        "accept",
        "accept-encoding",
        "host",
        "connection",
        "cookie",
        "user-agent",
    }
)
# Une clé d'API est une suite de caractères ASCII visibles, sans espace.
_KEY_FORM = re.compile(r"^[\x21-\x7e]+$")


class ConnectionLabelTakenError(Exception):
    """Une autre connexion porte déjà ce libellé (à la casse et aux espaces près)."""


@dataclass(frozen=True)
class ConnectionInput:
    """La saisie de l'écran, nettoyée. `key` : une nouvelle clé commune ; None, celle en
    place est gardée (ou il n'y en a pas). `remove_key` : retirer la clé en place."""

    label: str
    protocol: str
    base_url: str
    personal_keys: bool
    models: tuple[str, ...]
    identity_header: str
    portal_url: str
    key: str | None = None
    remove_key: bool = False


@dataclass(frozen=True)
class Connection:
    id: uuid.UUID
    label: str
    protocol: str
    base_url: str
    secret_slug: str | None
    personal_keys: bool
    models: tuple[str, ...]
    identity_header: str
    portal_url: str
    created_at: datetime
    updated_at: datetime

    @property
    def has_key(self) -> bool:
        return self.secret_slug is not None

    @classmethod
    def from_row(cls, row: asyncpg.Record) -> Connection:
        return cls(
            id=row["id"],
            label=row["label"],
            protocol=row["protocol"],
            base_url=row["base_url"],
            secret_slug=row["secret_slug"],
            personal_keys=row["personal_keys"],
            models=tuple(row["models"]),
            identity_header=row["identity_header"],
            portal_url=row["portal_url"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )


# --- Saisie ------------------------------------------------------------------------------


def _one_line(text: str) -> str:
    """Sans espaces en trop : ni autour, ni répétés, ni retour à la ligne."""
    return " ".join(text.replace("\x00", "").split())


def clean_base_url(raw: str, protocol: str) -> str:
    """L'adresse telle qu'elle sera enregistrée : sans espaces ni « / » final. En
    `anthropic`, un « /v1 » final est retiré : le moteur Claude ajoute lui-même
    `/v1/messages` à l'adresse, comme `/v1/models` pour la lecture des modèles. En
    `openai`, l'adresse est gardée telle quelle (elle porte d'ordinaire son « /v1 », et
    certains fournisseurs ont un autre chemin)."""
    url = raw.strip().rstrip("/")
    if protocol == ANTHROPIC and url.lower().endswith("/v1"):
        url = url[: -len("/v1")]
    return url


def url_is_valid(url: str) -> bool:
    """Une adresse HTTP ou HTTPS, avec un hôte, sans identifiants, paramètres ni ancre :
    rien de secret ne doit pouvoir s'y glisser, puisqu'elle s'affiche, se journalise et
    part dans l'audit. Les adresses internes (`http://litellm:4000`) sont admises : c'est
    l'administrateur qui les saisit."""
    if not url or len(url) > URL_MAX or any(c.isspace() or ord(c) < 0x20 for c in url):
        return False
    try:
        parts = urlsplit(url)
        _ = parts.port  # lève ValueError sur un port illisible
    except ValueError:
        return False
    return (
        parts.scheme in ("http", "https")
        and bool(parts.hostname)
        and parts.username is None
        and parts.password is None
        and not parts.query
        and not parts.fragment
        and "?" not in url
        and "#" not in url
    )


def clean_models(raw: list[str]) -> tuple[str, ...]:
    """Les noms de modèles, sans espaces autour, sans doublon, dans l'ordre saisi."""
    models = (m.replace("\x00", "").strip() for m in raw)
    return tuple(dict.fromkeys(m for m in models if m))


def clean_connection(
    *,
    label: str,
    protocol: str,
    base_url: str,
    personal_keys: bool,
    models: list[str],
    identity_header: str,
    portal_url: str,
    key: str | None,
    remove_key: bool,
) -> ConnectionInput:
    """La saisie telle qu'elle sera enregistrée. Une clé vide vaut « pas de nouvelle
    clé » : l'écran n'envoie la clé que si l'administrateur en saisit une."""
    cleaned_protocol = protocol.strip().lower()
    cleaned_key = key.strip() if key is not None else None
    return ConnectionInput(
        label=_one_line(label),
        protocol=cleaned_protocol,
        base_url=clean_base_url(base_url, cleaned_protocol),
        personal_keys=personal_keys,
        models=clean_models(models),
        identity_header=identity_header.strip().lower(),
        portal_url=portal_url.strip(),
        key=cleaned_key or None,
        remove_key=remove_key,
    )


def key_is_valid(key: str) -> bool:
    return len(key) <= KEY_MAX and bool(_KEY_FORM.fullmatch(key))


def invalid_fields(wanted: ConnectionInput, before: Connection | None = None) -> list[str]:
    """Ce qui empêche d'enregistrer ; vide = saisie recevable. `before` : la connexion
    modifiée (None à la création)."""
    fields: list[str] = []
    if not wanted.label:
        fields.append(FIELD_LABEL_REQUIRED)
    if len(wanted.label) > LABEL_MAX:
        fields.append(FIELD_LABEL_TOO_LONG)
    if wanted.protocol not in PROTOCOLS:
        fields.append(FIELD_PROTOCOL_INVALID)
    if not wanted.base_url:
        fields.append(FIELD_URL_REQUIRED)
    elif not url_is_valid(wanted.base_url):
        fields.append(FIELD_URL_INVALID)
    if wanted.key is not None and not key_is_valid(wanted.key):
        fields.append(FIELD_KEY_INVALID)
    if not (will_have_key(wanted, before) or wanted.personal_keys):
        fields.append(FIELD_KEY_OR_PERSONAL)
    if key_must_be_reentered(wanted, before):
        fields.append(FIELD_KEY_REENTER)
    if len(wanted.models) > MODELS_MAX:
        fields.append(FIELD_MODELS_TOO_MANY)
    if any(len(m) > MODEL_MAX or not m.isprintable() for m in wanted.models):
        fields.append(FIELD_MODEL_INVALID)
    header = wanted.identity_header
    if header and (
        len(header) > HEADER_MAX
        or not _HEADER_NAME.fullmatch(header)
        or header in _RESERVED_HEADERS
    ):
        fields.append(FIELD_HEADER_INVALID)
    if wanted.portal_url and not url_is_valid(wanted.portal_url):
        fields.append(FIELD_PORTAL_INVALID)
    return fields


def will_have_key(wanted: ConnectionInput, before: Connection | None) -> bool:
    """La connexion aura-t-elle une clé commune une fois la saisie enregistrée ?"""
    if wanted.key is not None:
        return True
    return before is not None and before.has_key and not wanted.remove_key


def key_must_be_reentered(wanted: ConnectionInput, before: Connection | None) -> bool:
    """La clé commune n'est envoyée qu'à l'adresse pour laquelle elle a été saisie :
    changer l'adresse en gardant la clé en place demande de la ressaisir. Sans cela,
    quiconque peut modifier la connexion pourrait faire partir la clé vers une adresse de
    son choix, et la lire, sans l'avoir jamais connue."""
    return (
        before is not None
        and before.has_key
        and not wanted.remove_key
        and wanted.key is None
        and wanted.base_url != before.base_url
    )


# --- Base --------------------------------------------------------------------------------


def _key_label(label: str) -> str:
    return f"Clé commune — {label}"


def _new_key_slug() -> str:
    return f"companion-connection-key-{uuid.uuid4().hex[:16]}"


async def db_list_connections(conn: asyncpg.Connection) -> list[Connection]:
    rows = await conn.fetch("SELECT * FROM companion_connections ORDER BY lower(label), id")
    return [Connection.from_row(row) for row in rows]


async def db_get_connection(
    conn: asyncpg.Connection, connection_id: uuid.UUID
) -> Connection | None:
    row = await conn.fetchrow("SELECT * FROM companion_connections WHERE id = $1", connection_id)
    return Connection.from_row(row) if row is not None else None


async def db_create_connection(
    conn: asyncpg.Connection, crypto: CryptoService, wanted: ConnectionInput
) -> Connection:
    """Crée la connexion, et sa clé commune s'il y en a une, dans une même transaction.
    Lève ConnectionLabelTakenError : l'unicité est tranchée par l'index."""
    async with conn.transaction():
        slug = None
        if wanted.key is not None:
            slug = _new_key_slug()
            await db_create_secret(
                conn,
                slug,
                _key_label(wanted.label),
                KEY_CATEGORY,
                crypto.encrypt(SecretValue(wanted.key)),
            )
        try:
            row = await conn.fetchrow(
                "INSERT INTO companion_connections (label, protocol, base_url, secret_slug, "
                "personal_keys, models, identity_header, portal_url) "
                "VALUES ($1, $2, $3, $4, $5, $6, $7, $8) RETURNING *",
                wanted.label,
                wanted.protocol,
                wanted.base_url,
                slug,
                wanted.personal_keys,
                list(wanted.models),
                wanted.identity_header,
                wanted.portal_url,
            )
        except asyncpg.UniqueViolationError as exc:
            raise ConnectionLabelTakenError from exc
    return Connection.from_row(row)


async def db_update_connection(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    connection_id: uuid.UUID,
    wanted: ConnectionInput,
) -> Connection | None:
    """Rend la connexion modifiée, ou None si elle n'existe plus. Une nouvelle clé
    remplace la valeur du secret en place (ou en crée un) ; une clé retirée part du
    magasin de secrets. Lève ConnectionLabelTakenError."""
    async with conn.transaction():
        row = await conn.fetchrow(
            "SELECT label, secret_slug FROM companion_connections WHERE id = $1 FOR UPDATE",
            connection_id,
        )
        if row is None:
            return None
        slug: str | None = row["secret_slug"]
        kept = slug
        dropped: str | None = None
        if wanted.key is not None:
            encrypted = crypto.encrypt(SecretValue(wanted.key))
            if slug is not None:
                await db_replace_secret_value(conn, slug, encrypted, None)
            else:
                slug = _new_key_slug()
                await db_create_secret(
                    conn, slug, _key_label(wanted.label), KEY_CATEGORY, encrypted
                )
        elif wanted.remove_key and slug is not None:
            dropped, slug = slug, None
        try:
            updated = await conn.fetchrow(
                "UPDATE companion_connections SET label = $2, protocol = $3, base_url = $4, "
                "secret_slug = $5, personal_keys = $6, models = $7, identity_header = $8, "
                "portal_url = $9, updated_at = now() WHERE id = $1 RETURNING *",
                connection_id,
                wanted.label,
                wanted.protocol,
                wanted.base_url,
                slug,
                wanted.personal_keys,
                list(wanted.models),
                wanted.identity_header,
                wanted.portal_url,
            )
        except asyncpg.UniqueViolationError as exc:
            raise ConnectionLabelTakenError from exc
        if dropped is not None:
            await _delete_key(conn, dropped)
        if slug is not None and slug == kept and wanted.label != row["label"]:
            # Le libellé du secret suit celui de la connexion (écran des secrets).
            await db_update_secret_label(conn, slug, _key_label(wanted.label), None)
    return Connection.from_row(updated)


async def db_delete_connection(conn: asyncpg.Connection, connection_id: uuid.UUID) -> str | None:
    """Supprime la connexion, sa clé commune et les clés personnelles qui la visaient ;
    rend son libellé, ou None si elle n'existe plus."""
    async with conn.transaction():
        # Ticket cbcd24b2 : « une connexion supprimée emporte les clés personnelles qui la
        # visaient ». La cascade de la base n'emporte que les lignes de lien
        # (`companion_personal_keys`), pas les secrets qu'elles désignent : ils partent
        # donc ici, avant la connexion, dans la même transaction (supprimer le secret
        # emporte aussi la ligne de lien, par sa clé étrangère). La connexion est
        # verrouillée d'abord : une clé enregistrée au même moment
        # (`personal_keys.db_save_personal_key`, qui la verrouille aussi) passe soit avant
        # (et son secret part ici), soit après (et trouve la connexion supprimée) ; sans
        # ce verrou, son secret pourrait survivre à la connexion, caché de toutes les
        # listes et que plus personne ne pourrait supprimer.
        locked = await conn.fetchval(
            "SELECT true FROM companion_connections WHERE id = $1 FOR UPDATE", connection_id
        )
        if locked is None:
            return None
        await conn.execute(
            "DELETE FROM secrets WHERE category = $2 AND slug IN "
            "(SELECT secret_slug FROM companion_personal_keys WHERE connection_id = $1)",
            connection_id,
            PERSONAL_KEY_CATEGORY,
        )
        row = await conn.fetchrow(
            "DELETE FROM companion_connections WHERE id = $1 RETURNING label, secret_slug",
            connection_id,
        )
        if row is None:
            return None
        if row["secret_slug"] is not None:
            await _delete_key(conn, row["secret_slug"])
    return str(row["label"])


async def _delete_key(conn: asyncpg.Connection, slug: str) -> None:
    """La clé commune ne sert qu'à sa connexion : elle part avec elle. Seul un secret
    de sa catégorie, sans propriétaire, peut partir ainsi."""
    await conn.execute(
        "DELETE FROM secrets WHERE slug = $1 AND category = $2 AND owner_id IS NULL",
        slug,
        KEY_CATEGORY,
    )


# --- Utilisation par une personne (ticket 9ab86ed6) ----------------------------------------


@dataclass(frozen=True)
class ConnectionKey:
    """La clé retenue pour une personne sur une connexion. `personal` : c'est la sienne
    (elle paie et voit les modèles de sa clé) ; sinon la clé commune (modèles autorisés)."""

    value: SecretValue = field(repr=False)
    personal: bool = False


@dataclass(frozen=True)
class UsableConnection:
    """Une connexion qu'une personne peut utiliser, sans sa clé : pour l'écran et le refus."""

    connection: Connection
    personal: bool = False
    # La sélection de la règle de choix qui vaut pour la personne (ticket ecde63ad) ; None :
    # aucune restriction de ce côté (pas de règle, ou « tous les modèles »).
    rule_models: tuple[str, ...] | None = None

    @property
    def allowed_models(self) -> tuple[str, ...] | None:
        """Les modèles qu'elle peut choisir, ou None : tous ceux qu'annonce la connexion ;
        un tuple vide : aucun (la connexion n'est alors pas proposée).
        Avec sa propre clé, la liste autorisée ne s'applique pas (décision de l'epic : un
        administrateur qui veut limiter aussi ceux-là ne permet pas les clés personnelles)."""
        ceiling = None if self.personal or not self.connection.models else self.connection.models
        if self.rule_models is None:
            return ceiling
        if ceiling is None:
            # Clé personnelle (noms saisis dans la règle, décision 7) ou connexion « tous ».
            return self.rule_models
        # Ticket ecde63ad : la règle restreint, elle n'ouvre jamais au-delà du plafond de la
        # connexion (interdit du ticket). Croisé ici, à chaque lecture, et non à
        # l'enregistrement de la règle : un modèle retiré de la connexion après coup sort
        # aussi de la règle.
        return tuple(m for m in ceiling if m in self.rule_models)

    def allows(self, model: str) -> bool:
        """Le modèle peut-il être choisi ? Les noms dépendent de la passerelle : aucun
        préfixe n'est supposé (« claude-bedrock-sonnet » est un nom valable)."""
        if not model or len(model) > MODEL_MAX or not model.isprintable():
            return False
        allowed = self.allowed_models
        return allowed is None or model in allowed


async def resolve_connection_key(
    conn: asyncpg.Connection, crypto: CryptoService, user_id: uuid.UUID, connection: Connection
) -> ConnectionKey | None:
    """La clé utilisée pour cette personne sur cette connexion, ou None : aucune.

    Seul point de choix de la clé (décision 2 du ticket 9ab86ed6) : la clé personnelle de
    la personne si la connexion les permet et qu'elle en a enregistré une — elle prime —,
    sinon la clé commune (« la clé personnelle prime », Gael, 7 décembre 2026). La clé
    personnelle est relue à chaque appel (`resolve_personal_key`) : une permission retirée
    par l'administrateur, ou une adresse changée depuis la saisie, la met hors jeu tout de
    suite, et la clé commune reprend s'il y en a une."""
    # Import local : personal_keys lit les connexions de ce module.
    from ossie_studio.companions.personal_keys import resolve_personal_key

    personal = await resolve_personal_key(conn, crypto, user_id, connection.id)
    if personal is not None:
        return ConnectionKey(personal, personal=True)
    if connection.secret_slug is None:
        return None
    try:
        common = await resolve_secret_value(
            conn, crypto, connection.secret_slug, target=http_target(connection.base_url)
        )
    except SecretTargetRefusedError as exc:
        # La clé commune n'est pas partagée ; si l'admin l'a partagée, elle ne part que
        # vers ses cibles (faille H4) : hors cible, la connexion n'a pas de clé.
        log.warning("companion_connection_key_target_refused", secret=exc.slug, target=exc.target)
        return None
    return ConnectionKey(common)


async def resolve_usable_connections(
    conn: asyncpg.Connection, crypto: CryptoService, user_id: uuid.UUID, protocol: str
) -> list[UsableConnection]:
    """Les connexions de ce protocole que cette personne peut utiliser : celles où une clé
    est retenue pour elle (`resolve_connection_key`). Seule source de la liste, pour le
    sélecteur du volet comme pour le refus côté serveur : ce qui n'y est pas ne s'ouvre pas,
    quoi qu'envoie le navigateur.

    La règle de choix de la personne (ticket ecde63ad) s'applique ici, et non dans l'écran
    ni dans un appelant : une connexion qu'elle ne cite pas n'est pas utilisable, et ses
    modèles sont restreints à sa sélection. Tous les appelants — sélecteur, enregistrement
    du choix, ouverture et chaque tour d'une session, liste des compagnons, et les moteurs
    à venir — en héritent sans rien faire."""
    # Import local, comme personal_keys : choice_rules reste sans dépendance vers ce module.
    from ossie_studio.companions.choice_rules import db_rule_for_user

    rule = await db_rule_for_user(conn, user_id)
    usable: list[UsableConnection] = []
    for connection in await db_list_connections(conn):
        if connection.protocol != protocol:
            continue
        if rule is not None and not rule.cites(connection.id):
            continue
        try:
            key = await resolve_connection_key(conn, crypto, user_id, connection)
        except (DecryptionFailedError, SecretNotFoundError):
            # Une clé illisible (clé maîtresse changée, secret disparu) rend la connexion
            # inutilisable, pas l'écran : sans cela, la liste des compagnons du volet —
            # Copilot compris — tombait en erreur. La trace le dit à l'exploitant.
            log.warning("companion_connection_key_unreadable", connection_id=str(connection.id))
            continue
        if key is None:
            continue
        found = UsableConnection(
            connection,
            personal=key.personal,
            rule_models=rule.models_for(connection.id) if rule is not None else None,
        )
        # Sélection de la règle sans aucun modèle commun avec le plafond : rien à choisir,
        # la connexion n'est pas proposée (plutôt qu'un sélecteur de modèles vide).
        if found.allowed_models != ():
            usable.append(found)
    return usable
