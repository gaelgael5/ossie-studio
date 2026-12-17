from __future__ import annotations

import asyncio
import uuid
from typing import Annotated

import asyncpg
import structlog
from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict

from ossie_studio.api.common import ConnectionsRead, ConnectionsReadForSources, ConnectionsWrite
from ossie_studio.audit.service import (
    CREATED,
    DELETED,
    UPDATED,
    audited,
    audited_secret_removal,
)
from ossie_studio.connections import ownership
from ossie_studio.connections.usage import DATABASES, db_citing_counts, refuse_if_cited
from ossie_studio.crypto import CryptoService
from ossie_studio.databases.base import VERIFY_TIMEOUT_SECONDS, DbEngineError, DbIdentity, DbTable
from ossie_studio.databases.registry import (
    get_engine,
    is_known_engine,
    list_engine_specs,
    secret_target,
)
from ossie_studio.databases.salesforce import ENGINE as SALESFORCE
from ossie_studio.databases.salesforce_service import (
    db_delete_token_secret,
    db_record_identity,
    list_connection_objects,
    verify_connection,
)
from ossie_studio.databases.service import (
    DbConnectionDuplicateError,
    DbConnectionSlugTakenError,
    db_create_db_connection,
    db_db_connection_slug_exists,
    db_delete_db_connection,
    db_get_db_connection,
    db_list_db_connections,
    db_update_db_connection_status,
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
from ossie_studio.secretstore.service import db_get_secret, resolve_secret_value
from ossie_studio.secretstore.usages import db_count_secret_usages
from ossie_studio.slugs import is_valid_slug


def _str_params(params: dict[str, object]) -> dict[str, str]:
    return {k: str(v) for k, v in params.items()}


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


# Salesforce : faits en clair de la connexion que la liste affiche (mode, org, version
# d'API). Jamais un secret : ni le secret client, ni un jeton n'est dans `params`.
_SALESFORCE_DETAILS = ("mode", "org_id", "org_name", "api_version")
# Paramètres qu'une connexion Salesforce peut recevoir de l'écran ; le reste vient de
# la vérification.
_SALESFORCE_PARAMS = ("domain", "client_id", "mode")


def _details(c: DbConnection) -> dict[str, str]:
    if c.engine != SALESFORCE:
        return {}
    return {key: str(c.params.get(key) or "") for key in _SALESFORCE_DETAILS}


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
    }


class SharedBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    shared: bool


async def _visible(
    conn: ConnDep, user: User, connection_id: uuid.UUID, *, manage: bool = False
) -> tuple[DbConnection, ownership.Viewer]:
    """La connexion, si `user` la voit (connexions par personne, 08/12/2026) ; inconnue
    sinon. `manage` : il doit aussi pouvoir la gérer (voir `connections/ownership.py`)."""
    found = await db_get_db_connection(conn, connection_id)
    who = await ownership.viewer(conn, user)
    if found is None or not ownership.can_see(found.owner_id, found.shared, who):
        raise ApiError("db_connection_not_found", status_code=404)
    if manage and not ownership.can_manage(found.owner_id, who):
        raise ApiError("forbidden", status_code=403)
    return found, who


async def _row(
    conn: ConnDep,
    c: DbConnection,
    who: ownership.Viewer,
    citing: dict[str, int],
    actor: SecretActor,
) -> dict[str, object]:
    secret = await db_get_secret(conn, c.secret_slug)
    others = await db_count_secret_usages(conn, c.secret_slug, exclude=("db_connections", c.id))
    return {
        **_payload(c),
        "secret_slug": c.secret_slug,
        "secret_label": secret.label if secret is not None else c.secret_slug,
        "secret_used_by_others": others,
        # La case « supprimer aussi le secret » n'est proposée que si elle aura un
        # effet (ticket 0c59c37d) : la suppression répond 204 quelle que soit l'issue.
        "secret_deletable": secret is not None and can_remove_with_object(secret, actor),
        # Les sources publiées qui la citent (`citing`, lu dans l'index des documents —
        # ticket 7d7afcd3), comme pour une connexion de forge.
        "used_by_sources": citing.get(c.slug, 0),
        **ownership.kind(c.owner_id, c.shared, who),
    }


