"""Connexions d'un espace (epic 20eafba0, ticket bafcd5de) : forges, bases et orgs
Salesforce qui appartiennent à l'espace du chemin (règles : `connections/space_connections.py`).

- `spaces:admin` sur l'espace (l'administrateur global le tient partout) : créer, modifier,
  changer le secret, supprimer. La capacité globale `connections:write` n'est pas exigée
  (décision de Gael, 18/12/2026) ;
- `sources:declare` sur l'espace (profil, ou équipe rattachée à l'espace) : voir et tester ;
- une connexion d'un autre espace répond comme une connexion inconnue ;
- le secret se saisit en valeur, jamais ne se relit. Changer l'adresse où il part exige
  de le saisir de nouveau : sinon, un administrateur de l'espace enverrait vers une
  adresse de son choix le jeton qu'un autre avait confié pour une forge précise ;
- chaque création, modification (avec ou sans nouveau secret) et suppression est inscrite
  au journal d'audit ;
- une forge GitLab porte aussi son jeton de flux, second secret lu par la surveillance des
  branches (ticket fd8c350e). Il se saisit comme le premier, et changer l'hôte de la
  connexion le retire s'il n'est pas saisi de nouveau ;
- la connexion du dépôt de l'espace (ticket fd8c350e) ne se supprime pas, et son adresse
  reste celle de la forge du dépôt : le jeton ne part jamais vers un autre hôte.

Salesforce : le compte technique seulement. La connexion utilisateur porte l'identité
d'une personne (son propre accès à l'org) : elle reste une connexion personnelle.

Connexions d'API (ticket 06e4a2f2, `connections/api_connections.py`) : l'adresse de base,
l'authentification et le secret que citent les imports par API de l'espace. Mêmes règles :
testée avant d'être enregistrée, secret à ressaisir quand l'adresse où il part change
(adresse de base, adresse du jeton OAuth2) ou quand la façon de s'authentifier change, et
suppression refusée tant que des imports publiés de l'espace la citent.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable
from typing import Annotated, Any

import asyncpg
import httpx
import structlog
from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict

from ossie_studio.api.common import SpacesAdmin, require_any_capability
from ossie_studio.api.connection_kinds import engine_kinds, forge_kinds
from ossie_studio.api.connections import forge_branches, forge_repositories
from ossie_studio.api.db_connections import database_schemas
from ossie_studio.audit.service import CREATED, DELETED, UPDATED, audited
from ossie_studio.connections import api_connections as apis
from ossie_studio.connections.check import check_saved_connection
from ossie_studio.connections.forms import validate_connection
from ossie_studio.connections.personal import (
    db_list_personal_dbs_in_space,
    db_list_personal_forges_in_space,
    db_own_db_in_space,
    db_own_forge_in_space,
)
from ossie_studio.connections.service import (
    ConnectionDuplicateError,
    ConnectionSlugTakenError,
    db_create_connection,
    resolve_connection_token,
)
from ossie_studio.connections.space_connections import (
    DATABASES,
    FORGES,
    db_create_space_secret,
    db_delete_space_connection,
    db_get_space_connection,
    db_get_space_db_connection,
    db_list_space_connections,
    db_list_space_db_connections,
    db_put_space_feed_secret,
    db_remove_space_feed_secret,
    db_replace_space_secret,
    db_space_slug_exists,
    db_update_space_connection,
    db_update_space_db_connection,
)
from ossie_studio.connections.usage import (
    db_citing_counts,
    refuse_if_cited,
    refuse_if_cited_by_imports,
)
from ossie_studio.crypto import CryptoService, SecretValue
from ossie_studio.databases.base import VERIFY_TIMEOUT_SECONDS, DbEngineError, DbIdentity
from ossie_studio.databases.dbt_cloud import ENGINE as DBT_CLOUD
from ossie_studio.databases.dbt_cloud import DbtCloudEngine
from ossie_studio.databases.keys import keyfile_secret_value
from ossie_studio.databases.registry import (
    connection_details,
    entered_params,
    get_engine,
    is_known_engine,
    secret_destination,
)
from ossie_studio.databases.salesforce import ENGINE as SALESFORCE
from ossie_studio.databases.salesforce import MODE_USER
from ossie_studio.databases.saved import check_saved_db_connection
from ossie_studio.databases.service import (
    DbConnectionDuplicateError,
    DbConnectionSlugTakenError,
    db_create_db_connection,
)
from ossie_studio.deps import ConnDep, get_crypto, get_http_client_factory
from ossie_studio.errors import ApiError
from ossie_studio.forges.base import ForgeError, ForgeIdentity
from ossie_studio.forges.registry import feed_secret_category, get_strategy
from ossie_studio.imports import api_send, internal_hosts
from ossie_studio.imports.api_auth import AuthSettings
from ossie_studio.imports.api_target import check_base_url
from ossie_studio.imports.connection_citations import db_citing_counts as db_imports_counts
from ossie_studio.imports.rest import BASIC, OAUTH2, RestError
from ossie_studio.imports.rest_request import RestRequestError
from ossie_studio.models import ApiConnection, Connection, DbConnection, User
from ossie_studio.profiles.service import load_capabilities
from ossie_studio.secretstore.categories import SECRET_CATEGORY_INPUTS
from ossie_studio.secretstore.destinations import http_destination
from ossie_studio.secretstore.service import resolve_secret_value
from ossie_studio.slugs import is_valid_slug
from ossie_studio.spaces.forms import is_repo_under_connection, normalize_repo_url
from ossie_studio.spaces.service import db_get_space, db_spaces_using_connection, visible_among

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/api/spaces/{space_id}/connections")

CryptoDep = Annotated[CryptoService, Depends(get_crypto)]
HttpFactoryDep = Annotated[Callable[[], httpx.AsyncClient], Depends(get_http_client_factory)]
# Voir et tester : qui déclare des sources dans l'espace, ou l'administre. Évalué dans le
# contexte de l'espace du chemin (profil de base, équipes rattachées, droits par personne).
SpaceConnectionsUse = Annotated[
    User, Depends(require_any_capability("sources:declare", "spaces:admin"))
]

AUDIT_FORGE = "space_connection"
AUDIT_DATABASE = "space_db_connection"
AUDIT_API = "space_api_connection"
SPACE_ADMIN = "spaces:admin"
# Ce que le formulaire d'un espace ne propose pas (le serveur le refuse de toute façon).
_WITHHELD_OPTIONS = {(SALESFORCE, "mode"): frozenset({MODE_USER})}


class ForgeCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str = ""
    slug: str = ""
    forge: str = ""
    url: str = ""
    secret: str = ""
    # GitLab : le jeton de flux, facultatif (la surveillance des branches le lit).
    feed_secret: str = ""


class ForgeUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str = ""
    url: str = ""
    # Vide : le secret en place est gardé (seulement si l'adresse ne change pas d'hôte).
    secret: str = ""
    # GitLab : vide, le jeton de flux en place est gardé (même règle d'hôte que le secret,
    # mais retiré plutôt qu'exigé : il est facultatif) ; `remove_feed_secret` le retire.
    feed_secret: str = ""
    remove_feed_secret: bool = False


class DatabaseCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str = ""
    slug: str = ""
    engine: str = ""
    params: dict[str, str] = {}
    secret: str = ""
    # Moteurs à secret « keyfile » (Snowflake) : un fichier de clé privée (base64) et sa
    # phrase de passe facultative, ouverts ici ; c'est la clé ouverte qui est stockée, la
    # phrase de passe ne l'est pas. Sans fichier, `secret` est stocké tel quel.
    key_file: str = ""
    passphrase: str = ""


class DatabaseUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str = ""
    params: dict[str, str] = {}
    secret: str = ""
    key_file: str = ""
    passphrase: str = ""


# --- Ce que l'écran reçoit : jamais rien du secret ---------------------------------------


def _forge_payload(
    c: Connection, citing: dict[str, int], repo_id: uuid.UUID | None
) -> dict[str, object]:
    return {
        "id": str(c.id),
        "label": c.label,
        "slug": c.slug,
        "forge": c.forge,
        "url": c.url,
        "identity": c.identity,
        "last_status": c.last_status,
        "last_error_code": c.last_error_code,
        "last_checked_at": c.last_checked_at.isoformat() if c.last_checked_at else None,
        "used_by_sources": citing.get(c.slug, 0),
        # La connexion du dépôt de l'espace : ni supprimable, ni déplaçable hors de sa forge.
        "is_repo": c.id == repo_id,
        "needs_feed_token": feed_secret_category(c.forge) is not None,
        "has_feed_token": bool(c.feed_secret_slug),
    }


def _db_payload(c: DbConnection, citing: dict[str, int], manage: bool) -> dict[str, object]:
    details = connection_details(c.engine, c.params)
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
        "details": details,
        # Les paramètres en clair (hôte, port, base, compte) : pour le formulaire de
        # modification, à qui gère la connexion seulement.
        "params": {k: str(v) for k, v in c.params.items()} if manage else {},
        "used_by_sources": citing.get(c.slug, 0),
    }


async def _can_manage(conn: ConnDep, user: User, space_id: uuid.UUID) -> bool:
    return SPACE_ADMIN in await load_capabilities(conn, user, space_id)


async def _forge(conn: ConnDep, space_id: uuid.UUID, connection_id: uuid.UUID) -> Connection:
    found = await db_get_space_connection(conn, space_id, connection_id)
    if found is None:
        raise ApiError("connection_not_found", status_code=404)
    return found


async def _database(conn: ConnDep, space_id: uuid.UUID, connection_id: uuid.UUID) -> DbConnection:
    found = await db_get_space_db_connection(conn, space_id, connection_id)
    if found is None:
        raise ApiError("db_connection_not_found", status_code=404)
    return found


async def _forge_to_explore(
    conn: ConnDep, user: User, space_id: uuid.UUID, connection_id: uuid.UUID
) -> Connection:
    """La forge que le formulaire d'une source explore : une forge de l'espace, ou l'une
    des forges personnelles de la personne déclarées dans l'espace (ticket 7ed258bb). Celle
    d'une autre personne répond comme une inconnue, administrateur global compris : il gère
    la connexion d'une autre personne, il n'explore pas avec son jeton."""
    found = await db_get_space_connection(conn, space_id, connection_id)
    if found is None:
        found = await db_own_forge_in_space(conn, user.id, space_id, connection_id)
    if found is None:
        raise ApiError("connection_not_found", status_code=404)
    return found


async def _database_to_explore(
    conn: ConnDep, user: User, space_id: uuid.UUID, connection_id: uuid.UUID
) -> DbConnection:
    """Comme `_forge_to_explore`, pour une base, une org Salesforce ou un compte dbt."""
    found = await db_get_space_db_connection(conn, space_id, connection_id)
    if found is None:
        found = await db_own_db_in_space(conn, user.id, space_id, connection_id)
    if found is None:
        raise ApiError("db_connection_not_found", status_code=404)
    return found


def _personal_payload(c: Connection | DbConnection) -> dict[str, object]:
    """Une connexion personnelle de la personne, proposée dans le formulaire d'une
    source : de quoi la choisir et l'afficher, rien du secret ni des paramètres."""
    shown: dict[str, object] = {
        "id": str(c.id),
        "label": c.label,
        "slug": c.slug,
        "identity": c.identity,
        "last_status": c.last_status,
        "personal": True,
    }
    if isinstance(c, Connection):
        shown["forge"] = c.forge
    else:
        shown["engine"] = c.engine
    return shown


