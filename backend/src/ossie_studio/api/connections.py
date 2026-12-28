from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Annotated

import asyncpg
import httpx
import structlog
from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict

from ossie_studio.api.common import ConnectionsRead, ConnectionsWrite
from ossie_studio.api.connection_kinds import forge_kinds
from ossie_studio.audit.service import (
    CREATED,
    DELETED,
    UPDATED,
    audited,
    audited_secret_removal,
)
from ossie_studio.auth.service import db_get_user_by_id
from ossie_studio.connections import ownership, personal
from ossie_studio.connections.check import check_saved_connection
from ossie_studio.connections.forms import validate_connection
from ossie_studio.connections.service import (
    ConnectionDuplicateError,
    ConnectionSlugTakenError,
    db_connection_slug_exists,
    db_create_connection,
    db_delete_connection,
    db_get_connection,
    db_list_connections,
    db_update_connection,
    resolve_connection_token,
)
from ossie_studio.connections.usage import refuse_if_cited
from ossie_studio.crypto import CryptoService, SecretValue
from ossie_studio.deps import ConnDep, get_crypto, get_http_client_factory
from ossie_studio.errors import ApiError
from ossie_studio.forges.base import ForgeError, ForgeIdentity
from ossie_studio.forges.registry import get_strategy
from ossie_studio.forges.repository_name import REPOSITORY_INVALID, repository_name_valid
from ossie_studio.models import Connection, GitSpace, User
from ossie_studio.secretstore.access import (
    SecretActor,
    can_remove_with_object,
    db_remove_secret_with_object,
    secret_actor,
)
from ossie_studio.secretstore.service import db_create_secret, db_get_secret, resolve_secret_value
from ossie_studio.secretstore.usages import db_count_secret_usages
from ossie_studio.slugs import is_valid_slug

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/api/connections")

CryptoDep = Annotated[CryptoService, Depends(get_crypto)]
HttpFactoryDep = Annotated[Callable[[], httpx.AsyncClient], Depends(get_http_client_factory)]


class ConnectionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str = ""
    # Optionnel : l'interface le déduit du libellé et le laisse corriger.
    # Absent, le serveur le déduit lui-même (appels antérieurs à ce champ).
    slug: str = ""
    forge: str = ""
    url: str = ""
    secret_slug: str = ""
    # L'espace où la connexion est déclarée (ticket 88bc0595) : obligatoire.
    space_id: str = ""


class ConnectionUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str = ""
    url: str = ""
    secret_slug: str = ""


class SecretReplace(BaseModel):
    """Le nouveau jeton, saisi en valeur : il n'est jamais relu."""

    model_config = ConfigDict(extra="forbid")
    value: str = ""


class SpaceChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    space_id: str = ""


def _payload(c: Connection) -> dict[str, object]:
    # Jamais le jeton : seulement de quoi afficher la ligne. Le slug du secret
    # (une référence, pas la valeur) est utile pour piloter la suppression.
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
        "space_id": str(c.space_id) if c.space_id else None,
    }


async def _visible(
    conn: ConnDep, user: User, connection_id: uuid.UUID
) -> tuple[Connection, ownership.Viewer]:
    """La connexion, si `user` la voit (connexions par personne, 08/12/2026) ; inconnue
    sinon. Qui la voit la gère : son propriétaire, ou un administrateur global
    (`ownership.can_see`)."""
    found = await db_get_connection(conn, connection_id)
    who = await ownership.viewer(conn, user)
    if found is None or not ownership.can_see(found.owner_id, who):
        raise ApiError("connection_not_found", status_code=404)
    return found, who


async def _usable(conn: ConnDep, user: User, connection_id: uuid.UUID) -> Connection:
    """La connexion, si `user` peut se servir de son jeton (`ownership.can_use`) ; inconnue
    sinon, même pour l'administrateur global qui la voit."""
    found = await db_get_connection(conn, connection_id)
    who = await ownership.viewer(conn, user)
    if found is None or not ownership.can_use(found.owner_id, who):
        raise ApiError("connection_not_found", status_code=404)
    return found


