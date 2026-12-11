from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable, Iterable
from typing import Annotated

from fastapi import Depends, Request

from ossie_studio.authz.catalog import SPACE_PERSONAL_RIGHTS, SPACE_SCOPED
from ossie_studio.deps import ConnDep, get_current_user
from ossie_studio.errors import ApiError
from ossie_studio.models import User
from ossie_studio.profiles.service import load_capabilities, load_capabilities_by_space


def user_payload(user: User) -> dict[str, str]:
    return {"email": user.email, "role": user.role}


async def _space_from_path(request: Request, conn: ConnDep) -> uuid.UUID | None:
    """Identifiant d'espace porté par le chemin de la route, ou None hors espace.
    Un espace inconnu (ou un identifiant mal formé) → 404."""
    raw = request.path_params.get("space_id")
    if raw is None:
        return None
    try:
        space_id = uuid.UUID(str(raw))
    except ValueError:
        raise ApiError("space_not_found", status_code=404) from None
    if not await conn.fetchval("SELECT 1 FROM git_spaces WHERE id = $1", space_id):
        raise ApiError("space_not_found", status_code=404)
    return space_id


def require_capability(capability: str) -> Callable[..., Awaitable[User]]:
    """Fabrique une garde d'API pour une capacité : anonyme → 401, profil sans
    la capacité → 403. Les droits sont relus à chaque requête (jamais figés en
    session) : un changement de profil vaut dès la requête suivante. Le serveur
    fait foi ; le masquage côté écran n'est jamais la protection.

    Une capacité déclinable par espace, vérifiée sur une route qui porte un
    `space_id`, est évaluée **dans le contexte de cet espace** (profil de base +
    équipes rattachées à l'espace) : toutes les routes sous `/api/spaces/{id}/…`
    en profitent sans rien changer à leur signature."""

    return require_any_capability(capability)


def require_any_capability(*capabilities: str) -> Callable[..., Awaitable[User]]:
    """Comme `require_capability`, mais **une** des capacités suffit : la page
    « Connecteurs Imports » du menu Réglages (ticket 7b164d3f) suit la capacité qui protège
    les imports, celle des référentiels ou celle de la cartographie."""
    return _capability_guard(capabilities, any)


def require_all_capabilities(*capabilities: str) -> Callable[..., Awaitable[User]]:
    """Comme `require_capability`, mais **toutes** les capacités sont exigées, lues en une
    fois dans le contexte de l'espace du chemin. Supprimer un espace exige de le voir
    (`spaces:read`) ET le droit de le supprimer (décision de Gael, ticket 19a24032)."""
    return _capability_guard(capabilities, all)


def _capability_guard(
    capabilities: tuple[str, ...], combine: Callable[[Iterable[bool]], bool]
) -> Callable[..., Awaitable[User]]:
    # Les droits tenus par personne sur un espace (ticket 19a24032) ne se lisent que dans
    # le contexte d'un espace : sans `space_id`, personne ne les tient.
    scoped = any(c in SPACE_SCOPED or c in SPACE_PERSONAL_RIGHTS for c in capabilities)

    async def dependency(request: Request, conn: ConnDep) -> User:
        user = await get_current_user(request, conn)
        if user is None:
            raise ApiError("unauthenticated", status_code=401)
        space_id = await _space_from_path(request, conn) if scoped else None
        held = await load_capabilities(conn, user, space_id)
        if not combine(c in held for c in capabilities):
            raise ApiError("forbidden", status_code=403)
        return user

    return dependency


