"""Les secrets : ceux de l'administrateur, et ceux de chacun (ticket 8b109524).

- `/api/secrets` : les secrets **sans propriétaire**, gérés par l'administrateur des
  secrets (`secrets:read` / `secrets:write`), qui peut partager un secret avec tout le
  monde (`PUT …/{slug}/shared`). Seul l'administrateur de l'instance dit où un secret
  partagé peut partir (`PUT …/{slug}/targets`, failles H4 et H11). Le secret d'une
  personne y répond comme un slug inconnu.
- `/api/me/secrets` : « Mes secrets », pour toute personne connectée, sans capacité. Elle
  crée, voit, modifie et supprime **ses** secrets ; celui d'un autre, ou de
  l'administrateur, y répond comme un slug inconnu.
- `/api/me/secrets/choices` : ce qu'un écran propose au choix — les secrets de la
  personne, les secrets partagés et, pour l'administrateur, les secrets sans propriétaire
  (`secretstore/access.py`).

La valeur d'un secret n'est jamais renvoyée, partagé ou non. Chaque changement est une
ligne du journal d'audit, sans la valeur.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import uuid
from typing import Annotated, Literal

import asyncpg
import structlog
from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from ossie_studio.api.common import AdminUser, CurrentUser, SecretsRead, SecretsWrite
from ossie_studio.audit.service import CREATED, DELETED, UPDATED, audited
from ossie_studio.crypto import CryptoService, SecretValue
from ossie_studio.deps import ConnDep, get_crypto
from ossie_studio.errors import ApiError
from ossie_studio.imports.rest import SECRET_AUTH
from ossie_studio.imports.secret_citations import db_imports_citing
from ossie_studio.models import Secret, User
from ossie_studio.profiles.service import load_capabilities
from ossie_studio.secretstore.access import (
    db_list_selectable_secrets,
    is_sharing_unsettled,
    secret_actor,
)
from ossie_studio.secretstore.categories import (
    PERSONAL_CATEGORIES,
    SECRET_CATEGORIES,
    SECRET_CATEGORY_INPUTS,
    UNLISTED_CATEGORIES,
    is_known_category,
    is_personal_category,
)
from ossie_studio.secretstore.forms import combined_value, validate_new_secret, validate_value
from ossie_studio.secretstore.service import (
    SecretNotFoundError,
    SecretSlugTakenError,
    db_create_secret,
    db_delete_secret,
    db_get_owned_secret,
    db_list_secrets,
    db_replace_secret_value,
    db_set_secret_shared,
    db_set_secret_targets,
    db_update_secret_label,
)
from ossie_studio.secretstore.targets import MAX_TARGETS, normalized_targets
from ossie_studio.secretstore.usage_targets import db_usage_targets
from ossie_studio.secretstore.usages import (
    db_count_secret_usages,
    db_list_secret_usages,
    db_reset_status_for_secret,
)
from ossie_studio.spaces.service import list_visible_spaces

log = structlog.get_logger(__name__)

# Les secrets sans propriétaire (administrateur) et les secrets de chacun.
router = APIRouter(prefix="/api/secrets")
my_router = APIRouter(prefix="/api/me/secrets")

CryptoDep = Annotated[CryptoService, Depends(get_crypto)]


def _opened_key_value(body: SecretCreate) -> str:
    """Valeur d'un secret « keyfile » : la clé privée ouverte. Le fichier arrive
    en base64 ; la phrase de passe sert à l'ouvrir et n'est pas conservée.
    Le fichier est facultatif (dc22b381) : sans lui, la valeur saisie (mot de
    passe ou jeton d'accès programmatique Snowflake) est stockée telle quelle, et
    le moteur choisit la méthode d'authentification d'après la forme du secret."""
    from ossie_studio.databases.base import DbEngineError
    from ossie_studio.databases.keys import open_private_key

    if not body.key_file:
        if not body.value:
            raise ApiError("invalid_request", status_code=400, fields=["key_file_required"])
        return body.value
    try:
        pem = base64.b64decode(body.key_file, validate=True)
    except (binascii.Error, ValueError):
        raise ApiError("db_key_rejected", status_code=400) from None
    try:
        return open_private_key(pem, body.passphrase)
    except DbEngineError:
        raise ApiError("db_key_rejected", status_code=400) from None


class SecretCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    slug: str = ""
    label: str = ""
    category: str = ""
    value: str = ""
    # Catégories « keyfile » (Snowflake) : la valeur vient d'un fichier de clé
    # privée (base64) et d'une phrase de passe facultative, ouverte ici — c'est
    # la clé ouverte qui est stockée, la phrase de passe n'est pas conservée.
    # Sans fichier, `value` (mot de passe ou jeton) est stockée à la place.
    key_file: str = ""
    passphrase: str = ""
    # Catégories « user_token » (Listmonk, ticket 5d38be0c) : l'utilisateur d'API ;
    # `value` porte alors le jeton.
    username: str = ""
    # Facultatif : éprouver une connexion avec ce secret avant de l'enregistrer.
    # En échec, rien n'est stocké — un secret faux ne doit pas survivre au test.
    verify: SecretVerify | None = None


async def _verified_identity(category: str, value: str, verify: SecretVerify) -> dict[str, str]:
    from ossie_studio.databases.base import VERIFY_TIMEOUT_SECONDS, DbEngineError
    from ossie_studio.databases.registry import get_engine, is_known_engine

    if not is_known_engine(verify.engine):
        raise ApiError("invalid_request", status_code=400, fields=["engine_invalid"])
    engine = get_engine(verify.engine)
    if engine.form_spec().secret_category != category:
        raise ApiError("db_connection_secret_invalid", status_code=400)
    try:
        identity = await asyncio.wait_for(
            engine.verify(dict(verify.params), value), timeout=VERIFY_TIMEOUT_SECONDS + 2
        )
    except DbEngineError as exc:
        raise ApiError(exc.code, status_code=400) from None
    except TimeoutError:
        raise ApiError("db_host_unreachable", status_code=400) from None
    return {"identity": identity.username, "server_version": identity.server_version}


class SecretVerify(BaseModel):
    """Connexion à éprouver avant d'enregistrer le secret (0d575422) : la popup
    d'une connexion de base envoie le moteur et les paramètres déjà saisis."""

    model_config = ConfigDict(extra="forbid")
    engine: str = ""
    params: dict[str, str] = {}


class SecretValueBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: str = ""
    # Catégories « user_token » : l'utilisateur d'API, redemandé avec le jeton.
    username: str = ""


class SecretLabelBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str = ""


class SecretSharedBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    shared: bool


class SecretTargetsBody(BaseModel):
    """Les cibles autorisées d'un secret partagé, telles que l'administrateur les saisit :
    adresses http(s) (réduites à leur origine) ou `hôte:port` d'une base."""

    model_config = ConfigDict(extra="forbid")
    targets: list[str] = Field(default_factory=list, max_length=MAX_TARGETS)


def _payload(secret: Secret) -> dict[str, object]:
    # La valeur n'est jamais renvoyée, ni chiffrée ni claire.
    return {
        "slug": secret.slug,
        "label": secret.label,
        "category": secret.category,
        "updated_at": secret.updated_at.isoformat(),
        # Partagé avec tout le monde par l'administrateur (jamais le secret d'une personne).
        "shared": secret.shared is True,
        # Décision de Gael (ticket 1491e6ba) : un secret d'import dont le partage n'a jamais
        # été réglé ne sert plus les imports des autres personnes ; la page Secrets le marque
        # pour que l'administrateur règle son partage. Les autres catégories ne servent que
        # des objets de l'application, que le partage ne concerne pas.
        "sharing_unsettled": is_sharing_unsettled(secret) and secret.category in SECRET_AUTH,
        # Faille H4 : partagé, le secret ne part que vers ces cibles (secret sans
        # propriétaire seulement ; celui d'une personne n'en a pas).
        "allowed_targets": list(secret.allowed_targets) if secret.owner_id is None else [],
    }


def _owner_detail(owner_id: uuid.UUID | None) -> dict[str, object]:
    """Ce que le journal d'audit ajoute pour le secret d'une personne."""
    return {"personal": True} if owner_id is not None else {}


def _require_known_category(category: str) -> None:
    if category.strip() and not is_known_category(category):
        raise ApiError("secret_category_unknown", status_code=400, category=category)


# Les gestes sont les mêmes pour l'administrateur (`owner_id` nul : les secrets sans
# propriétaire) et pour chacun (`owner_id` : les siens). Le secret d'un autre propriétaire
# répond comme un slug inconnu.


async def _create(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    user: User,
    body: SecretCreate,
    owner_id: uuid.UUID | None,
) -> dict[str, object]:
    slug = body.slug.strip()
    # Pour une catégorie « keyfile », la valeur stockée est la clé ouverte.
    if SECRET_CATEGORY_INPUTS.get(body.category) == "keyfile":
        value = _opened_key_value(body)
    else:
        value = body.value
    value, pair_errors = combined_value(body.category, body.username, value)
    # Un champ de la paire manquant : son code, pas « valeur obligatoire » en double.
    errors = pair_errors or validate_new_secret(slug, body.label, body.category, value)
    if errors:
        raise ApiError("invalid_request", status_code=400, fields=errors)
    verified: dict[str, str] = {}
    if body.verify is not None:
        verified = await _verified_identity(body.category, value, body.verify)
    try:
        # Jamais la valeur dans l'audit : le slug, le libellé et la catégorie.
        detail = {"category": body.category, **_owner_detail(owner_id)}
        async with audited(conn, user, CREATED, "secret", slug, body.label.strip(), detail):
            secret = await db_create_secret(
                conn,
                slug,
                body.label.strip(),
                body.category,
                crypto.encrypt(SecretValue(value)),
                owner_id,
            )
    except SecretSlugTakenError:
        # Le slug est unique dans toute la table : le refus ne dit rien d'autre du secret
        # qui le porte (ni propriétaire, ni libellé, ni catégorie).
        raise ApiError("secret_slug_taken", status_code=409, slug=slug) from None
    log.info(
        "secret_created",
        slug=slug,
        category=body.category,
        verified=bool(verified),
        personal=owner_id is not None,
    )
    return {**_payload(secret), **verified}


async def _replace_value(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    user: User,
    slug: str,
    body: SecretValueBody,
    owner_id: uuid.UUID | None,
) -> dict[str, object]:
    current = await db_get_owned_secret(conn, slug, owner_id)
    if current is None:
        raise ApiError("secret_not_found", status_code=404, slug=slug)
    value, errors = combined_value(current.category, body.username, body.value)
    errors = errors or validate_value(value)
    if errors:
        raise ApiError("invalid_request", status_code=400, fields=errors)
    try:
        detail = {"change": "value_replaced", **_owner_detail(owner_id)}
        async with audited(conn, user, UPDATED, "secret", slug, detail=detail) as entry:
            secret = await db_replace_secret_value(
                conn, slug, crypto.encrypt(SecretValue(value)), owner_id
            )
            reset = await db_reset_status_for_secret(conn, slug)
            entry.object_label = secret.label
    except SecretNotFoundError:
        raise ApiError("secret_not_found", status_code=404, slug=slug) from None
    log.info("secret_value_replaced", slug=slug, usages_reset=reset)
    return _payload(secret)


async def _update_label(
    conn: asyncpg.Connection,
    user: User,
    slug: str,
    body: SecretLabelBody,
    owner_id: uuid.UUID | None,
) -> dict[str, object]:
    if not body.label.strip():
        raise ApiError("invalid_request", status_code=400, fields=["label_required"])
    try:
        detail = {"change": "label", **_owner_detail(owner_id)}
        async with audited(conn, user, UPDATED, "secret", slug, body.label.strip(), detail):
            secret = await db_update_secret_label(conn, slug, body.label.strip(), owner_id)
    except SecretNotFoundError:
        raise ApiError("secret_not_found", status_code=404, slug=slug) from None
    return _payload(secret)


async def _delete(
    conn: asyncpg.Connection, user: User, slug: str, owner_id: uuid.UUID | None
) -> None:
    # Le secret d'un autre propriétaire : introuvable, avant de rien dire de ses usages.
    if await db_get_owned_secret(conn, slug, owner_id) is None:
        raise ApiError("secret_not_found", status_code=404, slug=slug)
    # Supprimer un secret utilisé casserait silencieusement les objets qui le
    # désignent : on refuse, en disant combien l'utilisent.
    usages = await db_list_secret_usages(conn, slug)
    if usages:
        raise ApiError("secret_in_use", status_code=409, slug=slug, count=len(usages))
    async with audited(
        conn, user, DELETED, "secret", slug, detail=_owner_detail(owner_id)
    ) as entry:
        deleted = await db_delete_secret(conn, slug, owner_id)
        entry.skip = not deleted
    if not deleted:
        raise ApiError("secret_not_found", status_code=404, slug=slug)
    log.info("secret_deleted", slug=slug)


# --- L'administrateur : les secrets sans propriétaire ------------------------------------


async def _with_citing_imports(
    conn: asyncpg.Connection, user: User, rows: list[dict[str, object]]
) -> None:
    """Pour un secret au partage jamais réglé, les imports publiés qui le citent (ticket
    666d7d9a, décision A de Gael du ticket 1491e6ba) : l'administrateur sait, avant tout
    refus, quels imports attendent le réglage du partage. Lus dans l'index des documents
    (`imports/secret_citations.py`). Seuls ceux des espaces qu'il voit sont nommés
    (`cited_by` : espace, branche, cible, import) ; les autres sont seulement comptés
    (`cited_elsewhere`)."""
    unsettled = [str(row["slug"]) for row in rows if row["sharing_unsettled"]]
    citing = await db_imports_citing(conn, unsettled)
    if not citing:
        return
    visible = {space.id for space in await list_visible_spaces(conn, user)}
    for row in rows:
        found = citing.get(str(row["slug"]), [])
        if found:
            row["cited_by"] = [c.payload() for c in found if c.space_id in visible]
            row["cited_elsewhere"] = sum(1 for c in found if c.space_id not in visible)


@router.get("")
async def list_secrets(conn: ConnDep, user: SecretsRead, category: str = "") -> dict[str, object]:
    # Filtre optionnel par catégorie ; catégorie inconnue → refus explicite.
    _require_known_category(category)
    secrets = await db_list_secrets(conn, None, category.strip())
    rows = [{**_payload(s), "used_by": await db_count_secret_usages(conn, s.slug)} for s in secrets]
    await _with_citing_imports(conn, user, rows)
    return {
        "secrets": rows,
        "categories": SECRET_CATEGORIES,
        "category_inputs": SECRET_CATEGORY_INPUTS,
    }


@router.post("", status_code=201)
async def create_secret(
    conn: ConnDep, crypto: CryptoDep, user: SecretsWrite, body: SecretCreate
) -> dict[str, object]:
    return await _create(conn, crypto, user, body, None)


@router.put("/{slug}/value")
async def replace_value(
    conn: ConnDep, crypto: CryptoDep, user: SecretsWrite, slug: str, body: SecretValueBody
) -> dict[str, object]:
    return await _replace_value(conn, crypto, user, slug, body, None)


@router.put("/{slug}/label")
async def update_label(
    conn: ConnDep, user: SecretsWrite, slug: str, body: SecretLabelBody
) -> dict[str, object]:
    return await _update_label(conn, user, slug, body, None)


@router.put("/{slug}/shared")
async def set_shared(
    conn: ConnDep, user: SecretsWrite, slug: str, body: SecretSharedBody
) -> dict[str, object]:
    """Partage un secret sans propriétaire avec tout le monde, ou retire ce partage.
    Partagé : toute personne connectée peut le choisir, sans jamais voir sa valeur.
    Retiré : il redevient réservé à l'administrateur, et les usages faits au nom d'une
    autre personne répondent par une erreur explicite à leur utilisation suivante.

    Partagé, il ne part que vers ses cibles (faille H4). Pour que le partage ne coupe pas
    ce qui marche, il garde les cibles des objets de l'application qui le désignent déjà
    (`usage_targets.db_usage_targets`) ; celles des imports, cités dans des fichiers que
    n'importe qui peut écrire, se posent à la main."""
    current = await db_get_owned_secret(conn, slug, None)
    if current is None:
        raise ApiError("secret_not_found", status_code=404, slug=slug)
    try:
        detail = {"change": "shared" if body.shared else "unshared"}
        async with audited(conn, user, UPDATED, "secret", slug, detail=detail) as entry:
            secret = await db_set_secret_shared(conn, slug, body.shared)
            entry.object_label = secret.label
            if body.shared and current.shared is not True:
                kept = list(secret.allowed_targets)
                targets = kept + [t for t in await db_usage_targets(conn, slug) if t not in kept]
                if targets != kept:
                    secret = await db_set_secret_targets(conn, slug, targets)
                    entry.detail["targets"] = targets
    except SecretNotFoundError:
        raise ApiError("secret_not_found", status_code=404, slug=slug) from None
    log.info("secret_sharing_changed", slug=slug, shared=body.shared)
    return _payload(secret)


@router.put("/{slug}/targets")
async def set_targets(
    conn: ConnDep, user: AdminUser, slug: str, body: SecretTargetsBody
) -> dict[str, object]:
    """Pose les cibles autorisées d'un secret sans propriétaire (faille H4,
    `secretstore/targets.py`) : partagé, il ne part que vers elles, au choix comme à chaque
    envoi, pour tout le monde. Réservé à l'administrateur de l'instance (faille H11) : avec
    `secrets:write`, un profil délégué ajoutait son hôte, puis y envoyait le secret.
    La liste remplace la précédente ; vide, le secret partagé ne
    part plus nulle part. Une saisie qui n'est ni une adresse http(s) ni `hôte:port` est
    refusée en la nommant, rien n'est écrit."""
    targets, refused = normalized_targets(body.targets)
    if refused:
        raise ApiError("secret_target_invalid", status_code=400, target=refused[0])
    try:
        detail = {"change": "targets", "targets": targets}
        async with audited(conn, user, UPDATED, "secret", slug, detail=detail) as entry:
            secret = await db_set_secret_targets(conn, slug, targets)
            entry.object_label = secret.label
    except SecretNotFoundError:
        raise ApiError("secret_not_found", status_code=404, slug=slug) from None
    log.info("secret_targets_changed", slug=slug, targets=targets)
    return _payload(secret)


@router.delete("/{slug}", status_code=204)
async def delete_secret(conn: ConnDep, user: SecretsWrite, slug: str) -> None:
    await _delete(conn, user, slug, None)


# --- Chacun : « Mes secrets » --------------------------------------------------------------


@my_router.get("")
async def list_my_secrets(conn: ConnDep, user: CurrentUser) -> dict[str, object]:
    secrets = await db_list_secrets(conn, user.id)
    return {
        # Sans les clés personnelles de modèles : elles se gèrent ailleurs (ticket
        # cbcd24b2, `UNLISTED_CATEGORIES`).
        "secrets": [_payload(s) for s in secrets if s.category not in UNLISTED_CATEGORIES],
        # Les seules catégories qu'une personne peut posséder (`PERSONAL_CATEGORIES`).
        "categories": {slug: SECRET_CATEGORIES[slug] for slug in PERSONAL_CATEGORIES},
        "category_inputs": {slug: SECRET_CATEGORY_INPUTS[slug] for slug in PERSONAL_CATEGORIES},
    }


@my_router.get("/choices")
async def list_secret_choices(
    conn: ConnDep,
    user: CurrentUser,
    category: str = "",
    usage: Literal["person", "application"] = "person",
) -> dict[str, object]:
    """Les secrets qu'un écran propose au choix. `usage` : « person » pour un usage fait
    au nom de la personne (les siens, les secrets partagés et, pour l'administrateur, les
    secrets sans propriétaire) ; « application » pour un objet réglé en administration,
    qui ne prend qu'un secret sans propriétaire (les mêmes, sans les siens)."""
    _require_known_category(category)
    actor = await secret_actor(conn, user)
    secrets = await db_list_selectable_secrets(
        conn, actor, category.strip(), personal=usage == "person"
    )
    return {
        # Jamais une clé personnelle de modèle : elle ne sert qu'à sa connexion (ticket
        # cbcd24b2, `UNLISTED_CATEGORIES`).
        "secrets": [
            {**_payload(s), "mine": s.owner_id is not None}
            for s in secrets
            if s.category not in UNLISTED_CATEGORIES
        ],
        "categories": SECRET_CATEGORIES,
        "category_inputs": SECRET_CATEGORY_INPUTS,
    }


@my_router.post("", status_code=201)
async def create_my_secret(
    conn: ConnDep, crypto: CryptoDep, user: CurrentUser, body: SecretCreate
) -> dict[str, object]:
    if is_known_category(body.category) and not is_personal_category(body.category):
        raise ApiError("invalid_request", status_code=400, fields=["secret_category_not_personal"])
    # Ticket 3f0e7a70 : `verify` fait ouvrir au serveur une connexion vers l'adresse saisie
    # (balayage du réseau interne, essai d'identifiants). Éprouver une connexion est un
    # geste de gestion des connexions : `connections:write`, comme les routes de connexion.
    if body.verify is not None and "connections:write" not in await load_capabilities(conn, user):
        raise ApiError("forbidden", status_code=403)
    return await _create(conn, crypto, user, body, user.id)


@my_router.put("/{slug}/value")
async def replace_my_value(
    conn: ConnDep, crypto: CryptoDep, user: CurrentUser, slug: str, body: SecretValueBody
) -> dict[str, object]:
    return await _replace_value(conn, crypto, user, slug, body, user.id)


@my_router.put("/{slug}/label")
async def update_my_label(
    conn: ConnDep, user: CurrentUser, slug: str, body: SecretLabelBody
) -> dict[str, object]:
    return await _update_label(conn, user, slug, body, user.id)


@my_router.delete("/{slug}", status_code=204)
async def delete_my_secret(conn: ConnDep, user: CurrentUser, slug: str) -> None:
    await _delete(conn, user, slug, user.id)