async def declared_space(conn: ConnDep, person: User, raw: str) -> uuid.UUID:
    """L'espace où `person` déclare une connexion personnelle ; refus 403 unique pour un
    espace absent, inconnu ou sans les droits (ticket 88bc0595)."""
    space_id = personal.parse_space_id(raw)
    if space_id is None or not await personal.can_declare_in(conn, person, space_id):
        raise ApiError(personal.SPACE_FORBIDDEN, status_code=403)
    return space_id


async def owner_of(conn: ConnDep, owner_id: uuid.UUID | None) -> User | None:
    return await db_get_user_by_id(conn, owner_id) if owner_id is not None else None


def spaces_payload(spaces: list[GitSpace]) -> dict[str, object]:
    return {"spaces": [{"id": str(s.id), "name": s.name} for s in spaces]}


async def _row(
    conn: ConnDep,
    c: Connection,
    who: ownership.Viewer,
    actor: SecretActor,
) -> dict[str, object]:
    secret = await db_get_secret(conn, c.secret_slug)
    others = await db_count_secret_usages(conn, c.secret_slug, exclude=("connections", c.id))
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
async def list_connections(conn: ConnDep, user: ConnectionsRead) -> dict[str, object]:
    who = await ownership.viewer(conn, user)
    connections = [c for c in await db_list_connections(conn) if ownership.can_see(c.owner_id, who)]
    actor = await secret_actor(conn, user)
    return {"connections": [await _row(conn, c, who, actor) for c in connections]}


@router.get("/forges")
async def list_forges(_: ConnectionsRead) -> dict[str, object]:
    # Menu « Ajouter une forge » : une entrée par stratégie enregistrée.
    return {"forges": forge_kinds()}


@router.get("/spaces")
async def list_declarable_spaces(conn: ConnDep, user: ConnectionsRead) -> dict[str, object]:
    """Les espaces où la personne peut déclarer une connexion personnelle (forge, base ou
    org Salesforce) : ceux où elle a `sources:declare` ou `spaces:admin`."""
    return spaces_payload(await personal.db_declarable_spaces(conn, user))


@router.get("/{connection_id}/spaces")
async def list_connection_spaces(
    conn: ConnDep, user: ConnectionsRead, connection_id: uuid.UUID
) -> dict[str, object]:
    """Les espaces où rattacher une connexion qui n'en a pas : ceux où son propriétaire
    a les droits de déclarer, que la demande vienne de lui ou d'un administrateur global."""
    current, _who = await _visible(conn, user, connection_id)
    owner = await owner_of(conn, current.owner_id)
    if owner is None or current.space_id is not None:
        return {"spaces": []}
    return spaces_payload(await personal.db_declarable_spaces(conn, owner))


@router.get("/{connection_id}/repositories")
async def list_connection_repositories(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ConnectionsRead,
    http_client_factory: HttpFactoryDep,
    connection_id: uuid.UUID,
) -> dict[str, object]:
    connection = await _usable(conn, user, connection_id)
    return await forge_repositories(conn, crypto, http_client_factory, connection)


async def forge_repositories(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    http_client_factory: Callable[[], httpx.AsyncClient],
    connection: Connection,
) -> dict[str, object]:
    """Les dépôts que lit la connexion, déjà autorisée par l'appelant (connexion
    personnelle visible, ou connexion de l'espace du chemin)."""
    token = (await resolve_connection_token(conn, crypto, connection)).reveal()
    strategy = get_strategy(connection.forge)
    async with http_client_factory() as client:
        try:
            repos = await strategy.list_repositories(client, connection.url, token)
        except ForgeError as exc:
            # `reason` toujours présent (vide ici) : le message de `forge_permission_denied`
            # l'insère, absent l'écran montrerait « {{reason}} » (ticket 35a8631e).
            raise ApiError(exc.code, status_code=400, reason=exc.reason) from None
    # Un nom que la règle des sources refuse (ticket ad34d808) ne pourrait pas être cité :
    # il n'est pas proposé, et ne fait pas échouer toute la liste.
    citable = [r for r in repos if repository_name_valid(r.full_name)]
    return {
        # clone_url : l'adresse à rattacher à un espace (calculée par la forge),
        # url : la page web du dépôt.
        "repositories": [
            {
                "full_name": r.full_name,
                "url": r.url,
                "clone_url": strategy.git_clone_url(connection.url, r.full_name),
            }
            for r in citable
        ],
        "total": len(citable),
    }