def require_capability_anywhere(*capabilities: str) -> Callable[..., Awaitable[User]]:
    """Comme `require_any_capability`, mais une capacité gagnée sur **au moins un**
    espace (rattachement d'équipe) compte aussi, sur une route sans `space_id`.

    Réservée aux lectures globales qui ne révèlent rien d'un espace et dont un écran
    d'espace a besoin (ticket aa688624 : parseurs et profils de parsing du formulaire
    d'une source ; ticket 69d74222 : ses connexions, leurs dépôts et branches, filtrés par
    personne). Ne pas en faire la règle de `require_any_capability` : une capacité
    d'espace ouvrirait alors des routes d'administration globales."""

    async def dependency(request: Request, conn: ConnDep) -> User:
        user = await get_current_user(request, conn)
        if user is None:
            raise ApiError("unauthenticated", status_code=401)
        held = await load_capabilities(conn, user)
        for space_caps in (await load_capabilities_by_space(conn, user.id)).values():
            held |= space_caps
        if not any(c in held for c in capabilities):
            raise ApiError("forbidden", status_code=403)
        return user

    return dependency


async def require_user(request: Request, conn: ConnDep) -> User:
    """Utilisateur connecté, sans capacité exigée (la route filtre elle-même)."""
    user = await get_current_user(request, conn)
    if user is None:
        raise ApiError("unauthenticated", status_code=401)
    return user


CurrentUser = Annotated[User, Depends(require_user)]


async def require_admin(request: Request, conn: ConnDep) -> User:
    """Administrateur (profil `is_admin`), sans capacité réglable."""
    from ossie_studio.profiles.service import is_admin

    user = await require_user(request, conn)
    if not await is_admin(conn, user):
        raise ApiError("forbidden", status_code=403)
    return user


AdminUser = Annotated[User, Depends(require_admin)]


