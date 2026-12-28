"""Page Historique : lecture du journal d'audit (ticket docflow cf4434da).

Deux origines fusionnées, du plus récent au plus ancien :
- la table d'audit (état de configuration en base) ;
- les commits publiés qui touchent `governance/` de l'espace et de la branche
  regardés (décision de Gael, 23/11/2026), quand `space_id` et `branch_id` sont
  donnés.

Lecture seule : aucune route ne modifie ni ne supprime une ligne. Capacité
`audit:read` ; l'historique Git d'un espace exige en plus de lire cet espace
(`spaces:read` sur lui).

Décision de Gael du 27/12/2026 (ticket F5) : `audit:read` ne voit pas tous les noms,
l'historique suit les droits des modules. Un événement sur un référentiel, un objet de la
cartographie ou un import que la personne ne peut pas voir par l'écran de son module est
caché en entier : voir `audit/visibility.py`.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Annotated, cast

import asyncpg
from fastapi import APIRouter, Depends, Query, Request

from ossie_studio.api.branches import space_credentials
from ossie_studio.api.common import AuditRead
from ossie_studio.audit.git_history import (
    CARTOGRAPHIE_TYPES,
    GOVERNANCE_TYPES,
    REFERENTIEL_TYPES,
    cartographie_events,
    governance_events,
    referentiel_events,
)
from ossie_studio.audit.service import AuditEvent, AuditFilters, db_list_audit
from ossie_studio.audit.visibility import (
    CARTO_IMPORT,
    CARTOGRAPHIE_READ,
    INTERNAL_READ,
    REFERENTIEL_IMPORT,
    REFERENTIELS_READ,
    SPACES_READ,
    ImportScope,
    db_spaces_with_referentiel_imports,
    shown_referentiels,
)
from ossie_studio.authz.kind_rights import CARTO_OBJECT, CARTO_RELATION, VIEW, carto_kind
from ossie_studio.cartographie.model import CARTO_DIR
from ossie_studio.cartographie.rights import kinds_of
from ossie_studio.crypto import CryptoService
from ossie_studio.deps import ConnDep, get_crypto
from ossie_studio.errors import ApiError
from ossie_studio.governance.repo import GOVERNANCE_DIR
from ossie_studio.models import User
from ossie_studio.profiles.kind_rights import load_kind_rights
from ossie_studio.profiles.service import is_admin, load_capabilities
from ossie_studio.referentiels.published import read_published
from ossie_studio.referentiels.repo import REFERENTIELS_DIR
from ossie_studio.spaces.branch_service import db_get_branch
from ossie_studio.spaces.service import db_list_spaces
from ossie_studio.spaces.workdir import WorkdirError, WorkdirManager

router = APIRouter(prefix="/api/audit")

CryptoDep = Annotated[CryptoService, Depends(get_crypto)]

PAGE_MAX = 200
# Commits de gouvernance relus pour une page : l'historique publié récent.
GIT_LOG_LIMIT = 500

# Types d'objets tenus en base (les points d'audit des routes).
DB_TYPES = (
    "secret",
    "connection",
    "db_connection",
    "oidc_connector",
    "profile",
    "agent_profile",
    "api_key",
    "team",
    "user",
    # Les imports de valeurs d'un référentiel (ticket a909dc66) : les valeurs vivent
    # dans Git, mais chaque import (refusé compris) est une ligne du journal.
    "referentiel_import",
    # Les imports d'objets d'un type de cartographie (ticket 49952be0), pareil.
    "carto_import",
    # Les paramètres généraux de la page « Paramètres » (ticket ae8fc4b6).
    "app_setting",
    # Les styles de couleur des réglages ; le choix d'un espace est une ligne « space ».
    "color_style",
    # Création et suppression d'un espace, attribution et retrait de son administration
    # et du droit de le supprimer (décision de Gael, ticket 19a24032).
    "space",
    "space_right",
    # Rattachement d'une équipe à un espace avec un profil (ticket ef6c5aa5).
    "space_team",
    # Suppression d'une branche de publication abandonnée sur la forge (ticket 05058285).
    "space_branch",
)
# Types d'objets tenus dans Git : leur historique est celui des commits publiés.
GIT_TYPES = (*GOVERNANCE_TYPES, *REFERENTIEL_TYPES, *CARTOGRAPHIE_TYPES)


def _everything(_name: str) -> bool:
    return True


def _nothing(_name: str) -> bool:
    return False


def _payload(event: AuditEvent) -> dict[str, object]:
    data = asdict(event)
    data["at"] = event.at.isoformat()
    data["actor_id"] = str(event.actor_id) if event.actor_id else None
    return data


def _page(events: list[AuditEvent], limit: int) -> tuple[list[AuditEvent], bool]:
    """Les `limit` premiers, prolongés des suivants de même instant : un commit
    qui touche plusieurs fichiers n'est jamais coupé entre deux pages (le
    curseur est « strictement avant »)."""
    if len(events) <= limit:
        return events, False
    cut = limit
    while cut < len(events) and events[cut].at == events[limit - 1].at:
        cut += 1
    return events[:cut], cut < len(events)


async def _import_scope(
    conn: asyncpg.Connection,
    crypto: CryptoService,
    manager: WorkdirManager,
    user: User,
    object_type: str,
) -> ImportScope | None:
    """Les lignes d'import en base que la personne peut voir (ticket F5) ; None : toutes
    (administrateur). Les référentiels publiés ne sont lus que pour un espace qui a des
    lignes d'import et où la personne n'a pas le droit interne ; un espace illisible
    (forge injoignable) n'en montre aucune."""
    if await is_admin(conn, user):
        return None
    scope = ImportScope()
    if object_type not in ("", REFERENTIEL_IMPORT, CARTO_IMPORT):
        return scope  # aucune ligne d'import demandée : rien à lire
    with_imports: set[uuid.UUID] | None = None
    for space in await db_list_spaces(conn):
        caps = await load_capabilities(conn, user, space.id)
        if SPACES_READ not in caps:
            continue
        if CARTOGRAPHIE_READ in caps:
            scope.carto_spaces.append(space.id)
        if REFERENTIELS_READ not in caps or object_type == CARTO_IMPORT:
            continue
        if INTERNAL_READ in caps:
            scope.referentiel_spaces.append(space.id)
            continue
        if with_imports is None:
            with_imports = await db_spaces_with_referentiel_imports(conn)
        if space.id not in with_imports:
            continue
        none: set[str] = set()
        try:
            shown = (
                await read_published(conn, crypto, manager, space.id, shown_referentiels, none)
            ).data
        except WorkdirError:
            continue
        scope.referentiels.extend(f"{space.id}/{name}" for name in sorted(shown))
    return scope