@router.get("/{connection_id}/branches")
async def list_connection_branches(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ConnectionsRead,
    http_client_factory: HttpFactoryDep,
    connection_id: uuid.UUID,
    repo: str = "",
) -> dict[str, object]:
    """Branches d'un dépôt lisible par la connexion : sert à proposer la
    « branche suivie » d'une source Git."""
    connection = await _usable(conn, user, connection_id)
    return await forge_branches(conn, crypto, http_client_factory, connection, repo)


async def forge_branches(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    http_client_factory: Callable[[], httpx.AsyncClient],
    connection: Connection,
    repo: str,
) -> dict[str, object]:
    """Les branches d'un dépôt lu par la connexion, déjà autorisée par l'appelant, et la
    branche à présélectionner."""
    if not repo.strip():
        raise ApiError("invalid_request", status_code=400, fields=["repo_required"])
    # Le nom tel que saisi, sous la règle du manifeste (ticket ad34d808) : refusé ici
    # avant même de lire le jeton, et jamais envoyé à la forge.
    if not repository_name_valid(repo):
        raise ApiError(REPOSITORY_INVALID, status_code=400)
    token = (await resolve_connection_token(conn, crypto, connection)).reveal()
    strategy = get_strategy(connection.forge)
    async with http_client_factory() as client:
        try:
            branches = await strategy.list_branches(client, connection.url, token, repo)
        except ForgeError as exc:
            raise ApiError(exc.code, status_code=400, reason=exc.reason) from None
        declared = await strategy.default_branch(client, connection.url, token, repo)
    return {"branches": branches, "default": pick_default_branch(branches, declared)}


def pick_default_branch(branches: list[str], declared: str | None) -> str:
    """Présélection de la « branche suivie » : celle que la forge déclare par
    défaut, sinon main, master ou root (dans cet ordre), sinon aucune."""
    for candidate in (declared, "main", "master", "root"):
        if candidate and candidate in branches:
            return candidate
    return ""


@router.post("", status_code=201)
async def create_connection(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ConnectionsWrite,
    http_client_factory: HttpFactoryDep,
    body: ConnectionCreate,
) -> dict[str, object]:
    errors = validate_connection(body.label, body.forge, body.url, body.secret_slug)
    slug = body.slug.strip()
    if slug and not is_valid_slug(slug):
        errors.append("connection_slug_invalid")
    if errors:
        raise ApiError("invalid_request", status_code=400, fields=errors)
    space_id = await declared_space(conn, user, body.space_id)
    # Slug pris dans l'espace, par une connexion d'espace ou personnelle : refusé AVANT
    # d'interroger la forge (pas d'appel réseau inutile).
    if slug and await db_connection_slug_exists(conn, slug, space_id):
        raise ApiError("connection_slug_taken", status_code=409, slug=slug)

    # Le jeton est un secret de la catégorie de la forge, désigné par son slug, et que
    # l'appelant a le droit de choisir (ticket 8b109524) : sinon, comme un slug inconnu.
    # Une connexion étant à la personne (08/12/2026), son propre secret est accepté.
    url = body.url.strip().rstrip("/")
    secret = await ownership.db_connection_secret(conn, user, body.secret_slug.strip())
    if secret is None or secret.category != body.forge:
        raise ApiError("connection_secret_invalid", status_code=400, slug=body.secret_slug.strip())
    token = (await resolve_secret_value(conn, crypto, secret.slug)).reveal()

    strategy = get_strategy(body.forge)
    # Vérification AVANT enregistrement : rien n'est écrit si la forge refuse.
    async with http_client_factory() as client:
        try:
            identity = await strategy.verify(client, url, token)
        except ForgeError as exc:
            raise ApiError(exc.code, status_code=400) from None

    try:
        async with audited(
            conn,
            user,
            CREATED,
            "connection",
            detail={"forge": body.forge, "url": url, "space_id": str(space_id)},
        ) as entry:
            connection = await db_create_connection(
                conn,
                label=body.label.strip(),
                forge=body.forge,
                url=url,
                secret_slug=secret.slug,
                identity=identity,
                slug=slug,
                owner_id=user.id,
                space_id=space_id,
            )
            entry.target(connection.id, connection.label)
    except ConnectionSlugTakenError:
        raise ApiError("connection_slug_taken", status_code=409, slug=slug) from None
    except ConnectionDuplicateError:
        raise ApiError("connection_duplicate", status_code=409) from None
    return _payload(connection)


