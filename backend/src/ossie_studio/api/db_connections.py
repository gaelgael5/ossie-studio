from __future__ import annotations

import asyncio
import uuid
from typing import Annotated

import asyncpg
import structlog
from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict

from ossie_studio.api.common import ConnectionsRead, ConnectionsWrite
from ossie_studio.api.connection_kinds import engine_kinds
from ossie_studio.api.connections import declared_space, owner_of, spaces_payload
from ossie_studio.audit.service import (
    CREATED,
    DELETED,
    UPDATED,
    audited,
    audited_secret_removal,
)
from ossie_studio.connections import ownership, personal
from ossie_studio.connections.usage import refuse_if_cited
from ossie_studio.crypto import CryptoService, SecretValue
from ossie_studio.databases.base import VERIFY_TIMEOUT_SECONDS, DbEngineError, DbIdentity
from ossie_studio.databases.keys import keyfile_secret_value
from ossie_studio.databases.registry import (
    connection_details,
    entered_params,
    get_engine,
    is_known_engine,
)
from ossie_studio.databases.salesforce import ENGINE as SALESFORCE
from ossie_studio.databases.salesforce import MODE_USER
from ossie_studio.databases.salesforce_service import db_delete_token_secret
from ossie_studio.databases.saved import check_saved_db_connection, saved_structure
from ossie_studio.databases.service import (
    DbConnectionDuplicateError,
    DbConnectionSlugTakenError,
    db_create_db_connection,
    db_db_connection_slug_exists,
    db_delete_db_connection,
    db_get_db_connection,
    db_list_db_connections,
    db_replace_db_connection_secret,
)
from ossie_studio.deps import ConnDep, get_crypto
from ossie_studio.errors import ApiError
from ossie_studio.models import DbConnection, User
from ossie_studio.secretstore.access import (
    SecretActor,
    can_remove_with_object,
    db_remove_secret_with_object,
    secret_actor,
)
from ossie_studio.secretstore.categories import SECRET_CATEGORY_INPUTS
from ossie_studio.secretstore.service import db_create_secret, db_get_secret, resolve_secret_value
from ossie_studio.secretstore.usages import db_count_secret_usages
from ossie_studio.slugs import is_valid_slug

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/api/db-connections")

CryptoDep = Annotated[CryptoService, Depends(get_crypto)]


class DbConnectionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str = ""
    # Optionnel : l'interface le déduit du libellé et le laisse corriger.
    slug: str = ""
    engine: str = ""
    params: dict[str, str] = {}
    secret_slug: str = ""
    # L'espace où la connexion est déclarée (ticket 88bc0595) : obligatoire.
    space_id: str = ""


class DbSecretReplace(BaseModel):
    """Le nouveau secret, saisi en valeur, jamais relu. Moteurs à secret « keyfile »
    (Snowflake) : le fichier de clé privée (base64) et sa phrase de passe facultative."""

    model_config = ConfigDict(extra="forbid")
    secret: str = ""
    key_file: str = ""
    passphrase: str = ""


class SpaceChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    space_id: str = ""


def _details(c: DbConnection) -> dict[str, str]:
    # Salesforce (mode, org, version d'API), dbt Cloud (compte, offre) : les faits en clair
    # appris à la vérification (`databases/registry.py`).
    return connection_details(c.engine, c.params)


def _payload(c: DbConnection) -> dict[str, object]:
    # Jamais la valeur du secret : seulement de quoi afficher la ligne.
    return {
        "id": str(c.id),
        "label": c.label,
        "slug": c.slug,
        "engine": c.engine,
        "target": c.target,
        "identity": c.identity,
        "server_version": c.server_version,
        "last_status": c.last_status,
        "last_error_code": c.last_error_code,
        "last_checked_at": c.last_checked_at.isoformat() if c.last_checked_at else None,
        "details": _details(c),
        "space_id": str(c.space_id) if c.space_id else None,
    }


async def _visible(
    conn: ConnDep, user: User, connection_id: uuid.UUID
) -> tuple[DbConnection, ownership.Viewer]:
    """La connexion, si `user` la voit (connexions par personne, 08/12/2026) ; inconnue
    sinon. Qui la voit la gère (voir `connections/ownership.py`)."""
    found = await db_get_db_connection(conn, connection_id)
    who = await ownership.viewer(conn, user)
    if found is None or not ownership.can_see(found.owner_id, who):
        raise ApiError("db_connection_not_found", status_code=404)
    return found, who


