from __future__ import annotations

import asyncio
import base64
import binascii
from typing import Annotated

import structlog
from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict

from ossie_studio.api.common import SecretsRead, SecretsWrite
from ossie_studio.audit.service import CREATED, DELETED, UPDATED, audited
from ossie_studio.crypto import CryptoService, SecretValue
from ossie_studio.deps import ConnDep, get_crypto
from ossie_studio.errors import ApiError
from ossie_studio.models import Secret
from ossie_studio.secretstore.categories import (
    SECRET_CATEGORIES,
    SECRET_CATEGORY_INPUTS,
    is_known_category,
)
from ossie_studio.secretstore.forms import combined_value, validate_new_secret, validate_value
from ossie_studio.secretstore.service import (
    SecretNotFoundError,
    SecretSlugTakenError,
    db_create_secret,
    db_delete_secret,
    db_get_secret,
    db_list_secrets,
    db_list_secrets_by_category,
    db_replace_secret_value,
    db_update_secret_label,
)
from ossie_studio.secretstore.usages import (
    db_count_secret_usages,
    db_list_secret_usages,
    db_reset_status_for_secret,
)

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/api/secrets")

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


def _payload(secret: Secret) -> dict[str, object]:
    # La valeur n'est jamais renvoyée, ni chiffrée ni claire.
    return {
        "slug": secret.slug,
        "label": secret.label,
        "category": secret.category,
        "updated_at": secret.updated_at.isoformat(),
    }


@router.get("")
async def list_secrets(conn: ConnDep, _: SecretsRead, category: str = "") -> dict[str, object]:
    # Filtre optionnel par catégorie (pour alimenter les listes déroulantes des
    # popups de connexion) ; catégorie inconnue → refus explicite.
    if category.strip():
        if not is_known_category(category):
            raise ApiError("secret_category_unknown", status_code=400, category=category)
        secrets = await db_list_secrets_by_category(conn, category)
    else:
        secrets = await db_list_secrets(conn)
    rows = [{**_payload(s), "used_by": await db_count_secret_usages(conn, s.slug)} for s in secrets]
    return {
        "secrets": rows,
        "categories": SECRET_CATEGORIES,
        "category_inputs": SECRET_CATEGORY_INPUTS,
    }


@router.post("", status_code=201)
async def create_secret(
    conn: ConnDep, crypto: CryptoDep, user: SecretsWrite, body: SecretCreate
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
        async with audited(
            conn, user, CREATED, "secret", slug, body.label.strip(), {"category": body.category}
        ):
            secret = await db_create_secret(
                conn, slug, body.label.strip(), body.category, crypto.encrypt(SecretValue(value))
            )
    except SecretSlugTakenError:
        raise ApiError("secret_slug_taken", status_code=409, slug=slug) from None
    log.info("secret_created", slug=slug, category=body.category, verified=bool(verified))
    return {**_payload(secret), **verified}


@router.put("/{slug}/value")
async def replace_value(
    conn: ConnDep, crypto: CryptoDep, user: SecretsWrite, slug: str, body: SecretValueBody
) -> dict[str, object]:
    current = await db_get_secret(conn, slug)
    if current is None:
        raise ApiError("secret_not_found", status_code=404, slug=slug)
    value, errors = combined_value(current.category, body.username, body.value)
    errors = errors or validate_value(value)
    if errors:
        raise ApiError("invalid_request", status_code=400, fields=errors)
    try:
        async with audited(
            conn, user, UPDATED, "secret", slug, detail={"change": "value_replaced"}
        ) as entry:
            secret = await db_replace_secret_value(
                conn, slug, crypto.encrypt(SecretValue(value))
            )
            reset = await db_reset_status_for_secret(conn, slug)
            entry.object_label = secret.label
    except SecretNotFoundError:
        raise ApiError("secret_not_found", status_code=404, slug=slug) from None
    log.info("secret_value_replaced", slug=slug, usages_reset=reset)
    return _payload(secret)


@router.put("/{slug}/label")
async def update_label(
    conn: ConnDep, user: SecretsWrite, slug: str, body: SecretLabelBody
) -> dict[str, object]:
    if not body.label.strip():
        raise ApiError("invalid_request", status_code=400, fields=["label_required"])
    try:
        async with audited(
            conn, user, UPDATED, "secret", slug, body.label.strip(), {"change": "label"}
        ):
            secret = await db_update_secret_label(conn, slug, body.label.strip())
    except SecretNotFoundError:
        raise ApiError("secret_not_found", status_code=404, slug=slug) from None
    return _payload(secret)


@router.delete("/{slug}", status_code=204)
async def delete_secret(conn: ConnDep, user: SecretsWrite, slug: str) -> None:
    # Supprimer un secret utilisé casserait silencieusement les objets qui le
    # désignent : on refuse, en disant combien l'utilisent.
    usages = await db_list_secret_usages(conn, slug)
    if usages:
        raise ApiError("secret_in_use", status_code=409, slug=slug, count=len(usages))
    async with audited(conn, user, DELETED, "secret", slug) as entry:
        deleted = await db_delete_secret(conn, slug)
        entry.skip = not deleted
    if not deleted:
        raise ApiError("secret_not_found", status_code=404, slug=slug)
    log.info("secret_deleted", slug=slug)