@router.put("/{connection_id}")
async def update_connection(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ConnectionsWrite,
    http_client_factory: HttpFactoryDep,
    connection_id: uuid.UUID,
    body: ConnectionUpdate,
) -> dict[str, object]:
    current, _who = await _visible(conn, user, connection_id)
    # Mêmes règles qu'à la création ; la forge (figée) vient de la connexion.
    errors = validate_connection(body.label, current.forge, body.url, body.secret_slug)
    if errors:
        raise ApiError("invalid_request", status_code=400, fields=errors)
    url = body.url.strip().rstrip("/")
    # Le secret déjà enregistré reste accepté ; un autre doit pouvoir être choisi par
    # l'appelant (ticket 8b109524). Vers une autre adresse, le secret en place doit lui
    # aussi pouvoir être choisi (ticket 381fa462) : la vérification ci-dessous lui
    # enverrait le jeton.
    same_url = url == current.url.rstrip("/")
    # L'administrateur global qui gère la connexion d'une autre personne ne lui choisit pas
    # de secret : le secret en place seul, à la même adresse. Le jeton se remplace par sa
    # valeur (`replace_connection_secret`).
    others = current.owner_id is not None and current.owner_id != user.id
    secret = (
        await ownership.db_connection_secret(
            conn, user, body.secret_slug.strip(), saved=current.secret_slug if same_url else None
        )
        if not others or (same_url and body.secret_slug.strip() == current.secret_slug)
        else None
    )
    if secret is None or secret.category != current.forge:
        raise ApiError("connection_secret_invalid", status_code=400, slug=body.secret_slug.strip())
    token = (await resolve_secret_value(conn, crypto, secret.slug)).reveal()

    # Vérification AVANT d'écrire : une modification refusée par la forge laisse
    # la connexion telle qu'elle était.
    async with http_client_factory() as client:
        try:
            identity = await get_strategy(current.forge).verify(client, url, token)
        except ForgeError as exc:
            raise ApiError(exc.code, status_code=400) from None
    try:
        async with audited(
            conn, user, UPDATED, "connection", connection_id, body.label.strip(), {"url": url}
        ) as entry:
            updated = await db_update_connection(
                conn,
                connection_id,
                label=body.label.strip(),
                url=url,
                secret_slug=secret.slug,
                identity=identity,
            )
            entry.skip = updated is None
    except ConnectionDuplicateError:
        raise ApiError("connection_duplicate", status_code=409) from None
    if updated is None:
        raise ApiError("connection_not_found", status_code=404)
    return _payload(updated)


@router.post("/{connection_id}/test")
async def test_connection(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ConnectionsWrite,
    http_client_factory: HttpFactoryDep,
    connection_id: uuid.UUID,
) -> dict[str, object]:
    connection, _who = await _visible(conn, user, connection_id)
    await check_saved_connection(conn, crypto, http_client_factory, connection)
    updated = await db_get_connection(conn, connection_id)
    assert updated is not None
    return _payload(updated)


@router.delete("/{connection_id}", status_code=204)
async def delete_connection(
    conn: ConnDep, user: ConnectionsWrite, connection_id: uuid.UUID, delete_secret: bool = False
) -> None:
    current, _who = await _visible(conn, user, connection_id)
    # Aucun espace Git n'utilise une connexion d'ici : la connexion du dépôt d'un espace
    # appartient à l'espace (ticket fd8c350e, imposé par une clé étrangère). Sa suppression
    # est refusée par la section « Connexions de l'espace ».
    # Une connexion personnelle citée par des sources publiées de son espace ne se
    # supprime pas (règle 7d7afcd3, étendue par le ticket 88bc0595).
    if current.space_id is not None:
        await refuse_if_cited(conn, user, "connections", current.slug, current.space_id)
    secret_outcome = "kept"  # noqa: S105  (état journalisé, pas un secret)
    async with audited(conn, user, DELETED, "connection", connection_id, current.label) as entry:
        secret_slug = await db_delete_connection(conn, connection_id)
        entry.skip = secret_slug is None
    if secret_slug is None:
        raise ApiError("connection_not_found", status_code=404)
    # Le secret ne part que si demandé, s'il n'est plus utilisé par rien d'autre
    # (vérifié à l'instant, la connexion étant déjà supprimée) ET si l'appelant a le
    # droit de le supprimer (ticket 8b109524).
    if delete_secret:
        slug = secret_slug
        secret_outcome = await audited_secret_removal(
            conn, user, slug, lambda: db_remove_secret_with_object(conn, user, slug)
        )
    log.info("connection_removed", secret=secret_outcome)


