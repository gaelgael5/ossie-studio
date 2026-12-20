"""Point de contrôle unique des droits sur la surface MCP.

Relu à chaque appel, jamais figé : retirer une primitive à un profil agent, ou
une capacité à une personne, vaut dès l'appel suivant.
"""

from __future__ import annotations

import uuid

import asyncpg

from ossie_studio.agent_profiles.service import load_agent_primitives
from ossie_studio.auth.service import db_get_user_by_id
from ossie_studio.authz.catalog import SPACE_SCOPED
from ossie_studio.authz.kind_rights import KindRights
from ossie_studio.mcp_surface.caller import McpCaller
from ossie_studio.mcp_surface.catalog import BY_ID, PERSON_ONLY, PUBLISHING
from ossie_studio.models import User
from ossie_studio.profiles.kind_rights import load_kind_rights
from ossie_studio.profiles.service import load_capabilities, load_capabilities_by_space


async def capabilities_anywhere(conn: asyncpg.Connection, user: User) -> set[str]:
    """Capacités d'une personne, globales ou gagnées sur au moins un espace."""
    caps = await load_capabilities(conn, user)
    for space_caps in (await load_capabilities_by_space(conn, user.id)).values():
        caps |= space_caps
    return caps


async def _active_user(conn: asyncpg.Connection, user_id: uuid.UUID | None) -> User | None:
    """Le compte, s'il existe et n'est pas désactivé (ticket M2) : un compte désactivé ne
    donne plus aucun droit, à personne qui agit en son nom ni à ses clés."""
    user = await db_get_user_by_id(conn, user_id) if user_id else None
    return user if user is not None and user.disabled_at is None else None


async def caller_user(conn: asyncpg.Connection, caller: McpCaller) -> User | None:
    """La personne pour qui l'appelant agit (connexion OAuth, compagnon) ; None pour une
    clé d'API, qui n'agit pour personne."""
    return await _active_user(conn, caller.user_id)


async def rights_user(conn: asyncpg.Connection, caller: McpCaller) -> User | None:
    """La personne dont les droits actuels bornent l'appelant : celle pour qui il agit, ou
    celle qui a émis la clé d'API (ticket M1). None : disparue ou désactivée — l'appelant
    n'a alors plus aucun droit."""
    return await _active_user(conn, caller.rights_holder_id)


async def allowed_primitives(conn: asyncpg.Connection, caller: McpCaller) -> set[str]:
    """Primitives que l'appelant peut voir et appeler.

    Connexion OAuth : celles de son profil agent dont la personne a la capacité
    supposée, globalement ou sur au moins un espace (l'appel sur un espace précis est
    revérifié par `authorize`). Clé d'API : de même avec les droits actuels de la
    personne qui l'a émise (ticket M1), hors primitives propres au brouillon d'une
    personne. Personne disparue ou désactivée → rien. Compagnon : comme une connexion
    OAuth, sans aucune primitive qui publie."""
    primitives = await load_agent_primitives(conn, caller.agent_profile_id)
    if caller.kind == "companion":
        primitives -= PUBLISHING
    if caller.user_id is None:
        primitives -= PERSON_ONLY
    user = await rights_user(conn, caller)
    if user is None:
        return set()
    caps = await capabilities_anywhere(conn, user)
    allowed = {p for p in primitives if BY_ID[p].capability in caps}
    kinded = {p for p in primitives - allowed if BY_ID[p].kind is not None}
    if kinded:
        # Un réglage par genre peut donner l'action sans la capacité (ticket 6aee9bd6) :
        # la primitive est proposée si un contexte de la personne la permet ; l'appel
        # sur un espace précis est revérifié par `authorize`.
        contexts = await kind_rights_anywhere(conn, user)
        allowed |= {p for p in kinded if any(kind_allows(r, p) for r in contexts)}
    return allowed


def kind_allows(rights: KindRights, primitive_id: str) -> bool:
    """Le droit par genre qui ouvre la primitive : son action, ou l'une de ses actions
    sœurs (`kind_also`) ; l'action exacte est alors revérifiée par la primitive."""
    primitive = BY_ID[primitive_id]
    assert primitive.kind is not None
    genre, action = primitive.kind
    return any(rights.allows(genre, a) for a in (action, *primitive.kind_also))


async def kind_rights_anywhere(conn: asyncpg.Connection, user: User) -> list[KindRights]:
    """Les droits par genre de la personne hors espace et dans chaque espace où l'une de
    ses équipes est rattachée."""
    space_ids = await conn.fetch(
        "SELECT DISTINCT stp.space_id FROM space_team_profiles stp "
        "JOIN user_teams ut ON ut.team_id = stp.team_id WHERE ut.user_id = $1",
        user.id,
    )
    contexts = [await load_kind_rights(conn, user, None)]
    contexts += [await load_kind_rights(conn, user, r["space_id"]) for r in space_ids]
    return contexts


async def authorize(
    conn: asyncpg.Connection,
    caller: McpCaller,
    primitive_id: str,
    space_id: uuid.UUID | None = None,
) -> bool:
    """L'appelant peut-il exécuter cette primitive (sur cet espace) ?

    Pour une capacité déclinable par espace, la personne (celle pour qui l'agent agit,
    ou celle qui a émis la clé d'API) doit l'avoir **sur l'espace visé** (profil de base
    + équipes rattachées), comme dans l'IHM."""
    if primitive_id not in await allowed_primitives(conn, caller):
        return False
    primitive = BY_ID[primitive_id]
    capability = primitive.capability
    if space_id is None or capability not in SPACE_SCOPED:
        return True
    user = await rights_user(conn, caller)
    if user is None:
        return False
    if primitive.kind is not None:
        # Même décision que la route de l'écran équivalent (`require_kind`) : le repli du
        # genre est `capability`, un profil sans réglage décide donc comme avant.
        return kind_allows(await load_kind_rights(conn, user, space_id), primitive_id)
    return capability in await load_capabilities(conn, user, space_id)
