from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Annotated

import asyncpg
import httpx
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
    db_update_connection_status,
    resolve_connection_token,
)
from ossie_studio.connections.usage import FORGES, db_citing_counts, refuse_if_cited
from ossie_studio.crypto import CryptoService
from ossie_studio.deps import ConnDep, get_crypto, get_http_client_factory
from ossie_studio.errors import ApiError
from ossie_studio.forges.base import ForgeError
from ossie_studio.forges.registry import get_strategy, list_form_specs
from ossie_studio.models import Connection, User
from ossie_studio.secretstore.access import (
    SecretActor,
    can_remove_with_object,
    db_remove_secret_with_object,
    secret_actor,
)
from ossie_studio.secretstore.service import db_get_secret, resolve_secret_value
from ossie_studio.secretstore.targets import http_target
from ossie_studio.secretstore.usages import db_count_secret_usages
from ossie_studio.slugs import is_valid_slug
from ossie_studio.spaces.service import db_spaces_using_connection, visible_among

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


class ConnectionUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str = ""
    url: str = ""
    secret_slug: str = ""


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
    }


class SharedBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    shared: bool


async def _visible(
    conn: ConnDep, user: User, connection_id: uuid.UUID, *, manage: bool = False
) -> tuple[Connection, ownership.Viewer]:
    """La connexion, si `user` la voit (connexions par personne, 08/12/2026) ; inconnue
    sinon. `manage` : il doit aussi pouvoir la gérer (propriétaire, ou administrateur pour
    une connexion de l'application) ; une connexion partagée se voit sans se gérer."""
    found = await db_get_connection(conn, connection_id)
    who = await ownership.viewer(conn, user)
    if found is None or not ownership.can_see(found.owner_id, found.shared, who):
        raise ApiError("connection_not_found", status_code=404)
    if manage and not ownership.can_manage(found.owner_id, who):
        raise ApiError("forbidden", status_code=403)
    return found, who


async def _row(
    conn: ConnDep,
    c: Connection,
    who: ownership.Viewer,
    citing: dict[str, int],
    actor: SecretActor,
) -> dict[str, object]:
    secret = await db_get_secret(conn, c.secret_slug)
    others = await db_count_secret_usages(conn, c.secret_slug, exclude=("connections", c.id))
    spaces = await db_spaces_using_connection(conn, c.id)
    return {
        **_payload(c),
        "secret_slug": c.secret_slug,
        "secret_label": secret.label if secret is not None else c.secret_slug,
        "secret_used_by_others": others,
        # La case « supprimer aussi le secret » n'est proposée que si elle aura un
        # effet (ticket 0c59c37d) : la suppression répond 204 quelle que soit l'issue.
        "secret_deletable": secret is not None and can_remove_with_object(secret, actor),
        # « Utilisée par » : les espaces Git, et les sources publiées qui la citent
        # (`citing`, lu dans l'index des documents — ticket 7d7afcd3).
        "used_by_spaces": len(spaces),
        "used_by_sources": citing.get(c.slug, 0),
        **ownership.kind(c.owner_id, c.shared, who),
    }


@router.get("")
async def list_connections(conn: ConnDep, user: ConnectionsReadForSources) -> dict[str, object]:
    who = await ownership.viewer(conn, user)
    connections = [
        c for c in await db_list_connections(conn) if ownership.can_see(c.owner_id, c.shared, who)
    ]
    citing = await db_citing_counts(conn, FORGES)
    actor = await secret_actor(conn, user)
    return {"connections": [await _row(conn, c, who, citing, actor) for c in connections]}


@router.get("/forges")
async def list_forges(_: ConnectionsRead) -> dict[str, object]:
    # Menu « Ajouter une forge » : une entrée par stratégie enregistrée. Les
    # textes (nom, précision, portées) sont rendus par l'interface, par forge.
    return {
        "forges": [
            {
                "forge": spec.forge,
                "default_url": spec.default_url,
                "url_required": spec.url_required,
                "secret_category": spec.forge,
            }
            for spec in list_form_specs()
        ]
    }