async def _git_rights(
    conn: asyncpg.Connection,
    user: User,
    caps: set[str],
    space_id: uuid.UUID,
    read: Callable[[Callable[[Path], object]], Awaitable[object]],
) -> tuple[Callable[[str], bool], Callable[[str], bool]]:
    """Ce que la personne voit de l'historique Git de l'espace (ticket F5) : les
    référentiels, puis les types de la cartographie dont elle voit les objets. L'état
    publié n'est lu que si le droit en dépend (pas de droit interne, réglage par type)."""
    shown_ref: Callable[[str], bool]
    if REFERENTIELS_READ not in caps:
        shown_ref = _nothing
    elif INTERNAL_READ in caps:
        shown_ref = _everything
    else:
        names = cast(set[str], await read(shown_referentiels))
        shown_ref = names.__contains__
    rights = await load_kind_rights(conn, user, space_id)
    kinds: dict[str, str] = {}
    if rights.restricts(CARTO_OBJECT) or rights.restricts(CARTO_RELATION):
        kinds = cast(dict[str, str], await read(lambda root: kinds_of(root, _carto_types(root))))

    def shown_type(slug: str) -> bool:
        return rights.allows(kinds.get(slug) or carto_kind(slug, False), VIEW)

    return shown_ref, shown_type


