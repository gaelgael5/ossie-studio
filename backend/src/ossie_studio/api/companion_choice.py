"""Le moteur du compagnon, choisi dans le volet (`/api/me/companion-choice`, ticket
9ab86ed6) : Copilot, ou une connexion de modèles puis un modèle.

Toujours pour la personne connectée : aucun paramètre ne désigne un autre compte. Les
connexions proposées sont celles qu'elle peut utiliser (`resolve_usable_connections`), la
même liste que celle qui décide à l'ouverture d'une session : ce que l'écran ne propose
pas, le serveur le refuse aussi, quoi qu'envoie le navigateur. Aucune clé n'est rendue.

Changer de moteur, de connexion ou de modèle vide la conversation de chaque espace et ferme
les sessions (règle du ticket 6f84fe9f ; ticket b8198b6f) : la confirmation est à l'écran ; ici, le même geste que
« Nouvelle conversation ». Rechoisir le choix en cours n'efface rien.

Copilot propose lui-même ses modèles à chaque personne (ticket 6f84fe9f) : la liste est
lue avec le jeton GitHub de la personne connectée (`CompanionSessions.engine_models`), et
un modèle n'est enregistré que s'il y figure. Vide : le modèle par défaut du moteur.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Annotated, Any

import asyncpg
import httpx
import structlog
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, ConfigDict, Field

from ossie_studio.api.common import CurrentUser
from ossie_studio.api.companions import UserOnly, companion_status, reset_conversations
from ossie_studio.companions import errors
from ossie_studio.companions.catalog import BY_ID, CATALOG, GITHUB_COPILOT
from ossie_studio.companions.choice import (
    EngineChoice,
    db_get_choice,
    db_save_choice,
    protocol_of,
    resolve_choice_option,
)
from ossie_studio.companions.choice_rules import (
    ChoiceRule,
    companion_permitted,
    db_rule_for_user,
    resolve_companion_permitted,
)
from ossie_studio.companions.connection_probe import ModelsProbeError, list_models
from ossie_studio.companions.connections import (
    MODEL_MAX,
    UsableConnection,
    db_list_connections,
    resolve_connection_key,
    resolve_usable_connections,
)
from ossie_studio.companions.conversation import ALL_SPACES
from ossie_studio.companions.errors import CompanionError
from ossie_studio.companions.runtime import EngineModel
from ossie_studio.companions.sessions import CompanionSessions
from ossie_studio.companions.settings import db_list_accepted
from ossie_studio.crypto import CryptoService
from ossie_studio.deps import ConnDep, get_crypto, get_http_client_factory
from ossie_studio.errors import ApiError
from ossie_studio.models import User

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/api/me/companion-choice", tags=["companions"])

CryptoDep = Annotated[CryptoService, Depends(get_crypto)]
HttpDep = Annotated[Callable[[], httpx.AsyncClient], Depends(get_http_client_factory)]


class ChoiceBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    companion_id: str = Field(max_length=64)
    # Moteur sur connexion : la connexion et le modèle. Copilot : jamais de connexion, et
    # un modèle parmi ceux qu'il propose à la personne, ou vide pour son défaut (6f84fe9f).
    connection_id: uuid.UUID | None = None
    model: str = Field(default="", max_length=MODEL_MAX)


async def _usable(
    conn: asyncpg.Connection, crypto: CryptoService, user: User, accepted: set[str]
) -> list[tuple[str, UsableConnection]]:
    """Les connexions proposées, avec le moteur qu'elles servent : celles des moteurs
    acceptés en back-office que la personne peut utiliser."""
    found: list[tuple[str, UsableConnection]] = []
    for companion in CATALOG:
        if companion.protocol and companion.id in accepted:
            for usable in await resolve_usable_connections(
                conn, crypto, user.id, companion.protocol
            ):
                found.append((companion.id, usable))
    return found


async def _copilot_linked(conn: asyncpg.Connection, user: User) -> bool:
    found = await conn.fetchval(
        "SELECT 1 FROM companion_links "
        "WHERE user_id = $1 AND companion_id = $2 AND token_encrypted IS NOT NULL",
        user.id,
        GITHUB_COPILOT,
    )
    return found is not None


def _is_valid(
    choice: EngineChoice, copilot: bool, usable: list[tuple[str, UsableConnection]]
) -> bool:
    if choice.companion_id == GITHUB_COPILOT:
        return copilot
    return any(
        cid == choice.companion_id
        and u.connection.id == choice.connection_id
        and u.allows(choice.model)
        for cid, u in usable
    )


async def _payload(conn: asyncpg.Connection, crypto: CryptoService, user: User) -> dict[str, Any]:
    accepted = await db_list_accepted(conn)
    usable = await _usable(conn, crypto, user, accepted)
    rule = await db_rule_for_user(conn, user.id)
    # Copilot est proposé si la personne l'a relié (décision 6) ; ses modèles ne se filtrent
    # pas côté administrateur (hors de l'epic) : la personne choisit parmi ceux que Copilot
    # lui propose, lus par `engine_models` (ticket 6f84fe9f). Et s'il est permis par sa
    # règle (ticket ecde63ad), qu'il se permet en entier, quel que soit le modèle.
    linked = GITHUB_COPILOT in accepted and await _copilot_linked(conn, user)
    copilot_allowed = companion_permitted(rule, GITHUB_COPILOT)
    copilot = linked and copilot_allowed
    options: list[dict[str, Any]] = []
    if copilot:
        options.append({"companion_id": GITHUB_COPILOT, "label": BY_ID[GITHUB_COPILOT].label})
    for companion_id, u in usable:
        allowed = u.allowed_models
        options.append(
            {
                "companion_id": companion_id,
                "connection_id": str(u.connection.id),
                "label": u.connection.label,
                # Avec sa propre clé, la personne voit les modèles de sa clé (cbcd24b2).
                "personal_key": u.personal,
                # La liste autorisée ; null : tous ceux que la connexion annonce, à lire
                # par la route des modèles.
                "models": list(allowed) if allowed is not None else None,
            }
        )
    choice = await db_get_choice(conn, user.id)
    valid = choice is not None and _is_valid(choice, copilot, usable)
    effects = await _rule_effects(conn, accepted, rule, usable, options, linked)
    return {
        "choice": (
            {
                "companion_id": choice.companion_id,
                "connection_id": str(choice.connection_id) if choice.connection_id else None,
                "model": choice.model,
            }
            if choice is not None
            else None
        ),
        # Faux : le choix enregistré n'est plus proposé (connexion supprimée, modèle retiré,
        # moteur refusé) — le volet demande de choisir, sans échec silencieux.
        "valid": valid,
        "options": options,
        # Ticket ecde63ad : le choix d'avant n'est plus permis — enregistré et devenu
        # invalide, ou Copilot utilisé sans choix enregistré (une personne d'avant les
        # règles) et désormais interdit. Le volet dit pourquoi la conversation est vidée.
        "stale": (choice is not None and not valid)
        or (choice is None and linked and not copilot_allowed),
        **effects,
    }


async def _rule_effects(
    conn: asyncpg.Connection,
    accepted: set[str],
    rule: ChoiceRule | None,
    usable: list[tuple[str, UsableConnection]],
    options: list[dict[str, Any]],
    copilot_linked: bool,
) -> dict[str, Any]:
    """Ce que la règle de choix de la personne change dans le volet (ticket ecde63ad) : ses
    effets seulement, jamais son contenu (réservé à l'administrateur)."""
    if rule is None:
        # Sans règle, rien de nouveau n'est dit ni imposé : « rien ne change pour les
        # installations existantes » (premier critère du ticket).
        return {
            "rule": None,
            "imposed": None,
            "forbidden_companions": [],
            "personal_needed": [],
            "none_permitted": False,
        }
    # Connexions permises par la règle, sans clé commune, où la personne n'a pas encore mis
    # la sienne : le volet l'invite à la saisir au lieu d'échouer (écueil du ticket).
    usable_ids = {u.connection.id for _, u in usable}
    protocols = {c.protocol for c in CATALOG if c.protocol and c.id in accepted}
    personal_needed = [
        {"connection_id": str(c.id), "label": c.label}
        for c in await db_list_connections(conn)
        if c.protocol in protocols
        and c.personal_keys
        and rule.cites(c.id)
        and c.id not in usable_ids
    ]
    copilot_to_link = GITHUB_COPILOT in accepted and rule.copilot and not copilot_linked
    return {
        "rule": rule.scope,
        "imposed": _imposed(options),
        "forbidden_companions": [
            c.id for c in CATALOG if c.id in accepted and not companion_permitted(rule, c.id)
        ],
        "personal_needed": personal_needed,
        # Rien à choisir, rien à relier, aucune clé à saisir : le volet dit qu'aucun moteur
        # n'est permis et qu'il faut voir l'administrateur, sans erreur technique.
        "none_permitted": not options and not personal_needed and not copilot_to_link,
    }


def _imposed(options: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Le seul choix possible (décision 5 : il est imposé, le volet l'affiche sans
    sélecteur) : Copilot seul, ou une seule connexion avec un seul modèle connu. « Tous les
    modèles » n'est pas un choix unique : la personne choisit encore le modèle.

    Rien n'est enregistré ici — une lecture reste sans effet, et deux onglets ne vident pas
    deux fois la conversation : l'écran enregistre ce choix par la route ordinaire, qui le
    revérifie et vide la conversation comme tout changement."""
    if len(options) != 1:
        return None
    (only,) = options
    picked = {"companion_id": only["companion_id"], "label": only["label"]}
    if "connection_id" not in only:
        # Copilot imposé : le moteur l'est, pas son modèle — la personne garde le sien
        # (ticket 6f84fe9f) ; l'écran ne réenregistre pas un choix Copilot déjà fait.
        return {**picked, "connection_id": None, "model": ""}
    models = only["models"]
    if models is None or len(models) != 1:
        return None
    return {**picked, "connection_id": only["connection_id"], "model": models[0]}


@router.get("")
async def my_choice(conn: ConnDep, crypto: CryptoDep, user: CurrentUser) -> dict[str, Any]:
    return await _payload(conn, crypto, user)


async def _checked(
    conn: asyncpg.Connection, crypto: CryptoService, user: User, body: ChoiceBody
) -> EngineChoice:
    """Le choix tel qu'il sera enregistré, s'il est permis à cette personne maintenant."""
    companion = BY_ID.get(body.companion_id)
    if companion is None:
        raise ApiError(errors.COMPANION_UNKNOWN, status_code=404)
    if companion.id not in await db_list_accepted(conn):
        raise ApiError(errors.COMPANION_NOT_ACCEPTED, status_code=403)
    if not companion.protocol:
        if body.connection_id is not None:
            raise ApiError("invalid_request", status_code=400)
        # Copilot non permis par la règle de la personne (ticket ecde63ad) : refusé comme
        # une connexion hors de sa liste, quoi qu'envoie le navigateur.
        if not await resolve_companion_permitted(conn, user.id, companion.id):
            raise ApiError(errors.COMPANION_CHOICE_REQUIRED, status_code=409)
        # Le modèle est revérifié contre la liste de la personne par `_offered`, hors de
        # toute connexion tenue : la lire passe par le moteur et par GitHub.
        return EngineChoice(companion.id, None, body.model.strip())
    choice = EngineChoice(companion.id, body.connection_id, body.model.strip())
    try:
        # La même vérification qu'à l'ouverture d'une session (`choice.py`).
        await resolve_choice_option(conn, crypto, user.id, choice)
    except CompanionError as exc:
        raise ApiError(exc.code, status_code=409) from None
    return choice


async def _engine_models(request: Request, user: User, companion_id: str) -> list[EngineModel]:
    """Les modèles que le moteur propose à la personne connectée, lus avec son jeton."""
    sessions: CompanionSessions = request.app.state.companion_sessions
    try:
        return await sessions.engine_models(user.id, companion_id)
    except CompanionError as exc:
        raise ApiError(exc.code, status_code=companion_status(exc.code)) from None


async def _offered(request: Request, user: User, wanted: EngineChoice) -> None:
    """Un modèle de Copilot n'est enregistré que s'il est proposé à cette personne
    maintenant (ticket 6f84fe9f) : ce que l'écran ne propose pas, le serveur le refuse.
    Liste illisible : le choix n'est pas changé, la conversation non plus."""
    if protocol_of(wanted.companion_id) or not wanted.model:
        return
    models = await _engine_models(request, user, wanted.companion_id)
    if wanted.model not in {m.id for m in models}:
        raise ApiError(errors.COMPANION_CHOICE_REQUIRED, status_code=409)


@router.put("")
async def save_choice(
    body: ChoiceBody, request: Request, crypto: CryptoDep, user: UserOnly
) -> dict[str, Any]:
    pool = request.app.state.pool
    async with pool.acquire() as conn:
        wanted = await _checked(conn, crypto, user, body)
    await _offered(request, user, wanted)
    async with pool.acquire() as conn:
        previous = await db_get_choice(conn, user.id)
        changed = previous != wanted
        if changed:
            await db_save_choice(conn, user.id, wanted)
    if changed:
        # Rien n'est gardé de l'ancienne conversation (ticket 6f84fe9f) : celle de chaque
        # moteur est vidée et sa session fermée — la nouvelle repart avec le nouveau choix.
        # Sans connexion tenue : la fin d'un tour interrompu en demande une au pool. Les
        # messages qui attendaient leur tour sont écrits, avec leur raison, dans la
        # conversation du moteur choisi : celle que le volet montre ensuite (ticket b44dd67c).
        # Dans tous les espaces (ticket b8198b6f, décision 2) : le choix vaut pour la
        # personne, pas pour un espace.
        await reset_conversations(
            request, user.id, [c.id for c in CATALOG], wanted.companion_id, ALL_SPACES
        )
    log.info(
        "companion_choice_saved",
        user_id=str(user.id),
        companion_id=wanted.companion_id,
        connection_id=str(wanted.connection_id) if wanted.connection_id else None,
        model=wanted.model,
        changed=changed,
    )
    async with pool.acquire() as conn:
        return await _payload(conn, crypto, user)


@router.get("/connections/{connection_id}/models")
async def connection_models(
    connection_id: uuid.UUID, conn: ConnDep, crypto: CryptoDep, http: HttpDep, user: CurrentUser
) -> dict[str, Any]:
    """Les modèles que la personne peut choisir sur une connexion qu'elle peut utiliser :
    la liste autorisée, ou, sans liste (« tous »), ceux que la connexion annonce avec la
    clé retenue pour elle (`GET /v1/models`). La clé ne quitte pas le serveur."""
    accepted = await db_list_accepted(conn)
    usable = await _usable(conn, crypto, user, accepted)
    found = next((u for _, u in usable if u.connection.id == connection_id), None)
    if found is None:
        raise ApiError("companion_connection_not_found", status_code=404)
    allowed = found.allowed_models
    if allowed is not None:
        return {"models": [{"id": m, "display_name": ""} for m in allowed]}
    key = await resolve_connection_key(conn, crypto, user.id, found.connection)
    if key is None:
        raise ApiError("companion_connection_not_found", status_code=404)
    connection = found.connection
    try:
        models = await list_models(
            http, connection.protocol, connection.base_url, key.value.reveal()
        )
    except ModelsProbeError as exc:
        raise ApiError(exc.code, status_code=502, status=exc.status) from None
    return {"models": [{"id": m.id, "display_name": m.display_name} for m in models]}


@router.get("/companions/{companion_id}/models")
async def engine_models(
    companion_id: str, request: Request, conn: ConnDep, user: CurrentUser
) -> dict[str, Any]:
    """Les modèles qu'un moteur propose lui-même à la personne connectée — Copilot, selon
    son abonnement et la politique de son organisation (ticket 6f84fe9f) —, lus avec son
    propre jeton : deux personnes peuvent avoir deux listes. Aucun paramètre ne désigne un
    autre compte. Seulement pour un moteur accepté et permis à la personne."""
    companion = BY_ID.get(companion_id)
    if companion is None or companion.protocol:
        raise ApiError(errors.COMPANION_UNKNOWN, status_code=404)
    if companion.id not in await db_list_accepted(conn):
        raise ApiError(errors.COMPANION_NOT_ACCEPTED, status_code=403)
    if not await resolve_companion_permitted(conn, user.id, companion.id):
        raise ApiError(errors.COMPANION_CHOICE_REQUIRED, status_code=409)
    models = await _engine_models(request, user, companion.id)
    return {"models": [{"id": m.id, "display_name": m.name} for m in models]}