async def _repo_id(conn: ConnDep, space_id: uuid.UUID) -> uuid.UUID | None:
    space = await db_get_space(conn, space_id)
    return space.connection_id if space else None


async def _audit_space(conn: ConnDep, space_id: uuid.UUID) -> dict[str, object]:
    """L'espace, figé dans la ligne d'audit : lisible après sa suppression."""
    space = await db_get_space(conn, space_id)
    return {"space_id": str(space_id), "space": space.name if space else ""}


def _slug_or_refusal(slug: str, fields: list[str]) -> str:
    slug = slug.strip()
    if slug and not is_valid_slug(slug):
        fields.append("connection_slug_invalid")
    return slug


# --- Liste ------------------------------------------------------------------------------


@router.get("")
async def list_space_connections(
    conn: ConnDep, user: SpaceConnectionsUse, space_id: uuid.UUID
) -> dict[str, object]:
    manage = await _can_manage(conn, user, space_id)
    forges = await db_citing_counts(conn, FORGES, space_id)
    databases = await db_citing_counts(conn, DATABASES, space_id)
    repo_id = await _repo_id(conn, space_id)
    return {
        "can_manage": manage,
        "forges": [
            _forge_payload(c, forges, repo_id)
            for c in await db_list_space_connections(conn, space_id)
        ],
        "databases": [
            _db_payload(c, databases, manage)
            for c in await db_list_space_db_connections(conn, space_id)
        ],
        "apis": [
            _api_payload(c, await db_imports_counts(conn, space_id))
            for c in await apis.db_list_api_connections(conn, space_id)
        ],
        # Les connexions personnelles de la personne déclarées dans l'espace, qu'elle seule
        # peut choisir dans une source (ticket 7ed258bb). Celles des autres n'y sont pas.
        "personal": {
            "forges": [
                _personal_payload(c)
                for c in await db_list_personal_forges_in_space(conn, space_id, user.id)
            ],
            "databases": [
                _personal_payload(c)
                for c in await db_list_personal_dbs_in_space(conn, space_id, user.id)
            ],
        },
    }