async def _usable(conn: ConnDep, user: User, connection_id: uuid.UUID) -> DbConnection:
    """La connexion, si `user` peut se servir de son secret (`ownership.can_use`) ;
    inconnue sinon, même pour l'administrateur global qui la voit."""
    found = await db_get_db_connection(conn, connection_id)
    who = await ownership.viewer(conn, user)
    if found is None or not ownership.can_use(found.owner_id, who):
        raise ApiError("db_connection_not_found", status_code=404)
    return found


async def _row(
    conn: ConnDep,
    c: DbConnection,
    who: ownership.Viewer,
    actor: SecretActor,
) -> dict[str, object]:
    secret = await db_get_secret(conn, c.secret_slug)
    others = await db_count_secret_usages(conn, c.secret_slug, exclude=("db_connections", c.id))
    owners = await personal.db_owner_labels(conn, {c.owner_id} if c.owner_id else set())
    spaces = await personal.db_space_names(conn, {c.space_id} if c.space_id else set())
    return {
        **_payload(c),
        "secret_slug": c.secret_slug,
        "secret_label": secret.label if secret is not None else c.secret_slug,
        "secret_used_by_others": others,
        # La case « supprimer aussi le secret » n'est proposée que si elle aura un
        # effet (ticket 0c59c37d) : la suppression répond 204 quelle que soit l'issue.
        "secret_deletable": secret is not None and can_remove_with_object(secret, actor),
        **ownership.kind(c.owner_id, who, space_id=c.space_id, owners=owners, spaces=spaces),
    }


@router.get("")
async def list_db_connections(conn: ConnDep, user: ConnectionsRead) -> dict[str, object]:
    who = await ownership.viewer(conn, user)
    connections = [
        c for c in await db_list_db_connections(conn) if ownership.can_see(c.owner_id, who)
    ]
    actor = await secret_actor(conn, user)
    return {"connections": [await _row(conn, c, who, actor) for c in connections]}


@router.get("/engines")
async def list_engines(_: ConnectionsRead) -> dict[str, object]:
    # Menu « Ajouter une base » : une entrée par moteur enregistré.
    return {"engines": engine_kinds()}


@router.get("/{connection_id}/spaces")
async def list_db_connection_spaces(
    conn: ConnDep, user: ConnectionsRead, connection_id: uuid.UUID
) -> dict[str, object]:
    """Comme `api/connections.list_connection_spaces`, pour une base."""
    current, _who = await _visible(conn, user, connection_id)
    owner = await owner_of(conn, current.owner_id)
    if owner is None or current.space_id is not None:
        return {"spaces": []}
    return spaces_payload(await personal.db_declarable_spaces(conn, owner))


@router.post("", status_code=201)
async def create_db_connection(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ConnectionsWrite,
    body: DbConnectionCreate,
) -> dict[str, object]:
    if not body.label.strip():
        raise ApiError("invalid_request", status_code=400, fields=["label_required"])
    if not is_known_engine(body.engine):
        raise ApiError("invalid_request", status_code=400, fields=["engine_invalid"])
    slug = body.slug.strip()
    if slug and not is_valid_slug(slug):
        raise ApiError("invalid_request", status_code=400, fields=["connection_slug_invalid"])
    space_id = await declared_space(conn, user, body.space_id)
    # Slug pris dans l'espace : refusé AVANT d'interroger la base (pas de connexion inutile).
    if slug and await db_db_connection_slug_exists(conn, slug, space_id):
        raise ApiError("db_connection_slug_taken", status_code=409, slug=slug)
    engine = get_engine(body.engine)
    spec = engine.form_spec()
    params = entered_params(body.engine, body.params)
    # Un secret de la catégorie du moteur, que l'appelant a le droit de choisir (ticket
    # 8b109524) : sinon, comme un slug inconnu. La connexion étant à la personne
    # (08/12/2026), son propre secret est accepté.
    secret = await ownership.db_connection_secret(conn, user, body.secret_slug.strip())
    if secret is None or secret.category != spec.secret_category:
        raise ApiError("db_connection_secret_invalid", status_code=400)
    secret_value = (await resolve_secret_value(conn, crypto, secret.slug)).reveal()

    # Vérification AVANT enregistrement, avec un délai maximal.
    try:
        identity = await asyncio.wait_for(
            engine.verify(dict(params), secret_value), timeout=VERIFY_TIMEOUT_SECONDS + 2
        )
    except DbEngineError as exc:
        raise ApiError(exc.code, status_code=400) from None
    except TimeoutError:
        raise ApiError("db_host_unreachable", status_code=400) from None
    # Ce que la vérification a appris et que le moteur veut garder (Salesforce : org,
    # version d'API, adresse normalisée).
    params.update(identity.details)

    try:
        # Paramètres de connexion hors audit : seuls le moteur et la cible.
        target = params.get(spec.target_field, "")
        async with audited(
            conn,
            user,
            CREATED,
            "db_connection",
            detail={"engine": body.engine, "target": target, "space_id": str(space_id)},
        ) as entry:
            created = await db_create_db_connection(
                conn,
                label=body.label.strip(),
                engine=body.engine,
                target=target,
                params=dict(params),
                secret_slug=secret.slug,
                identity=identity.username,
                server_version=identity.server_version,
                slug=slug,
                owner_id=user.id,
                space_id=space_id,
            )
            entry.target(created.id, created.label)
    except DbConnectionSlugTakenError:
        raise ApiError("db_connection_slug_taken", status_code=409, slug=slug) from None
    except DbConnectionDuplicateError:
        raise ApiError("db_connection_duplicate", status_code=409) from None
    return _payload(created)