@router.get("")
async def list_db_connections(conn: ConnDep, user: ConnectionsReadForSources) -> dict[str, object]:
    who = await ownership.viewer(conn, user)
    connections = [
        c
        for c in await db_list_db_connections(conn)
        if ownership.can_see(c.owner_id, c.shared, who)
    ]
    citing = await db_citing_counts(conn, DATABASES)
    actor = await secret_actor(conn, user)
    return {"connections": [await _row(conn, c, who, citing, actor) for c in connections]}


@router.get("/engines")
async def list_engines(_: ConnectionsRead) -> dict[str, object]:
    # Menu « Ajouter une base » : une entrée par moteur enregistré, avec la
    # description de son formulaire (les textes sont rendus par l'interface).
    return {
        "engines": [
            {
                "engine": spec.engine,
                "secret_category": spec.secret_category,
                "secret_kind": spec.secret_kind,
                "target_field": spec.target_field,
                "fields": [
                    {
                        "name": f.name,
                        "kind": f.kind,
                        "default": f.default,
                        "required": f.required,
                        "options": list(f.options),
                    }
                    for f in spec.fields
                ],
            }
            for spec in list_engine_specs()
        ]
    }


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
    # Slug pris : refusé AVANT d'interroger la base (pas de connexion inutile).
    if slug and await db_db_connection_slug_exists(conn, slug):
        raise ApiError("db_connection_slug_taken", status_code=409, slug=slug)
    engine = get_engine(body.engine)
    spec = engine.form_spec()
    params = dict(body.params)
    if body.engine == SALESFORCE:
        params = {key: value for key, value in params.items() if key in _SALESFORCE_PARAMS}
    # Un secret de la catégorie du moteur, que l'appelant a le droit de choisir (ticket
    # 8b109524) : sinon, comme un slug inconnu. La connexion étant à la personne
    # (08/12/2026), son propre secret est accepté. Un secret partagé ne part que vers ses
    # cibles (faille H4) : l'hôte et le port que visent ces paramètres.
    destination = secret_target(body.engine, params)
    secret = await ownership.db_connection_secret(
        conn, user, body.secret_slug.strip(), target=destination
    )
    if secret is None or secret.category != spec.secret_category:
        raise ApiError("db_connection_secret_invalid", status_code=400)
    secret_value = (
        await resolve_secret_value(conn, crypto, secret.slug, target=destination)
    ).reveal()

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
            conn, user, CREATED, "db_connection", detail={"engine": body.engine, "target": target}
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
            )
            entry.target(created.id, created.label)
    except DbConnectionSlugTakenError:
        raise ApiError("db_connection_slug_taken", status_code=409, slug=slug) from None
    except DbConnectionDuplicateError:
        raise ApiError("db_connection_duplicate", status_code=409) from None
    return _payload(created)


async def _verify_saved(conn: ConnDep, crypto: CryptoService, c: DbConnection) -> DbIdentity:
    """Vérifie une connexion enregistrée. Une connexion Salesforce a ses propres secrets
    (jeton de rafraîchissement, remplacé à l'usage) : elle passe par son service, et ce
    que la vérification apprend (org, version d'API) est inscrit dans la connexion."""
    if c.engine == SALESFORCE:
        found = await verify_connection(conn, crypto, c)
        await db_record_identity(conn, c, found)
        return found.as_db_identity()
    # Les paramètres enregistrés peuvent avoir changé depuis le choix du secret : la
    # cible est relue à chaque envoi (faille H4).
    secret_value = (
        await resolve_secret_value(
            conn, crypto, c.secret_slug, target=secret_target(c.engine, c.params)
        )
    ).reveal()
    return await get_engine(c.engine).verify(_str_params(c.params), secret_value)


async def _saved_structure(
    conn: ConnDep, crypto: CryptoService, c: DbConnection, database: str
) -> list[DbTable]:
    """Les objets visibles d'une connexion enregistrée (structure seulement). Pour
    Salesforce, les « schémas » sont les familles d'objets."""
    if c.engine == SALESFORCE:
        return await list_connection_objects(conn, crypto, c)
    params = _str_params(c.params)
    if database:
        params["database"] = database
    secret_value = (
        await resolve_secret_value(
            conn, crypto, c.secret_slug, target=secret_target(c.engine, params)
        )
    ).reveal()
    return await get_engine(c.engine).list_structure(params, secret_value)