@router.get("/kinds")
async def list_space_connection_kinds(_: SpacesAdmin, space_id: uuid.UUID) -> dict[str, object]:
    """Les forges et les moteurs proposés à la création, pour qui gère les connexions de
    l'espace (sans exiger la capacité globale `connections:read`)."""
    return {"forges": forge_kinds(), "engines": engine_kinds(_WITHHELD_OPTIONS)}


# --- Forges -----------------------------------------------------------------------------


async def verify_forge(
    factory: Callable[[], httpx.AsyncClient], forge: str, url: str, token: str
) -> ForgeIdentity:
    """L'identité que la forge rend pour ce jeton, à cette adresse seule ; refus nommé."""
    async with factory() as client:
        try:
            return await get_strategy(forge).verify(client, url, token)
        except ForgeError as exc:
            raise ApiError(exc.code, status_code=400) from None


@router.post("/forges", status_code=201)
async def create_space_forge(
    conn: ConnDep,
    crypto: CryptoDep,
    user: SpacesAdmin,
    http_client_factory: HttpFactoryDep,
    space_id: uuid.UUID,
    body: ForgeCreate,
) -> dict[str, object]:
    fields = validate_connection(body.label, body.forge, body.url, body.secret.strip())
    slug = _slug_or_refusal(body.slug, fields)
    feed = body.feed_secret.strip()
    feed_category = feed_secret_category(body.forge)
    if feed and feed_category is None and "forge_invalid" not in fields:
        fields.append("feed_secret_not_for_forge")
    if fields:
        raise ApiError("invalid_request", status_code=400, fields=fields)
    # Slug pris dans l'espace : refusé avant d'interroger la forge.
    if slug and await db_space_slug_exists(conn, FORGES, space_id, slug):
        raise ApiError("connection_slug_taken", status_code=409, slug=slug)
    url = body.url.strip().rstrip("/")
    token = body.secret.strip()
    # Vérification AVANT enregistrement : rien n'est écrit si la forge refuse.
    identity = await verify_forge(http_client_factory, body.forge, url, token)
    detail = {**await _audit_space(conn, space_id), "forge": body.forge, "url": url}
    try:
        async with audited(conn, user, CREATED, AUDIT_FORGE, detail=detail) as entry:
            secret_slug = await db_create_space_secret(
                conn,
                space_id,
                category=body.forge,
                label=body.label.strip(),
                value_encrypted=crypto.encrypt(SecretValue(token)),
            )
            created = await db_create_connection(
                conn,
                label=body.label.strip(),
                forge=body.forge,
                url=url,
                secret_slug=secret_slug,
                identity=identity,
                slug=slug,
                space_id=space_id,
            )
            if feed and feed_category is not None:
                await db_put_space_feed_secret(
                    conn,
                    space_id,
                    created,
                    category=feed_category,
                    value_encrypted=crypto.encrypt(SecretValue(feed)),
                )
            entry.target(created.id, created.label)
    except ConnectionSlugTakenError:
        raise ApiError("connection_slug_taken", status_code=409, slug=slug) from None
    except ConnectionDuplicateError:
        raise ApiError("connection_duplicate", status_code=409) from None
    return _forge_payload(
        await _forge(conn, space_id, created.id), {}, await _repo_id(conn, space_id)
    )