@router.post("/{connection_id}/secret")
async def replace_connection_secret(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ConnectionsWrite,
    http_client_factory: HttpFactoryDep,
    connection_id: uuid.UUID,
    body: SecretReplace,
) -> dict[str, object]:
    """Remplace le jeton d'une connexion par la valeur saisie (ticket 88bc0595) : son
    propriétaire, ou un administrateur global, qui ne voit jamais la valeur. Le jeton est
    vérifié auprès de la forge, à l'adresse enregistrée seulement, AVANT d'être rangé.
    Il est rangé dans un nouveau secret du propriétaire de la connexion (de l'application
    pour une connexion de l'application) : l'ancien, que d'autres objets peuvent citer, ne
    change pas."""
    current, _who = await _visible(conn, user, connection_id)
    value = body.value.strip()
    if not value:
        raise ApiError("invalid_request", status_code=400, fields=["secret_required"])
    identity = await _verify(http_client_factory, current.forge, current.url, value)
    async with audited(
        conn,
        user,
        UPDATED,
        "connection",
        connection_id,
        current.label,
        {"access_renewed": True},
    ):
        secret = await db_create_secret(
            conn,
            f"{current.slug}-{uuid.uuid4().hex[:8]}",
            current.label,
            current.forge,
            crypto.encrypt(SecretValue(value)),
            current.owner_id,
        )
        try:
            updated = await db_update_connection(
                conn,
                connection_id,
                label=current.label,
                url=current.url,
                secret_slug=secret.slug,
                identity=identity,
            )
        except ConnectionDuplicateError:
            raise ApiError("connection_duplicate", status_code=409) from None
    if updated is None:
        raise ApiError("connection_not_found", status_code=404)
    return _payload(updated)


async def _verify(
    factory: Callable[[], httpx.AsyncClient], forge: str, url: str, token: str
) -> ForgeIdentity:
    async with factory() as client:
        try:
            return await get_strategy(forge).verify(client, url, token)
        except ForgeError as exc:
            raise ApiError(exc.code, status_code=400) from None


@router.post("/{connection_id}/space")
async def attach_connection_space(
    conn: ConnDep, user: ConnectionsWrite, connection_id: uuid.UUID, body: SpaceChoice
) -> dict[str, object]:
    """Choisit, une fois, l'espace d'une connexion personnelle qui n'en a pas (ticket
    88bc0595) : son propriétaire ou un administrateur global, parmi les espaces où le
    **propriétaire** a les droits de déclarer."""
    current, _who = await _visible(conn, user, connection_id)
    owner = await owner_of(conn, current.owner_id)
    if owner is None:
        # Une connexion de l'application n'est à personne : elle n'a pas d'espace.
        raise ApiError("connection_not_found", status_code=404)
    if current.space_id is not None:
        raise ApiError(personal.SPACE_ALREADY_SET, status_code=409)
    space_id = await declared_space(conn, owner, body.space_id)
    try:
        async with audited(
            conn,
            user,
            UPDATED,
            "connection",
            connection_id,
            current.label,
            {"space_id": str(space_id)},
        ) as entry:
            attached = await personal.db_attach_space(conn, "connections", connection_id, space_id)
            entry.skip = not attached
    except asyncpg.UniqueViolationError as exc:
        if exc.constraint_name == "uq_space_connection_slug":
            raise ApiError("connection_slug_taken", status_code=409, slug=current.slug) from None
        raise ApiError("connection_duplicate", status_code=409) from None
    if not attached:
        raise ApiError(personal.SPACE_ALREADY_SET, status_code=409)
    updated = await db_get_connection(conn, connection_id)
    assert updated is not None
    return _payload(updated)