def _carto_types(root: Path) -> list[str]:
    """Les types dont des objets sont publiés (dossiers de `cartographie/objets/`)."""
    base = root / CARTO_DIR / "objets"
    return sorted(d.name for d in base.iterdir() if d.is_dir()) if base.is_dir() else []


@router.get("")
async def list_audit(
    conn: ConnDep,
    crypto: CryptoDep,
    request: Request,
    user: AuditRead,
    object_type: Annotated[str, Query(alias="type")] = "",
    actor: str = "",
    since: datetime | None = None,
    until: datetime | None = None,
    before: datetime | None = None,
    limit: Annotated[int, Query(ge=1, le=PAGE_MAX)] = 50,
    space_id: uuid.UUID | None = None,
    branch_id: uuid.UUID | None = None,
) -> dict[str, object]:
    filters = AuditFilters(
        object_type=object_type, actor=actor.strip(), since=since, until=until, before=before
    )
    # Une ligne de plus que la page : savoir s'il en reste.
    events: list[AuditEvent] = []
    manager: WorkdirManager = request.app.state.workdir_manager
    if object_type not in GIT_TYPES:
        imports = await _import_scope(conn, crypto, manager, user, object_type)
        events = await db_list_audit(conn, filters, limit + 1, imports)
    if space_id is not None and branch_id is not None and object_type not in DB_TYPES:
        branch = await db_get_branch(conn, branch_id)
        if branch is None or branch.space_id != space_id:
            raise ApiError("branch_not_found", status_code=404)
        # L'historique Git d'un espace n'est rendu qu'à qui lit cet espace (profil de base
        # ou équipe rattachée) ; sinon, la même réponse qu'une branche inconnue : la
        # réponse ne dit pas qu'un espace caché existe.
        caps = await load_capabilities(conn, user, space_id)
        if SPACES_READ not in caps:
            raise ApiError("branch_not_found", status_code=404)
        space, username, token = await space_credentials(conn, crypto, space_id)

        async def read(fn: Callable[[Path], object]) -> object:
            async with manager.read_copy(
                space.id, branch.git_ref, space.repo_url, username, token
            ) as (root, _env, _head):
                return fn(root)

        shown_ref: Callable[[str], bool]
        shown_type: Callable[[str], bool]
        try:
            if await is_admin(conn, user):
                shown_ref, shown_type = _everything, _everything
            else:
                shown_ref, shown_type = await _git_rights(conn, user, caps, space_id, read)
            # Historique publié seulement (un brouillon n'a pas d'histoire) : la
            # copie partagée de la branche, sans passer par le brouillon.
            commits = await manager.path_log(
                space.id,
                branch.git_ref,
                space.repo_url,
                username,
                token,
                GOVERNANCE_DIR,
                GIT_LOG_LIMIT,
            )
            ref_commits = await manager.path_log(
                space.id,
                branch.git_ref,
                space.repo_url,
                username,
                token,
                REFERENTIELS_DIR,
                GIT_LOG_LIMIT,
            )
            carto_commits = await manager.path_log(
                space.id,
                branch.git_ref,
                space.repo_url,
                username,
                token,
                CARTO_DIR,
                GIT_LOG_LIMIT,
            )
        except WorkdirError as exc:
            raise ApiError(exc.code, status_code=502) from None
        events = [
            *events,
            *governance_events(commits, filters),
            *referentiel_events(ref_commits, filters, shown_ref),
            *cartographie_events(carto_commits, filters, shown_type),
        ]
    events.sort(key=lambda e: e.at, reverse=True)
    page, more = _page(events, limit)
    return {
        "events": [_payload(e) for e in page],
        "next": page[-1].at.isoformat() if more and page else None,
        "types": [*DB_TYPES, *GIT_TYPES],
    }