@router.put("/forges/{connection_id}")
async def update_space_forge(
    conn: ConnDep,
    crypto: CryptoDep,
    user: SpacesAdmin,
    http_client_factory: HttpFactoryDep,
    space_id: uuid.UUID,
    connection_id: uuid.UUID,
    body: ForgeUpdate,
) -> dict[str, object]:
    current = await _forge(conn, space_id, connection_id)
    new_secret = body.secret.strip()
    feed = body.feed_secret.strip()
    feed_category = feed_secret_category(current.forge)
    # Le jeton n'est exigé que si l'adresse change d'hôte (plus bas).
    fields = validate_connection(body.label, current.forge, body.url, None)
    url = body.url.strip().rstrip("/")
    host_changed = http_destination(url) != http_destination(current.url)
    if not fields and not new_secret and host_changed:
        fields.append("secret_required_new_address")
    if (feed or body.remove_feed_secret) and feed_category is None:
        fields.append("feed_secret_not_for_forge")
    if fields:
        raise ApiError("invalid_request", status_code=400, fields=fields)
    # Ticket fd8c350e : la connexion du dépôt de l'espace reste sur la forge du dépôt,
    # contrôlé AVANT tout appel (règle du ticket d1a2c1c4) : git remettrait son jeton à
    # l'hôte du dépôt, et le jeton ne part qu'à l'hôte de la connexion.
    space = await db_get_space(conn, space_id)
    if space is not None and space.connection_id == current.id:
        if not is_repo_under_connection(space.repo_url, url):
            raise ApiError(
                "invalid_request",
                status_code=400,
                fields=["space_repo_outside_connection"],
                repo_url=normalize_repo_url(space.repo_url),
            )
    token = new_secret or (await resolve_connection_token(conn, crypto, current)).reveal()
    # Vérification AVANT d'écrire : refusée, la connexion reste telle qu'elle était.
    identity = await verify_forge(http_client_factory, current.forge, url, token)
    # Changer d'hôte sans ressaisir le jeton de flux le retire : il avait été confié à
    # l'ancien hôte seulement.
    drop_feed = (
        not feed and bool(current.feed_secret_slug) and (body.remove_feed_secret or host_changed)
    )
    detail = {
        **await _audit_space(conn, space_id),
        "url": url,
        "access_renewed": bool(new_secret),
        "feed_access": "renewed" if feed else "removed" if drop_feed else "kept",
    }
    try:
        async with audited(
            conn, user, UPDATED, AUDIT_FORGE, current.id, body.label.strip(), detail
        ):
            if new_secret:
                await db_replace_space_secret(
                    conn, space_id, current.secret_slug, crypto.encrypt(SecretValue(new_secret))
                )
            updated = await db_update_space_connection(
                conn,
                space_id,
                current.id,
                label=body.label.strip(),
                url=url,
                identity=identity.username,
            )
            if updated is None:
                raise ApiError("connection_not_found", status_code=404)
            if feed and feed_category is not None:
                await db_put_space_feed_secret(
                    conn,
                    space_id,
                    updated,
                    category=feed_category,
                    value_encrypted=crypto.encrypt(SecretValue(feed)),
                )
            elif drop_feed:
                await db_remove_space_feed_secret(conn, space_id, updated)
    except asyncpg.UniqueViolationError:
        raise ApiError("connection_duplicate", status_code=409) from None
    citing = await db_citing_counts(conn, FORGES, space_id)
    return _forge_payload(
        await _forge(conn, space_id, connection_id), citing, await _repo_id(conn, space_id)
    )


@router.post("/forges/{connection_id}/test")
async def test_space_forge(
    conn: ConnDep,
    crypto: CryptoDep,
    user: SpaceConnectionsUse,
    http_client_factory: HttpFactoryDep,
    space_id: uuid.UUID,
    connection_id: uuid.UUID,
) -> dict[str, object]:
    """Le test n'appelle que l'adresse enregistrée de la connexion, avec son secret."""
    current = await _forge(conn, space_id, connection_id)
    await check_saved_connection(conn, crypto, http_client_factory, current)
    citing = await db_citing_counts(conn, FORGES, space_id)
    return _forge_payload(
        await _forge(conn, space_id, connection_id), citing, await _repo_id(conn, space_id)
    )


@router.get("/forges/{connection_id}/repositories")
async def list_space_forge_repositories(
    conn: ConnDep,
    crypto: CryptoDep,
    user: SpaceConnectionsUse,
    http_client_factory: HttpFactoryDep,
    space_id: uuid.UUID,
    connection_id: uuid.UUID,
) -> dict[str, object]:
    """Les dépôts que lit une forge de l'espace, ou une forge personnelle de la personne
    déclarée dans l'espace : le choix du dépôt d'une source (tickets d6c0e8f2 et
    7ed258bb). Une connexion d'un autre espace répond comme une inconnue."""
    forge = await _forge_to_explore(conn, user, space_id, connection_id)
    return await forge_repositories(conn, crypto, http_client_factory, forge)


@router.get("/forges/{connection_id}/branches")
async def list_space_forge_branches(
    conn: ConnDep,
    crypto: CryptoDep,
    user: SpaceConnectionsUse,
    http_client_factory: HttpFactoryDep,
    space_id: uuid.UUID,
    connection_id: uuid.UUID,
    repo: str = "",
) -> dict[str, object]:
    """Les branches d'un dépôt lu par une forge de l'espace (ou une forge personnelle de
    la personne dans l'espace) : la « branche suivie »."""
    forge = await _forge_to_explore(conn, user, space_id, connection_id)
    return await forge_branches(conn, crypto, http_client_factory, forge, repo)


