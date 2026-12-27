from __future__ import annotations

import uuid
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from typing import Annotated

import httpx
import structlog
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict

from ossie_studio.api.common import AdminUser, OidcRead, OidcWrite
from ossie_studio.audit.service import (
    CREATED,
    DELETED,
    UPDATED,
    AuditEntry,
    audited,
    audited_secret_removal,
)
from ossie_studio.deps import ConnDep, get_http_client_factory
from ossie_studio.errors import ApiError
from ossie_studio.models import User
from ossie_studio.oidc.discovery_cache import connector_discovery_status
from ossie_studio.oidc.forms import DEFAULT_SCOPES, parse_connector, parse_login_routing
from ossie_studio.oidc.mapping import (
    MappingDuplicateError,
    create_mapping,
    db_list_mappings,
    db_set_roles_claim,
    order_mappings,
    remove_mapping,
)
from ossie_studio.oidc.provider import DiscoveryError, discover
from ossie_studio.oidc.redirect import public_callback_url
from ossie_studio.oidc.service import (
    ConnectorSlugTakenError,
    EmailDomainTakenError,
    IssuerAlreadyDeclaredError,
    db_count_identities_for_issuer,
    db_create_connector,
    db_delete_connector,
    db_get_connector,
    db_list_connectors,
    db_set_login_routing,
)
from ossie_studio.profiles.service import db_get_profile, db_list_profiles
from ossie_studio.secretstore.access import db_application_secret, db_remove_secret_with_object
from ossie_studio.slugs import free_slug, is_valid_slug, slugify
from ossie_studio.teams.service import db_list_teams_for_connector, db_set_team_claim
from ossie_studio.users.grants import GrantRefusedError
from ossie_studio.users.service import db_count_pinned_users

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/api/oidc/connectors")

# Qui règle quoi. Un connecteur décide QUI peut ouvrir une session (le fournisseur affirme
# l'adresse, le pont email la rattache à un compte ; les revendications choisissent le profil
# et l'équipe) et OÙ part le secret du client (le point /token que désigne la découverte de
# l'issuer). Déclarer un connecteur, ses domaines et sa phrase de connexion, ses
# revendications des rôles et de l'équipe est donc réservé à l'administrateur (`AdminUser`) :
# laissé à `oidc:write`, ce droit délégué ouvrait la session d'un administrateur par un
# fournisseur choisi par le titulaire, et envoyait chez lui un secret partagé. `oidc:write`
# garde ce qui n'ouvre aucune porte : lire, retirer un connecteur, et les correspondances de
# rôle, qui ne donnent jamais plus que les droits de leur auteur (`add_mapping`).

HttpFactoryDep = Annotated[Callable[[], httpx.AsyncClient], Depends(get_http_client_factory)]

OIDC_SECRET_CATEGORY = "oidc"  # noqa: S105  (nom de catégorie, pas un secret)


class ConnectorCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str = ""
    # Optionnel : déduit du libellé par l'écran (règle libellé → slug), modifiable.
    slug: str = ""
    issuer: str = ""
    client_id: str = ""
    client_secret_slug: str = ""
    scopes: str = DEFAULT_SCOPES
    # Orientation à la connexion (ticket 145b1414), saisie libre : « @example.com ».
    email_domains: str = ""
    login_prompt: str = ""


class LoginRoutingBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email_domains: str = ""
    login_prompt: str = ""


class RolesClaimBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    roles_claim: str = ""


class TeamClaimBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    team_claim: str = ""


class MappingBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role_value: str = ""
    profile_id: str = ""


class MappingReorderBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order: list[str] = []


@router.get("")
async def list_connectors(request: Request, conn: ConnDep, _: OidcRead) -> dict[str, object]:
    connectors = await db_list_connectors(conn)
    profile_names = {p.id: p.name for p in await db_list_profiles(conn)}
    rows = []
    for c in connectors:
        mappings = await db_list_mappings(conn, c.id)
        teams = await db_list_teams_for_connector(conn, c.id)
        rows.append(
            {
                "id": str(c.id),
                "label": c.label,
                "slug": c.slug,
                "issuer": c.issuer,
                "accounts": await db_count_identities_for_issuer(conn, c.issuer),
                "client_secret_slug": c.client_secret_slug,
                "roles_claim": c.roles_claim,
                "team_claim": c.team_claim,
                "email_domains": list(c.email_domains),
                "login_prompt": c.login_prompt,
                "mappings": [
                    {
                        "id": str(m.id),
                        "role_value": m.role_value,
                        "profile_id": str(m.profile_id),
                        "profile_name": profile_names.get(m.profile_id),
                    }
                    for m in mappings
                ],
                # Équipes venues de ce connecteur (affichage seulement).
                # `label` : ce qu'on affiche (ticket 9b3c392d) ; `name` : la valeur du claim.
                "teams": [
                    {"id": str(t.id), "name": t.name, "label": t.shown, "slug": t.slug}
                    for t in teams
                ],
            }
        )
    return {
        "connectors": rows,
        "default_scopes": DEFAULT_SCOPES,
        "pinned_count": await db_count_pinned_users(conn),
        # URL de retour UNIQUE à déclarer chez le fournisseur (tous connecteurs).
        "callback_url": public_callback_url(request),
    }


class IssuerBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    issuer: str = ""


@router.post("/check-discovery")
async def check_discovery(
    _: AdminUser, http_client_factory: HttpFactoryDep, body: IssuerBody
) -> dict[str, bool]:
    # Vérification à la demande, sans rien enregistrer : alimente le bouton
    # « Vérifier la découverte » du dialogue d'ajout, réservé comme lui à l'administrateur
    # (le serveur appelle l'adresse saisie).
    issuer = body.issuer.strip().rstrip("/")
    if not issuer:
        return {"ok": False}
    async with http_client_factory() as client:
        try:
            await discover(client, issuer)
        except DiscoveryError:
            return {"ok": False}
    return {"ok": True}


@router.get("/discovery")
async def connectors_discovery(
    conn: ConnDep, _: OidcRead, http_client_factory: HttpFactoryDep
) -> dict[str, str]:
    # Sondé à part de la liste (réseau) : « ok » ou « unreachable » par
    # connecteur, mis en cache quelques minutes. Jamais bloquant.
    connectors = await db_list_connectors(conn)
    return {
        str(c.id): await connector_discovery_status(http_client_factory, c.issuer)
        for c in connectors
    }


@router.post("", status_code=201)
async def create_connector(
    conn: ConnDep,
    user: AdminUser,
    http_client_factory: HttpFactoryDep,
    body: ConnectorCreate,
) -> dict[str, str]:
    form = parse_connector(body.label, body.issuer, body.client_id, body.scopes)
    routing = parse_login_routing(body.email_domains, body.login_prompt)
    form.errors.extend(routing.errors)
    connector_slug = body.slug.strip()
    if connector_slug and not is_valid_slug(connector_slug):
        form.errors.append("connector_slug_invalid")
    if form.errors:
        raise ApiError("invalid_request", status_code=400, fields=form.errors)
    if not connector_slug:
        connector_slug = await free_slug(
            conn, "oidc_connectors", slugify(form.label, fallback="connecteur")
        )
    elif await conn.fetchval("SELECT 1 FROM oidc_connectors WHERE slug = $1", connector_slug):
        raise ApiError("oidc_connector_slug_taken", status_code=409, slug=connector_slug)

    # Le client secret est un secret de catégorie « oidc », désigné par son slug
    # et jamais saisi ici. On vérifie qu'il existe, que l'appelant a le droit de le
    # choisir (ticket 8b109524) et qu'il est bien de cette catégorie avant tout
    # (local, pas de réseau).
    slug = body.client_secret_slug.strip()
    if not slug:
        raise ApiError("invalid_request", status_code=400, fields=["client_secret_required"])
    secret = await db_application_secret(conn, user, slug)
    if secret is None or secret.category != OIDC_SECRET_CATEGORY:
        raise ApiError("oidc_secret_invalid", status_code=400, slug=slug)

    # On interroge la découverte AVANT d'enregistrer.
    async with http_client_factory() as client:
        try:
            await discover(client, form.issuer)
        except DiscoveryError:
            raise ApiError("oidc_issuer_unreachable", status_code=400, issuer=form.issuer) from None

    try:
        async with audited(
            conn, user, CREATED, "oidc_connector", detail={"issuer": form.issuer}
        ) as entry:
            connector = await db_create_connector(
                conn, form.label, form.issuer, form.client_id, slug, form.scopes, connector_slug
            )
            entry.target(connector.id, connector.label)
            if routing.email_domains or routing.login_prompt:
                await db_set_login_routing(
                    conn, connector.id, routing.email_domains, routing.login_prompt
                )
    except ConnectorSlugTakenError:
        raise ApiError("oidc_connector_slug_taken", status_code=409, slug=connector_slug) from None
    except IssuerAlreadyDeclaredError:
        raise ApiError(
            "oidc_issuer_already_declared", status_code=409, issuer=form.issuer
        ) from None
    except EmailDomainTakenError as taken:
        raise _domain_taken(taken) from None
    log.info("oidc_connector_created", issuer=form.issuer)
    return {"id": str(connector.id)}