@router.get("/{connection_id}/repositories")
async def list_connection_repositories(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ConnectionsReadForSources,
    http_client_factory: HttpFactoryDep,
    connection_id: uuid.UUID,
) -> dict[str, object]:
    connection, _who = await _visible(conn, user, connection_id)
    token = (await resolve_connection_token(conn, crypto, connection)).reveal()
    strategy = get_strategy(connection.forge)
    async with http_client_factory() as client:
        try:
            repos = await strategy.list_repositories(client, connection.url, token)
        except ForgeError as exc:
            # `reason` toujours présent (vide ici) : le message de `forge_permission_denied`
            # l'insère, absent l'écran montrerait « {{reason}} » (ticket 35a8631e).
            raise ApiError(exc.code, status_code=400, reason=exc.reason) from None
    return {
        # clone_url : l'adresse à rattacher à un espace (calculée par la forge),
        # url : la page web du dépôt.
        "repositories": [
            {
                "full_name": r.full_name,
                "url": r.url,
                "clone_url": strategy.git_clone_url(connection.url, r.full_name),
            }
            for r in repos
        ],
        "total": len(repos),
    }


@router.get("/{connection_id}/branches")
async def list_connection_branches(
    conn: ConnDep,
    crypto: CryptoDep,
    user: ConnectionsReadForSources,
    http_client_factory: HttpFactoryDep,
    connection_id: uuid.UUID,
    repo: str = "",
) -> dict[str, object]:
    """Branches d'un dépôt lisible par la connexion : sert à proposer la
    « branche suivie » d'une source Git."""
    connection, _who = await _visible(conn, user, connection_id)
    if not repo.strip():
        raise ApiError("invalid_request", status_code=400, fields=["repo_required"])
    token = (await resolve_connection_token(conn, crypto, connection)).reveal()
    strategy = get_strategy(connection.forge)
    async with http_client_factory() as client:
        try:
            branches = await strategy.list_branches(client, connection.url, token, repo.strip())
        except ForgeError as exc:
            raise ApiError(exc.code, status_code=400, reason=exc.reason) from None
        declared = await strategy.default_branch(client, connection.url, token, repo.strip())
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
    # Slug pris : refusé AVANT d'interroger la forge (pas d'appel réseau inutile).
    if slug and await db_connection_slug_exists(conn, slug):
        raise ApiError("connection_slug_taken", status_code=409, slug=slug)

    # Le jeton est un secret de la catégorie de la forge, désigné par son slug, et que
    # l'appelant a le droit de choisir (ticket 8b109524) : sinon, comme un slug inconnu.
    # Une connexion étant à la personne (08/12/2026), son propre secret est accepté. Un
    # secret partagé ne part que vers ses cibles (faille H4) : vers une autre forge, refus
    # nommé avant tout appel.
    url = body.url.strip().rstrip("/")
    target = http_target(url)
    secret = await ownership.db_connection_secret(
        conn, user, body.secret_slug.strip(), target=target
    )
    if secret is None or secret.category != body.forge:
        raise ApiError("connection_secret_invalid", status_code=400, slug=body.secret_slug.strip())
    token = (await resolve_secret_value(conn, crypto, secret.slug, target=target)).reveal()

    strategy = get_strategy(body.forge)
    # Vérification AVANT enregistrement : rien n'est écrit si la forge refuse.
    async with http_client_factory() as client:
        try:
            identity = await strategy.verify(client, url, token)
        except ForgeError as exc:
            raise ApiError(exc.code, status_code=400) from None

    try:
        async with audited(
            conn, user, CREATED, "connection", detail={"forge": body.forge, "url": url}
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
    current, _who = await _visible(conn, user, connection_id, manage=True)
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
    target = http_target(url)
    secret = await ownership.db_connection_secret(
        conn,
        user,
        body.secret_slug.strip(),
        saved=current.secret_slug if same_url else None,
        target=target,
    )
    if secret is None or secret.category != current.forge:
        raise ApiError("connection_secret_invalid", status_code=400, slug=body.secret_slug.strip())
    token = (await resolve_secret_value(conn, crypto, secret.slug, target=target)).reveal()

    # Vérification AVANT d'écrire : une modification refusée par la forge laisse
    # la connexion telle qu'elle était (les espaces qui s'en servent continuent).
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
    connection, _who = await _visible(conn, user, connection_id, manage=True)
    token = (await resolve_connection_token(conn, crypto, connection)).reveal()
    strategy = get_strategy(connection.forge)
    async with http_client_factory() as client:
        try:
            identity = await strategy.verify(client, connection.url, token)
        except ForgeError as exc:
            await db_update_connection_status(
                conn, connection_id, status="error", identity=None, error_code=exc.code
            )
            updated = await db_get_connection(conn, connection_id)
            assert updated is not None
            return _payload(updated)
    try:
        await db_update_connection_status(
            conn, connection_id, status="valid", identity=identity.username, error_code=None
        )
    except asyncpg.UniqueViolationError:
        # Ticket 4d787096 : le jeton désigne désormais le compte d'une autre connexion du
        # même propriétaire (unicité de la migration 0092). On le dit, comme
        # `test_db_connection`, sans réécrire l'identité. Hors transaction : la connexion
        # PostgreSQL reste utilisable pour ce second UPDATE.
        await db_update_connection_status(
            conn, connection_id, status="error", identity=None, error_code="connection_duplicate"
        )
    updated = await db_get_connection(conn, connection_id)
    assert updated is not None
    return _payload(updated)


@router.delete("/{connection_id}", status_code=204)
async def delete_connection(
    conn: ConnDep, user: ConnectionsWrite, connection_id: uuid.UUID, delete_secret: bool = False
) -> None:
    found, _who = await _visible(conn, user, connection_id, manage=True)
    # Une connexion utilisée par un ou plusieurs espaces Git ne se supprime pas. Le
    # refus les compte, et ne nomme que ceux que la personne voit (ticket c0e44166) : le
    # propriétaire d'une connexion partagée n'a pas forcément accès aux espaces qui
    # l'utilisent, comme pour `connection_used_by_sources` (ticket 7d7afcd3).
    spaces = await db_spaces_using_connection(conn, connection_id)
    if spaces:
        visible = await visible_among(conn, user, spaces)
        raise ApiError(
            "connection_in_use",
            status_code=409,
            count=len(spaces),
            spaces=", ".join(space.name for space in visible),
        )
    # Ni une connexion citée par des sources publiées (ticket 7d7afcd3).
    await refuse_if_cited(conn, user, FORGES, found.slug)
    current = await db_get_connection(conn, connection_id)
    secret_outcome = "kept"  # noqa: S105  (état journalisé, pas un secret)
    async with audited(
        conn, user, DELETED, "connection", connection_id, current.label if current else ""
    ) as entry:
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


@router.put("/{connection_id}/shared")
async def set_connection_shared(
    conn: ConnDep, user: ConnectionsWrite, connection_id: uuid.UUID, body: SharedBody
) -> dict[str, object]:
    """Partage la connexion avec les personnes qui lisent les connexions, ou retire ce
    partage (connexions par personne, 08/12/2026). Son propriétaire seul le règle."""
    current, who = await _visible(conn, user, connection_id, manage=True)
    detail = {"change": "shared" if body.shared else "unshared"}
    async with audited(conn, user, UPDATED, "connection", connection_id, current.label, detail):
        await ownership.db_set_shared(conn, "connections", connection_id, body.shared)
    updated = await db_get_connection(conn, connection_id)
    assert updated is not None
    citing = await db_citing_counts(conn, FORGES)
    return await _row(conn, updated, who, citing, await secret_actor(conn, user))