@router.delete("/forges/{connection_id}", status_code=204)
async def delete_space_forge(
    conn: ConnDep, user: SpacesAdmin, space_id: uuid.UUID, connection_id: uuid.UUID
) -> None:
    current = await _forge(conn, space_id, connection_id)
    # Une connexion qui sert le dépôt d'un espace ne se supprime pas (la clé étrangère le
    # refuserait aussi) ; ni une connexion citée par une source publiée de l'espace.
    spaces = await db_spaces_using_connection(conn, current.id)
    if spaces:
        visible = await visible_among(conn, user, spaces)
        raise ApiError(
            "connection_in_use",
            status_code=409,
            count=len(spaces),
            spaces=", ".join(space.name for space in visible),
        )
    await refuse_if_cited(conn, user, FORGES, current.slug, space_id)
    detail = {**await _audit_space(conn, space_id), "forge": current.forge, "url": current.url}
    async with audited(
        conn, user, DELETED, AUDIT_FORGE, current.id, current.label, detail
    ) as entry:
        entry.skip = not await db_delete_space_connection(conn, FORGES, space_id, current.id)
    if entry.skip:
        raise ApiError("connection_not_found", status_code=404)


# --- Bases et orgs Salesforce ----------------------------------------------------------


def _engine_params(engine: str, raw: dict[str, str]) -> dict[str, object]:
    # Paramètres saisis que le moteur accepte ; le reste vient de la vérification (comme
    # pour une connexion personnelle, `api/db_connections.py`).
    params: dict[str, object] = dict(entered_params(engine, raw))
    if engine == SALESFORCE:
        if params.get("mode") == MODE_USER:
            # La connexion utilisateur porte l'accès d'une personne à son org : pas une
            # connexion d'espace (voir le module).
            raise ApiError("invalid_request", status_code=400, fields=["sf_user_mode_not_in_space"])
    return params


def _entered_secret(engine: str, body: DatabaseCreate | DatabaseUpdate) -> str:
    """Le secret saisi, prêt à stocker ; vide : rien de saisi."""
    # Comme le coffre (`api/secrets.py`) : la catégorie dit comment le secret se saisit.
    if SECRET_CATEGORY_INPUTS.get(get_engine(engine).form_spec().secret_category) != "keyfile":
        return body.secret.strip()
    try:
        return keyfile_secret_value(body.secret.strip(), body.key_file, body.passphrase)
    except DbEngineError as exc:
        raise ApiError(exc.code, status_code=400) from None


async def _verify_database(engine: str, params: dict[str, object], secret: str) -> DbIdentity:
    """Vérifie, dans un délai, la base que visent ces paramètres ; refus nommé."""
    try:
        return await asyncio.wait_for(
            get_engine(engine).verify({k: str(v) for k, v in params.items()}, secret),
            timeout=VERIFY_TIMEOUT_SECONDS + 2,
        )
    except DbEngineError as exc:
        raise ApiError(exc.code, status_code=400) from None
    except TimeoutError:
        raise ApiError("db_host_unreachable", status_code=400) from None


@router.post("/databases", status_code=201)
async def create_space_database(
    conn: ConnDep,
    crypto: CryptoDep,
    user: SpacesAdmin,
    space_id: uuid.UUID,
    body: DatabaseCreate,
) -> dict[str, object]:
    fields: list[str] = []
    if not body.label.strip():
        fields.append("label_required")
    if not is_known_engine(body.engine):
        fields.append("engine_invalid")
    if not body.secret.strip() and not body.key_file:
        fields.append("secret_required")
    slug = _slug_or_refusal(body.slug, fields)
    if fields:
        raise ApiError("invalid_request", status_code=400, fields=fields)
    if slug and await db_space_slug_exists(conn, DATABASES, space_id, slug):
        raise ApiError("db_connection_slug_taken", status_code=409, slug=slug)
    engine = get_engine(body.engine)
    spec = engine.form_spec()
    params = _engine_params(body.engine, body.params)
    secret = _entered_secret(body.engine, body)
    identity = await _verify_database(body.engine, params, secret)
    # Ce que la vérification a appris et que le moteur veut garder (Salesforce : org,
    # version d'API, adresse normalisée).
    params.update(identity.details)
    target = str(params.get(spec.target_field, ""))
    detail = {**await _audit_space(conn, space_id), "engine": body.engine, "target": target}
    try:
        async with audited(conn, user, CREATED, AUDIT_DATABASE, detail=detail) as entry:
            secret_slug = await db_create_space_secret(
                conn,
                space_id,
                category=spec.secret_category,
                label=body.label.strip(),
                value_encrypted=crypto.encrypt(SecretValue(secret)),
            )
            created = await db_create_db_connection(
                conn,
                label=body.label.strip(),
                engine=body.engine,
                target=target,
                params=params,
                secret_slug=secret_slug,
                identity=identity.username,
                server_version=identity.server_version,
                slug=slug,
                space_id=space_id,
            )
            entry.target(created.id, created.label)
    except DbConnectionSlugTakenError:
        raise ApiError("db_connection_slug_taken", status_code=409, slug=slug) from None
    except DbConnectionDuplicateError:
        raise ApiError("db_connection_duplicate", status_code=409) from None
    return _db_payload(created, {}, manage=True)