@router.delete("/{connector_id}", status_code=204)
async def delete_connector(
    conn: ConnDep, user: OidcWrite, connector_id: uuid.UUID, delete_secret: bool = False
) -> None:
    connector = await db_get_connector(conn, connector_id)
    if connector is None:
        raise ApiError("not_found", status_code=404)
    # Les comptes rattachés et leur couple (issuer, sub) sont conservés : seul le
    # connecteur disparaît. Le secret ne part que si l'administrateur l'a demandé,
    # qu'aucun autre objet ne l'utilise (vérifié côté serveur, à l'instant) ET que
    # l'appelant a le droit de le supprimer (ticket 8b109524).
    secret_outcome = "kept"  # noqa: S105  (état journalisé, pas un secret)
    async with audited(
        conn,
        user,
        DELETED,
        "oidc_connector",
        connector_id,
        connector.label,
        {"issuer": connector.issuer},
    ):
        await db_delete_connector(conn, connector_id)
    if delete_secret:
        slug = connector.client_secret_slug
        secret_outcome = await audited_secret_removal(
            conn, user, slug, lambda: db_remove_secret_with_object(conn, user, slug)
        )
    log.info("oidc_connector_deleted", issuer=connector.issuer, secret=secret_outcome)


async def _require_connector(conn: ConnDep, connector_id: uuid.UUID) -> str:
    """Libellé du connecteur (pour l'audit) ; 404 s'il n'existe pas."""
    connector = await db_get_connector(conn, connector_id)
    if connector is None:
        raise ApiError("not_found", status_code=404)
    return connector.label


def _connector_changed(
    conn: ConnDep, user: User, connector_id: uuid.UUID, label: str, change: str
) -> AbstractAsyncContextManager[AuditEntry]:
    """Un réglage du connecteur change (revendications, correspondances) : une
    ligne « modifié » qui dit lequel."""
    return audited(conn, user, UPDATED, "oidc_connector", connector_id, label, {"change": change})


@router.put("/{connector_id}/roles-claim")
async def set_roles_claim(
    conn: ConnDep, user: AdminUser, connector_id: uuid.UUID, body: RolesClaimBody
) -> dict[str, bool]:
    # Réservé à l'administrateur : lire les rôles dans une revendication que la personne
    # règle elle-même chez le fournisseur ferait jouer, pour elle, les correspondances déjà
    # posées, jusqu'au profil Administrateur.
    label = await _require_connector(conn, connector_id)
    async with _connector_changed(conn, user, connector_id, label, "roles_claim"):
        await db_set_roles_claim(conn, connector_id, body.roles_claim.strip())
    log.info("oidc_roles_claim_set", connector_id=str(connector_id))
    return {"ok": True}


@router.put("/{connector_id}/login-routing")
async def set_login_routing(
    conn: ConnDep, user: AdminUser, connector_id: uuid.UUID, body: LoginRoutingBody
) -> dict[str, object]:
    """Domaines d'email attendus et phrase de l'écran de connexion. Un domaine ne
    peut être rattaché qu'à un seul connecteur (ticket 4cdd787d) : refus nommé.

    Réservé à l'administrateur : l'écran de connexion envoie les personnes de ces domaines
    vers ce fournisseur, et un domaine déclaré le fait autorité sur ces adresses, jusqu'au
    rattachement d'un compte administrateur (`oidc.service.resolve_federated_login`)."""
    label = await _require_connector(conn, connector_id)
    routing = parse_login_routing(body.email_domains, body.login_prompt)
    if routing.errors:
        raise ApiError("invalid_request", status_code=400, fields=routing.errors)
    try:
        async with _connector_changed(conn, user, connector_id, label, "login_routing"):
            await db_set_login_routing(
                conn, connector_id, routing.email_domains, routing.login_prompt
            )
    except EmailDomainTakenError as taken:
        raise _domain_taken(taken) from None
    log.info(
        "oidc_login_routing_set", connector_id=str(connector_id), domains=len(routing.email_domains)
    )
    return {"email_domains": routing.email_domains, "login_prompt": routing.login_prompt}