SecretsRead = Annotated[User, Depends(require_capability("secrets:read"))]
SecretsWrite = Annotated[User, Depends(require_capability("secrets:write"))]
ConnectionsRead = Annotated[User, Depends(require_capability("connections:read"))]
# Lister ses connexions (et celles qu'on lui partage), leurs dépôts et leurs branches pour
# déclarer une source Git, ou les schémas d'une base pour une source de base (décision de
# Gael du 11/12/2026, ticket 69d74222 : « les sources sont individuelles ») : qui tient
# `sources:declare`, même par une équipe rattachée à un seul espace, le peut sans
# `connections:read` global. En lecture seule ; la visibilité par personne reste celle de
# la route (jamais les connexions des autres).
ConnectionsReadForSources = Annotated[
    User, Depends(require_capability_anywhere("connections:read", "sources:declare"))
]
ConnectionsWrite = Annotated[User, Depends(require_capability("connections:write"))]
OidcRead = Annotated[User, Depends(require_capability("oidc:read"))]
OidcWrite = Annotated[User, Depends(require_capability("oidc:write"))]
SpacesRead = Annotated[User, Depends(require_capability("spaces:read"))]
SpacesCreate = Annotated[User, Depends(require_capability("spaces:create"))]
# Supprimer un espace (décision de Gael, ticket 19a24032) : `spaces:create` ne le permet
# plus ; il faut voir l'espace et y tenir `spaces:delete` (créateur, attribution, ou
# administrateur global).
SpacesDelete = Annotated[User, Depends(require_all_capabilities("spaces:read", "spaces:delete"))]
# Accorder et retirer, sur un espace, son administration et le droit de le supprimer.
SpacesAdmin = Annotated[User, Depends(require_all_capabilities("spaces:read", "spaces:admin"))]
SpacesBranch = Annotated[User, Depends(require_capability("spaces:branch"))]
SpacesPublish = Annotated[User, Depends(require_capability("spaces:publish"))]
SpacesVersion = Annotated[User, Depends(require_capability("spaces:version"))]
SourcesRead = Annotated[User, Depends(require_capability("sources:read"))]
# `sources:read` tenu globalement ou sur au moins un espace (ticket aa688624).
SourcesReadAnywhere = Annotated[User, Depends(require_capability_anywhere("sources:read"))]
SourcesDeclare = Annotated[User, Depends(require_capability("sources:declare"))]
SourcesCollect = Annotated[User, Depends(require_capability("sources:collect"))]
ParsingRead = Annotated[User, Depends(require_capability("parsing:read"))]
ParsingManage = Annotated[User, Depends(require_capability("parsing:manage"))]
CurationRead = Annotated[User, Depends(require_capability("curation:read"))]
CurationWrite = Annotated[User, Depends(require_capability("curation:write"))]
CurationReview = Annotated[User, Depends(require_capability("curation:review"))]
CurationRules = Annotated[User, Depends(require_capability("curation:rules"))]
# Écritures, relecture et règles des domaines, datasets et assets (ticket 6aee9bd6) : une
# capacité de la curation suffit à entrer, la route contrôle ensuite l'action sur son genre
# (`profiles/kind_guard.require_kind`), dont le repli est la capacité qui la gardait avant.
CurationAccess = Annotated[
    User,
    Depends(
        require_any_capability(
            "curation:read", "curation:write", "curation:review", "curation:rules"
        )
    ),
]
GovernanceRead = Annotated[User, Depends(require_capability("governance:read"))]
AuditRead = Annotated[User, Depends(require_capability("audit:read"))]
SettingsRead = Annotated[User, Depends(require_capability("settings:read"))]
CompanionsRead = Annotated[User, Depends(require_capability("companions:read"))]
CompanionsWrite = Annotated[User, Depends(require_capability("companions:write"))]
SettingsWrite = Annotated[User, Depends(require_capability("settings:write"))]
GovernanceWrite = Annotated[User, Depends(require_capability("governance:write"))]
ReferentielsRead = Annotated[User, Depends(require_capability("referentiels:read"))]
ReferentielsWrite = Annotated[User, Depends(require_capability("referentiels:write"))]
CartographieRead = Annotated[User, Depends(require_capability("cartographie:read"))]
CartographieWrite = Annotated[User, Depends(require_capability("cartographie:write"))]
# Écritures d'objets et de relations (ticket e33f145d) : l'une des deux capacités suffit à
# entrer, la route contrôle ensuite l'action sur le type (`cartographie/rights.py`). Le
# réglage par type peut donner « modifier Application » à un profil qui n'a que
# `cartographie:read` ; sans réglage, le repli de création/modification/suppression reste
# `cartographie:write`, et rien ne change.
CartographieAccess = Annotated[
    User, Depends(require_any_capability("cartographie:read", "cartographie:write"))
]
ContratsRead = Annotated[User, Depends(require_capability("contrats:read"))]
ContratsWrite = Annotated[User, Depends(require_capability("contrats:write"))]
# Créer et désactiver le lien public d'un contrat (ticket a5207031).
ContratsShare = Annotated[User, Depends(require_capability("contrats:share"))]
DefinitionsRead = Annotated[User, Depends(require_capability("definitions:read"))]
DefinitionsWrite = Annotated[User, Depends(require_capability("definitions:write"))]
DocumentationRead = Annotated[User, Depends(require_capability("documentation:read"))]
DocumentationWrite = Annotated[User, Depends(require_capability("documentation:write"))]
ThemesRead = Annotated[User, Depends(require_capability("themes:read"))]
ThemesWrite = Annotated[User, Depends(require_capability("themes:write"))]
ProfilesRead = Annotated[User, Depends(require_capability("profiles:read"))]
ProfilesWrite = Annotated[User, Depends(require_capability("profiles:write"))]
UsersRead = Annotated[User, Depends(require_capability("users:read"))]
UsersWrite = Annotated[User, Depends(require_capability("users:write"))]
AgentProfilesRead = Annotated[User, Depends(require_capability("agent_profiles:read"))]
AgentProfilesWrite = Annotated[User, Depends(require_capability("agent_profiles:write"))]
ApiKeysRead = Annotated[User, Depends(require_capability("api_keys:read"))]
ApiKeysWrite = Annotated[User, Depends(require_capability("api_keys:write"))]
AgentConnectionsRead = Annotated[User, Depends(require_capability("agent_connections:read"))]