@router.put("/databases/{connection_id}")
async def update_space_database(
    conn: ConnDep,
    crypto: CryptoDep,
    user: SpacesAdmin,
    space_id: uuid.UUID,
    connection_id: uuid.UUID,
    body: DatabaseUpdate,
) -> dict[str, object]:
    current = await _database(conn, space_id, connection_id)
    if not body.label.strip():
        raise ApiError("invalid_request", status_code=400, fields=["label_required"])
    params = _engine_params(current.engine, body.params)
    new_secret = _entered_secret(current.engine, body)
    moved = secret_destination(current.engine, params) != secret_destination(
        current.engine, current.params
    )
    if moved and not new_secret:
        raise ApiError("invalid_request", status_code=400, fields=["secret_required_new_address"])
    secret = new_secret or (await resolve_secret_value(conn, crypto, current.secret_slug)).reveal()
    identity = await _verify_database(current.engine, params, secret)
    params.update(identity.details)
    spec = get_engine(current.engine).form_spec()
    target = str(params.get(spec.target_field, ""))
    detail = {
        **await _audit_space(conn, space_id),
        "engine": current.engine,
        "target": target,
        "access_renewed": bool(new_secret),
    }
    try:
        async with audited(
            conn, user, UPDATED, AUDIT_DATABASE, current.id, body.label.strip(), detail
        ):
            if new_secret:
                await db_replace_space_secret(
                    conn, space_id, current.secret_slug, crypto.encrypt(SecretValue(new_secret))
                )
            updated = await db_update_space_db_connection(
                conn,
                space_id,
                current.id,
                label=body.label.strip(),
                target=target,
                params=params,
                identity=identity.username,
                server_version=identity.server_version,
            )
            if updated is None:
                raise ApiError("db_connection_not_found", status_code=404)
    except asyncpg.UniqueViolationError:
        raise ApiError("db_connection_duplicate", status_code=409) from None
    citing = await db_citing_counts(conn, DATABASES, space_id)
    return _db_payload(updated, citing, manage=True)


@router.post("/databases/{connection_id}/test")
async def test_space_database(
    conn: ConnDep,
    crypto: CryptoDep,
    user: SpaceConnectionsUse,
    space_id: uuid.UUID,
    connection_id: uuid.UUID,
) -> dict[str, object]:
    """Le test n'appelle que la cible enregistrée de la connexion, avec son secret."""
    current = await _database(conn, space_id, connection_id)
    await check_saved_db_connection(conn, crypto, current)
    citing = await db_citing_counts(conn, DATABASES, space_id)
    manage = await _can_manage(conn, user, space_id)
    return _db_payload(await _database(conn, space_id, connection_id), citing, manage)


@router.get("/databases/{connection_id}/schemas")
async def list_space_database_schemas(
    conn: ConnDep,
    crypto: CryptoDep,
    user: SpaceConnectionsUse,
    space_id: uuid.UUID,
    connection_id: uuid.UUID,
    database: str = "",
) -> dict[str, object]:
    """Les schémas d'une base de l'espace (ou d'une base personnelle de la personne dans
    l'espace), pour la liste à cocher d'une source (tickets d6c0e8f2 et 7ed258bb).
    Structure seulement, jamais de donnée."""
    found = await _database_to_explore(conn, user, space_id, connection_id)
    return await database_schemas(conn, crypto, found, database)


@router.get("/databases/{connection_id}/dbt-environments")
async def list_space_dbt_environments(
    conn: ConnDep,
    crypto: CryptoDep,
    user: SpaceConnectionsUse,
    space_id: uuid.UUID,
    connection_id: uuid.UUID,
) -> dict[str, object]:
    """Les environnements de déploiement d'un compte dbt Cloud de l'espace (ou d'un
    compte personnel de la personne dans l'espace), pour qu'une source en choisisse un
    (ticket 8871061f). Lecture seule, jamais le jeton."""
    found = await _database_to_explore(conn, user, space_id, connection_id)
    if found.engine != DBT_CLOUD:
        raise ApiError("db_connection_not_found", status_code=404)
    token = (await resolve_secret_value(conn, crypto, found.secret_slug)).reveal()
    try:
        environments = await asyncio.wait_for(
            DbtCloudEngine().list_environments(found.params, token),
            timeout=VERIFY_TIMEOUT_SECONDS * 3,
        )
    except DbEngineError as exc:
        raise ApiError(exc.code, status_code=400) from None
    except TimeoutError:
        raise ApiError("dbt_unreachable", status_code=400) from None
    return {"environments": [e.payload() for e in environments]}


@router.delete("/databases/{connection_id}", status_code=204)
async def delete_space_database(
    conn: ConnDep, user: SpacesAdmin, space_id: uuid.UUID, connection_id: uuid.UUID
) -> None:
    current = await _database(conn, space_id, connection_id)
    await refuse_if_cited(conn, user, DATABASES, current.slug, space_id)
    detail = {
        **await _audit_space(conn, space_id),
        "engine": current.engine,
        "target": current.target,
    }
    async with audited(
        conn, user, DELETED, AUDIT_DATABASE, current.id, current.label, detail
    ) as entry:
        entry.skip = not await db_delete_space_connection(conn, DATABASES, space_id, current.id)
    if entry.skip:
        raise ApiError("db_connection_not_found", status_code=404)


# --- Connexions d'API (ticket 06e4a2f2) --------------------------------------------------


class ApiCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str = ""
    slug: str = ""
    base_url: str = ""
    # none | bearer | basic | apikey | oauth2.
    auth_mode: str = apis.NONE
    # Réglages non secrets (`imports/api_auth.py`) : nom et emplacement d'une clé d'API ;
    # adresse du jeton, portée, audience, envoi de l'identifiant d'un client OAuth2.
    auth: dict[str, Any] | None = None
    # Basic : l'identifiant ; OAuth2 : l'identifiant du client. Rangé avec le secret.
    identifier: str = ""
    # Le jeton, la clé, le mot de passe ou le secret du client.
    secret: str = ""


class ApiUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str = ""
    base_url: str = ""
    auth_mode: str = apis.NONE
    auth: dict[str, Any] | None = None
    # Vides : le secret en place est gardé, si l'adresse où il part et le mode ne changent
    # pas. Basic et OAuth2 : l'identifiant et le secret se saisissent ensemble.
    identifier: str = ""
    secret: str = ""


def _api_payload(c: ApiConnection, citing: dict[str, int]) -> dict[str, object]:
    return {
        "id": str(c.id),
        "label": c.label,
        "slug": c.slug,
        "base_url": c.base_url,
        "auth_mode": c.auth_mode,
        # Non secrets : l'écran les montre et les modifie ; jamais rien du secret.
        "auth": dict(c.auth),
        "has_secret": bool(c.secret_slug),
        "last_status": c.last_status,
        "last_error_code": c.last_error_code,
        "last_checked_at": c.last_checked_at.isoformat() if c.last_checked_at else None,
        "used_by_imports": citing.get(c.slug, 0),
    }


async def _api(conn: ConnDep, space_id: uuid.UUID, connection_id: uuid.UUID) -> ApiConnection:
    found = await apis.db_get_api_connection(conn, space_id, connection_id)
    if found is None:
        raise ApiError("api_connection_not_found", status_code=404)
    return found


# Les refus des réglages non secrets, en codes de champ pour le formulaire.
_AUTH_FIELDS: dict[tuple[str, str], str] = {
    (apis.AUTH_INCOMPLETE, "auth.name"): "api_key_name_required",
    (apis.AUTH_INCOMPLETE, "auth.token_url"): "api_token_url_required",
    ("import_api_auth_invalid", "auth.name"): "api_key_name_invalid",
    ("import_api_auth_invalid", "auth.token_url"): "api_token_url_invalid",
}


def _api_form(
    label: str, base_url: str, mode: str, auth: dict[str, Any] | None, fields: list[str]
) -> tuple[str, AuthSettings]:
    """L'adresse de base et les réglages du formulaire, vérifiés ; chaque refus va dans
    `fields`."""
    if not label.strip():
        fields.append("label_required")
    try:
        base = check_base_url(base_url)
    except RestRequestError:
        fields.append("api_base_url_invalid")
        base = ""
    if mode not in apis.MODES:
        fields.append("api_auth_mode_invalid")
        return base, AuthSettings()
    try:
        return base, apis.check_auth(mode, auth)
    except RestRequestError as exc:
        fields.append(_AUTH_FIELDS.get((exc.code, exc.field), "api_auth_settings_invalid"))
        return base, AuthSettings()


def _entered_api_secret(mode: str, identifier: str, secret: str, fields: list[str]) -> str:
    """Le secret saisi, prêt à ranger ; vide : rien de saisi. Basic et OAuth2 : identifiant
    et secret ensemble, l'identifiant sans `:` (il sépare les deux dans la valeur rangée)."""
    identifier, secret = identifier.strip(), secret.strip()
    if mode in (BASIC, OAUTH2):
        if not identifier and not secret:
            return ""
        if not identifier:
            fields.append("api_identifier_required")
        elif ":" in identifier:
            fields.append("api_identifier_invalid")
        if not secret:
            fields.append("secret_required")
        return apis.secret_value(mode, identifier, secret)
    return secret if mode in apis.CATEGORY_OF_MODE else ""


async def _verify_api(
    conn: ConnDep, base: str, mode: str, settings: AuthSettings, value: SecretValue | None
) -> None:
    """Teste la connexion telle qu'elle sera enregistrée (`api_connections.verify`), dans un
    fil et avec les adresses internes admises par l'administrateur ; refus nommé (400)."""
    admitted = await internal_hosts.db_admitted(conn)
    try:
        await asyncio.to_thread(
            api_send.admitting, admitted, apis.verify, base, mode, settings, value
        )
    except RestError as exc:
        raise ApiError(exc.code, status_code=400, **exc.detail) from None


def _audit_api(base: str, mode: str, settings: AuthSettings) -> dict[str, object]:
    detail: dict[str, object] = {"base_url": base, "auth_mode": mode}
    if settings.token_url:
        detail["oauth2_endpoint"] = settings.token_url
    return detail


@router.post("/apis", status_code=201)
async def create_space_api(
    conn: ConnDep,
    crypto: CryptoDep,
    user: SpacesAdmin,
    space_id: uuid.UUID,
    body: ApiCreate,
) -> dict[str, object]:
    fields: list[str] = []
    mode = body.auth_mode
    base, settings = _api_form(body.label, body.base_url, mode, body.auth, fields)
    slug = _slug_or_refusal(body.slug, fields)
    value = _entered_api_secret(mode, body.identifier, body.secret, fields)
    if mode in apis.CATEGORY_OF_MODE and not value and "secret_required" not in fields:
        fields.append("secret_required")
    if fields:
        raise ApiError("invalid_request", status_code=400, fields=fields)
    if slug and await apis.db_api_slug_exists(conn, space_id, slug):
        raise ApiError("connection_slug_taken", status_code=409, slug=slug)
    secret = SecretValue(value) if value else None
    # Testée AVANT d'être enregistrée : rien n'est écrit si l'API refuse.
    await _verify_api(conn, base, mode, settings, secret)
    detail = {**await _audit_space(conn, space_id), **_audit_api(base, mode, settings)}
    category = apis.secret_category(mode)
    try:
        async with audited(conn, user, CREATED, AUDIT_API, detail=detail) as entry:
            secret_slug = (
                await db_create_space_secret(
                    conn,
                    space_id,
                    category=category,
                    label=body.label.strip(),
                    value_encrypted=crypto.encrypt(secret),
                )
                if category is not None and secret is not None
                else None
            )
            created = await apis.db_create_api_connection(
                conn,
                space_id,
                label=body.label.strip(),
                slug=slug,
                base_url=base,
                auth_mode=mode,
                auth=apis.auth_stored(settings),
                secret_slug=secret_slug,
                status=apis.VALID,
                error_code=None,
            )
            entry.target(created.id, created.label)
    except apis.ApiConnectionSlugTakenError:
        raise ApiError("connection_slug_taken", status_code=409, slug=slug) from None
    return _api_payload(created, {})