def _domain_taken(taken: EmailDomainTakenError) -> ApiError:
    return ApiError(
        "oidc_domain_taken", status_code=409, domain=taken.domain, connector=taken.label
    )


@router.put("/{connector_id}/team-claim")
async def set_team_claim(
    conn: ConnDep, user: AdminUser, connector_id: uuid.UUID, body: TeamClaimBody
) -> dict[str, bool]:
    # Réservé à l'administrateur, comme la revendication des rôles : une équipe de ce
    # connecteur peut porter un profil, et une revendication que la personne règle elle-même
    # la ferait entrer dans l'équipe de son choix.
    label = await _require_connector(conn, connector_id)
    async with _connector_changed(conn, user, connector_id, label, "team_claim"):
        await db_set_team_claim(conn, connector_id, body.team_claim.strip())
    log.info("oidc_team_claim_set", connector_id=str(connector_id))
    return {"ok": True}


def _mapping_refused(
    refused: GrantRefusedError, author: User, connector_id: uuid.UUID, **target: str
) -> ApiError:
    """403 nommé ; la tentative est journalisée, rien d'autre n'en garde trace."""
    log.warning(
        "oidc_mapping_refused",
        reason=refused.code,
        connector_id=str(connector_id),
        author=author.email,
        **target,
    )
    return ApiError(refused.code, status_code=403)


@router.post("/{connector_id}/mappings", status_code=201)
async def add_mapping(
    conn: ConnDep, user: OidcWrite, connector_id: uuid.UUID, body: MappingBody
) -> dict[str, object]:
    label = await _require_connector(conn, connector_id)
    role_value = body.role_value.strip()
    if not role_value:
        raise ApiError("invalid_request", status_code=400, fields=["role_value_required"])
    try:
        profile_id = uuid.UUID(body.profile_id)
    except ValueError:
        raise ApiError("profile_not_found", status_code=404) from None
    profile = await db_get_profile(conn, profile_id)
    if profile is None:
        raise ApiError("profile_not_found", status_code=404)
    # Décision de Gael du 11/12/2026 (ticket fe7a46f9) : la correspondance donne ce profil à
    # chaque connexion ; un non-administrateur ne donne jamais plus que ce qu'il a, et
    # jamais le profil Administrateur. Contrôlé par le service, avant toute écriture.
    try:
        async with _connector_changed(conn, user, connector_id, label, "mapping_added"):
            mapping = await create_mapping(conn, user, connector_id, role_value, profile)
    except GrantRefusedError as refused:
        raise _mapping_refused(refused, user, connector_id, profile=str(profile_id)) from None
    except MappingDuplicateError:
        raise ApiError("mapping_duplicate", status_code=409) from None
    log.info("oidc_mapping_added", connector_id=str(connector_id), role=role_value)
    return {"id": str(mapping.id), "role_value": mapping.role_value}


@router.delete("/{connector_id}/mappings/{mapping_id}", status_code=204)
async def delete_mapping(
    conn: ConnDep, user: OidcWrite, connector_id: uuid.UUID, mapping_id: uuid.UUID
) -> None:
    label = await _require_connector(conn, connector_id)
    # Ticket F1 : seule une correspondance de ce connecteur, et le service refuse ce que
    # l'auteur n'aurait pas pu ajouter.
    try:
        async with _connector_changed(conn, user, connector_id, label, "mapping_deleted") as entry:
            deleted = await remove_mapping(conn, user, connector_id, mapping_id)
            entry.skip = not deleted
    except GrantRefusedError as refused:
        raise _mapping_refused(refused, user, connector_id, mapping=str(mapping_id)) from None
    if not deleted:
        raise ApiError("mapping_not_found", status_code=404)
    log.info("oidc_mapping_deleted", connector_id=str(connector_id))


@router.put("/{connector_id}/mappings")
async def reorder_mappings(
    conn: ConnDep, user: OidcWrite, connector_id: uuid.UUID, body: MappingReorderBody
) -> dict[str, bool]:
    label = await _require_connector(conn, connector_id)
    try:
        ordered = [uuid.UUID(value) for value in body.order]
    except ValueError:
        raise ApiError("invalid_request", status_code=400) from None
    try:
        async with _connector_changed(conn, user, connector_id, label, "mappings_reordered"):
            await order_mappings(conn, user, connector_id, ordered)
    except GrantRefusedError as refused:
        raise _mapping_refused(refused, user, connector_id) from None
    log.info("oidc_mappings_reordered", connector_id=str(connector_id))
    return {"ok": True}