# Schémas système : jamais proposés au choix d'une source (ils ne portent pas
# de modèle métier, et la collecte les écarte déjà).
_SYSTEM_SCHEMAS = {"information_schema", "pg_catalog", "pg_toast", "sys", "guest", "db_owner"}


@router.get("/{connection_id}/schemas")
async def list_db_schemas(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ConnectionsReadForSources,
    connection_id: uuid.UUID,
    database: str = "",
) -> dict[str, object]:
    """Schémas visibles d'une connexion, pour la liste à cocher d'une source
    (eebe6994). Structure seulement ; la base de la source remplace celle de la
    connexion, comme à la collecte (api/sources)."""
    connection, _who = await _visible(conn, user, connection_id)
    try:
        tables = await asyncio.wait_for(
            _saved_structure(conn, crypto, connection, database.strip()),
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
    connection, _who = await _visible(conn, user, connection_id, manage=True)
    try:
        identity = await asyncio.wait_for(
            _verify_saved(conn, crypto, connection), timeout=VERIFY_TIMEOUT_SECONDS + 2
        )
    except (DbEngineError, TimeoutError) as exc:
        code = exc.code if isinstance(exc, DbEngineError) else "db_host_unreachable"
        await db_update_db_connection_status(
            conn, connection_id, status="error", identity=None, server_version=None, error_code=code
        )
        updated = await db_get_db_connection(conn, connection_id)
        assert updated is not None
        return _payload(updated)
    try:
        await db_update_db_connection_status(
            conn,
            connection_id,
            status="valid",
            identity=identity.username,
            server_version=identity.server_version,
            error_code=None,
        )
    except asyncpg.UniqueViolationError:
        # Le compte derrière la connexion a changé chez le serveur (Salesforce :
        # l'utilisateur d'exécution du compte technique) et c'est désormais celui d'une
        # autre connexion : on le dit, sans réécrire l'identité.
        await db_update_db_connection_status(
            conn,
            connection_id,
            status="error",
            identity=None,
            server_version=None,
            error_code="db_connection_duplicate",
        )
    updated = await db_get_db_connection(conn, connection_id)
    assert updated is not None
    return _payload(updated)


@router.delete("/{connection_id}", status_code=204)
async def delete_db_connection(
    conn: ConnDep, user: ConnectionsWrite, connection_id: uuid.UUID, delete_secret: bool = False
) -> None:
    current, _who = await _visible(conn, user, connection_id, manage=True)
    # Une connexion citée par des sources publiées ne se supprime pas : elles ne se
    # collecteraient plus, sans que personne soit prévenu (ticket 7d7afcd3).
    await refuse_if_cited(conn, user, DATABASES, current.slug)
    secret_outcome = "kept"  # noqa: S105  (état journalisé, pas un secret)
    async with audited(
        conn, user, DELETED, "db_connection", connection_id, current.label if current else ""
    ) as entry:
        secret_slug = await db_delete_db_connection(conn, connection_id)
        entry.skip = secret_slug is None
        # Le jeton de rafraîchissement d'une connexion Salesforce part avec elle : rangé
        # par le serveur, il ne sert qu'à elle.
        if current is not None and secret_slug is not None:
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


@router.put("/{connection_id}/shared")
async def set_db_connection_shared(
    conn: ConnDep, user: ConnectionsWrite, connection_id: uuid.UUID, body: SharedBody
) -> dict[str, object]:
    """Partage la connexion avec les personnes qui lisent les connexions, ou retire ce
    partage (connexions par personne, 08/12/2026). Son propriétaire seul le règle."""
    current, who = await _visible(conn, user, connection_id, manage=True)
    detail = {"change": "shared" if body.shared else "unshared"}
    async with audited(conn, user, UPDATED, "db_connection", connection_id, current.label, detail):
        await ownership.db_set_shared(conn, "db_connections", connection_id, body.shared)
    updated = await db_get_db_connection(conn, connection_id)
    assert updated is not None
    citing = await db_citing_counts(conn, DATABASES)
    return await _row(conn, updated, who, citing, await secret_actor(conn, user))