@router.put("/apis/{connection_id}")
async def update_space_api(
    conn: ConnDep,
    crypto: CryptoDep,
    user: SpacesAdmin,
    space_id: uuid.UUID,
    connection_id: uuid.UUID,
    body: ApiUpdate,
) -> dict[str, object]:
    current = await _api(conn, space_id, connection_id)
    fields: list[str] = []
    mode = body.auth_mode
    base, settings = _api_form(body.label, body.base_url, mode, body.auth, fields)
    value = _entered_api_secret(mode, body.identifier, body.secret, fields)
    category = apis.secret_category(mode)
    if not fields and category is not None and not value:
        # Le secret en place ne part que là où il a été confié, et dans sa forme : une autre
        # adresse de base, une autre adresse du jeton ou un autre mode exigent de le saisir.
        before = apis.settings_of(current)
        moved = http_destination(base) != http_destination(current.base_url) or (
            mode == OAUTH2
            and http_destination(settings.token_url) != http_destination(before.token_url)
        )
        if mode != current.auth_mode or not current.secret_slug:
            fields.append("secret_required")
        elif moved:
            fields.append("secret_required_new_address")
    if fields:
        raise ApiError("invalid_request", status_code=400, fields=fields)
    secret = (
        SecretValue(value)
        if value
        else await apis.db_connection_secret(conn, crypto, current)
        if category is not None
        else None
    )
    await _verify_api(conn, base, mode, settings, secret)
    detail = {
        **await _audit_space(conn, space_id),
        **_audit_api(base, mode, settings),
        "access_renewed": bool(value),
    }
    async with audited(conn, user, UPDATED, AUDIT_API, current.id, body.label.strip(), detail):
        secret_slug = current.secret_slug if category is not None else None
        if value and category is not None:
            if current.secret_slug and mode == current.auth_mode:
                await db_replace_space_secret(
                    conn, space_id, current.secret_slug, crypto.encrypt(SecretValue(value))
                )
            else:
                # Autre mode, autre catégorie : un nouveau secret, l'ancien part ensuite.
                secret_slug = await db_create_space_secret(
                    conn,
                    space_id,
                    category=category,
                    label=body.label.strip(),
                    value_encrypted=crypto.encrypt(SecretValue(value)),
                )
        updated = await apis.db_update_api_connection(
            conn,
            space_id,
            current.id,
            label=body.label.strip(),
            base_url=base,
            auth_mode=mode,
            auth=apis.auth_stored(settings),
            secret_slug=secret_slug,
            status=apis.VALID,
            error_code=None,
        )
        if updated is None:
            raise ApiError("api_connection_not_found", status_code=404)
        if current.secret_slug and current.secret_slug != secret_slug:
            await apis.db_delete_space_secret(conn, space_id, current.secret_slug)
    return _api_payload(updated, await db_imports_counts(conn, space_id))


@router.post("/apis/{connection_id}/test")
async def test_space_api(
    conn: ConnDep,
    crypto: CryptoDep,
    _: SpaceConnectionsUse,
    space_id: uuid.UUID,
    connection_id: uuid.UUID,
) -> dict[str, object]:
    """Le test n'appelle que l'adresse de base enregistrée (et l'adresse du jeton OAuth2 de
    la connexion), avec son secret ; l'état est gardé, le refus aussi."""
    current = await _api(conn, space_id, connection_id)
    secret = await apis.db_connection_secret(conn, crypto, current)
    try:
        await _verify_api(
            conn, current.base_url, current.auth_mode, apis.settings_of(current), secret
        )
        status, code = apis.VALID, None
    except ApiError as exc:
        status, code = apis.FAILED, exc.code
    await apis.db_set_api_status(conn, space_id, current.id, status, code)
    return _api_payload(
        await _api(conn, space_id, connection_id), await db_imports_counts(conn, space_id)
    )


@router.delete("/apis/{connection_id}", status_code=204)
async def delete_space_api(
    conn: ConnDep, user: SpacesAdmin, space_id: uuid.UUID, connection_id: uuid.UUID
) -> None:
    current = await _api(conn, space_id, connection_id)
    # Citée par un import publié de l'espace : refusée, avec la liste des imports.
    await refuse_if_cited_by_imports(conn, space_id, current.slug)
    detail = {
        **await _audit_space(conn, space_id),
        **_audit_api(current.base_url, current.auth_mode, apis.settings_of(current)),
    }
    async with audited(conn, user, DELETED, AUDIT_API, current.id, current.label, detail) as entry:
        entry.skip = not await apis.db_delete_api_connection(conn, space_id, current.id)
    if entry.skip:
        raise ApiError("api_connection_not_found", status_code=404)