# Schémas système : jamais proposés au choix d'une source (ils ne portent pas
# de modèle métier, et la collecte les écarte déjà).
_SYSTEM_SCHEMAS = {"information_schema", "pg_catalog", "pg_toast", "sys", "guest", "db_owner"}


@router.get("/{connection_id}/schemas")
async def list_db_schemas(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ConnectionsRead,
    connection_id: uuid.UUID,
    database: str = "",
) -> dict[str, object]:
    """Schémas visibles d'une connexion personnelle, que son propriétaire explore
    (eebe6994). Structure seulement ; la base demandée remplace celle de la connexion,
    comme à la collecte. Le formulaire d'une source passe par la route de l'espace
    (ticket d6c0e8f2)."""
    connection = await _usable(conn, user, connection_id)
    return await database_schemas(conn, crypto, connection, database)


async def database_schemas(
    conn: asyncpg.Connection, crypto: CryptoService, connection: DbConnection, database: str
) -> dict[str, object]:
    """Les schémas que lit la connexion, déjà autorisée par l'appelant (connexion
    personnelle visible, ou connexion de l'espace du chemin), sans les schémas système."""
    try:
        tables = await asyncio.wait_for(
            saved_structure(conn, crypto, connection, database.strip()),
            timeout=VERIFY_TIMEOUT_SECONDS * 3,
        )
    except DbEngineError as exc:
        raise ApiError(exc.code, status_code=400) from None
    except TimeoutError:
        raise ApiError("db_host_unreachable", status_code=400) from None
    counts: dict[str, int] = {}
    for t in tables:
        if t.schema.lower() not in _SYSTEM_SCHEMAS:
            counts[t.schema] = counts.get(t.schema, 0) + 1
    return {"schemas": [{"name": n, "tables": counts[n]} for n in sorted(counts)]}


@router.post("/{connection_id}/test")
async def test_db_connection(
    conn: ConnDep, crypto: CryptoDep, user: ConnectionsWrite, connection_id: uuid.UUID
) -> dict[str, object]:
    connection, _who = await _visible(conn, user, connection_id)
    await check_saved_db_connection(conn, crypto, connection)
    updated = await db_get_db_connection(conn, connection_id)
    assert updated is not None
    return _payload(updated)


@router.delete("/{connection_id}", status_code=204)
async def delete_db_connection(
    conn: ConnDep, user: ConnectionsWrite, connection_id: uuid.UUID, delete_secret: bool = False
) -> None:
    current, _who = await _visible(conn, user, connection_id)
    # Une connexion personnelle citée par des sources publiées de son espace ne se
    # supprime pas (règle 7d7afcd3, étendue par le ticket 88bc0595).
    if current.space_id is not None:
        await refuse_if_cited(conn, user, "db_connections", current.slug, current.space_id)
    secret_outcome = "kept"  # noqa: S105  (état journalisé, pas un secret)
    async with audited(conn, user, DELETED, "db_connection", connection_id, current.label) as entry:
        secret_slug = await db_delete_db_connection(conn, connection_id)
        entry.skip = secret_slug is None
        # Le jeton de rafraîchissement d'une connexion Salesforce part avec elle : rangé
        # par le serveur, il ne sert qu'à elle.
        if secret_slug is not None:
            await db_delete_token_secret(conn, current.token_secret_slug)
    if secret_slug is None:
        raise ApiError("db_connection_not_found", status_code=404)
    # Le secret ne part que si l'appelant a aussi le droit de le supprimer (8b109524).
    if delete_secret:
        slug = secret_slug
        secret_outcome = await audited_secret_removal(
            conn, user, slug, lambda: db_remove_secret_with_object(conn, user, slug)
        )
    log.info("db_connection_removed", secret=secret_outcome)


def _entered_secret(engine: str, body: DbSecretReplace) -> str:
    """Le secret saisi, prêt à stocker (comme `api/space_connections._entered_secret`)."""
    if SECRET_CATEGORY_INPUTS.get(get_engine(engine).form_spec().secret_category) != "keyfile":
        return body.secret.strip()
    try:
        return keyfile_secret_value(body.secret.strip(), body.key_file, body.passphrase)
    except DbEngineError as exc:
        raise ApiError(exc.code, status_code=400) from None


async def _verify(engine: str, params: dict[str, object], secret: str) -> DbIdentity:
    try:
        return await asyncio.wait_for(
            get_engine(engine).verify({k: str(v) for k, v in params.items()}, secret),
            timeout=VERIFY_TIMEOUT_SECONDS + 2,
        )
    except DbEngineError as exc:
        raise ApiError(exc.code, status_code=400) from None
    except TimeoutError:
        raise ApiError("db_host_unreachable", status_code=400) from None


@router.post("/{connection_id}/secret")
async def replace_db_connection_secret(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ConnectionsWrite,
    connection_id: uuid.UUID,
    body: DbSecretReplace,
) -> dict[str, object]:
    """Remplace le secret d'une connexion de base par la valeur saisie (ticket 88bc0595) :
    son propriétaire, ou un administrateur global, qui ne voit jamais la valeur. Le secret
    est vérifié auprès de la base enregistrée AVANT d'être rangé, dans un nouveau secret du
    propriétaire. Une connexion Salesforce utilisateur se reconnecte par Salesforce : son
    accès est celui d'une personne."""
    current, _who = await _visible(conn, user, connection_id)
    if current.engine == SALESFORCE and current.params.get("mode") == MODE_USER:
        raise ApiError("sf_user_mode_reconnect", status_code=400)
    value = _entered_secret(current.engine, body)
    if not value:
        raise ApiError("invalid_request", status_code=400, fields=["secret_required"])
    identity = await _verify(current.engine, current.params, value)
    spec = get_engine(current.engine).form_spec()
    try:
        async with audited(
            conn,
            user,
            UPDATED,
            "db_connection",
            connection_id,
            current.label,
            {"access_renewed": True},
        ):
            secret = await db_create_secret(
                conn,
                f"{current.slug}-{uuid.uuid4().hex[:8]}",
                current.label,
                spec.secret_category,
                crypto.encrypt(SecretValue(value)),
                current.owner_id,
            )
            updated = await db_replace_db_connection_secret(
                conn,
                connection_id,
                secret_slug=secret.slug,
                identity=identity.username,
                server_version=identity.server_version,
            )
    except DbConnectionDuplicateError:
        raise ApiError("db_connection_duplicate", status_code=409) from None
    if updated is None:
        raise ApiError("db_connection_not_found", status_code=404)
    return _payload(updated)


@router.post("/{connection_id}/space")
async def attach_db_connection_space(
    conn: ConnDep, user: ConnectionsWrite, connection_id: uuid.UUID, body: SpaceChoice
) -> dict[str, object]:
    """Comme `api/connections.attach_connection_space`, pour une base ou une org
    Salesforce."""
    current, _who = await _visible(conn, user, connection_id)
    owner = await owner_of(conn, current.owner_id)
    if owner is None:
        raise ApiError("db_connection_not_found", status_code=404)
    if current.space_id is not None:
        raise ApiError(personal.SPACE_ALREADY_SET, status_code=409)
    space_id = await declared_space(conn, owner, body.space_id)
    try:
        async with audited(
            conn,
            user,
            UPDATED,
            "db_connection",
            connection_id,
            current.label,
            {"space_id": str(space_id)},
        ) as entry:
            attached = await personal.db_attach_space(
                conn, "db_connections", connection_id, space_id
            )
            entry.skip = not attached
    except asyncpg.UniqueViolationError as exc:
        if exc.constraint_name == "uq_space_db_connection_slug":
            raise ApiError("db_connection_slug_taken", status_code=409, slug=current.slug) from None
        raise ApiError("db_connection_duplicate", status_code=409) from None
    if not attached:
        raise ApiError(personal.SPACE_ALREADY_SET, status_code=409)
    updated = await db_get_db_connection(conn, connection_id)
    assert updated is not None
    return _payload(updated)
