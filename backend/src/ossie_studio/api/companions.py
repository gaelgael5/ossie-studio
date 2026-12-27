"""Converser avec un compagnon (`/api/companions/{id}/…`).

Toujours pour la personne connectée : aucun paramètre ne désigne un autre compte,
et sa session de compagnon n'est jamais celle d'un autre. Aucune capacité n'est
exigée ici : ce que le compagnon peut faire est borné, appel par appel, par la
surface MCP (profil agent accordé ∩ capacités de la personne).

La réponse arrive en flux SSE (`text/event-stream`), un événement JSON par ligne
`data:`. Les refus connus avant la première ligne (compagnon inconnu, non accepté,
jeton, licence…) sont des réponses d'erreur ordinaires, avec leur code. Sauf ceux qui
viennent du message lui-même (vide, trop long, fichier refusé), d'un compagnon inconnu ou
d'un droit (403), ils sont aussi écrits dans la conversation, comme un message dont le
tour échoue, et la réponse le dit (`stored: true`) : file pleine, choix, jeton ou moteur
indisponible… (second tour de revue de Gael, 11/12/2026).

Un message envoyé pendant que le compagnon répond attend son tour (ticket b44dd67c) : son
flux, le même, commence par `{"type": "queued", "position": n}`, puis `{"type":
"started"}` quand son tour commence, avant les fragments du tour. Un message dont le tour
n'a pas pu commencer reçoit `error` puis `done`, sans `started` ; il est écrit dans la
conversation avec son erreur, comme un message dont le tour échoue (Gael, 11/12/2026).

Un message jamais envoyé au moteur (refusé, retiré de la file, abandonné avant d'atteindre
le moteur) est marqué comme tel (`unsent`) : montré, il n'est jamais rejoué en tête d'une
session neuve.

Chaque réponse est rangée avec la question à laquelle elle répond (`reply_to`) et la suit
directement dans le fil : un refus « file pleine » survenu pendant un tour vient après la
réponse de ce tour (troisième tour de revue de Gael, 11/12/2026). Si ce tour est remis à
zéro, ses refus reparaissent après le vidage, comme les messages retirés de la file.

Une conversation par espace (ticket b8198b6f, Gael 27/12/2026). L'espace vient du
navigateur — `space_id`, dans l'adresse ou dans le contexte du message ; absent, la
conversation d'une personne qui n'en voit aucun — et n'est jamais cru : chaque route qui
lit, écrit, vide ou suit une conversation vérifie que la personne voit l'espace. Inconnu,
supprimé ou caché, il reçoit le même refus, `space_not_found`. L'espace d'un message est
celui de son envoi, même s'il attend son tour pendant que la personne en regarde un autre.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
import uuid
from collections.abc import AsyncIterator, Callable, Iterator, Sequence
from typing import Annotated, Any

import structlog
from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from ossie_studio.api.common import CurrentUser, require_user
from ossie_studio.app_settings.service import (
    COMPANION_ATTACHMENT_MAX_BYTES,
    COMPANION_JOURNAL_DAYS,
    value_of,
)
from ossie_studio.companions import attachments as attached
from ossie_studio.companions import errors as companion_errors
from ossie_studio.companions import journal
from ossie_studio.companions.catalog import BY_ID, CATALOG
from ossie_studio.companions.connections import resolve_usable_connections
from ossie_studio.companions.conversation import (
    ReplyRecorder,
    SpaceScope,
    StoredMessage,
    db_add_message,
    db_clear_messages,
    db_copy_messages,
    db_has_other_messages,
    db_list_messages,
    db_mark_unsent,
    db_unsent_since,
    replay_prefix,
)
from ossie_studio.companions.errors import CompanionError
from ossie_studio.companions.file_skills import db_file_type_skills, skills_block
from ossie_studio.companions.runtime import CompanionEvent
from ossie_studio.companions.sessions import CompanionSessions
from ossie_studio.companions.settings import db_get_settings, db_list_accepted
from ossie_studio.companions.spaces import resolve_space, space_context
from ossie_studio.companions.turns import (
    Finish,
    Launch,
    TurnJob,
    TurnJobs,
    TurnKey,
    Unsent,
    Waiting,
)
from ossie_studio.db import PoolBusyError
from ossie_studio.deps import ConnDep, get_settings
from ossie_studio.errors import DATABASE_BUSY, ApiError
from ossie_studio.mcp_surface.guard import resource_url
from ossie_studio.mcp_surface.page_links import db_set_page, page_document
from ossie_studio.models import GitSpace, User
from ossie_studio.spaces.service import list_visible_spaces

router = APIRouter(prefix="/api/companions", tags=["companions"])
log = structlog.get_logger(__name__)


async def _user_only(request: Request) -> User:
    """La personne connectée, sans la connexion de la requête : pour les routes qui durent
    plus que leurs lectures en base (les deux flux, l'attente de la fin d'un tour).

    `CurrentUser` ne leur convient pas (ticket 924b77ee) : il passe par la connexion de la
    requête (`deps.get_conn`), que FastAPI ne rend qu'une fois la réponse envoyée — pour un
    flux, à la fin du tour, des minutes plus tard. Dix flux ouverts vidaient le pool et
    figeaient toute l'application. Ici la connexion est rendue dès la personne identifiée ;
    restée une dépendance, l'identification précède toujours la validation du corps
    (anonyme : 401, jamais 422)."""
    async with request.app.state.pool.acquire() as conn:
        return await require_user(request, conn)


UserOnly = Annotated[User, Depends(_user_only)]

# Un message de conversation, pas un document : la borne évite qu'un envoi
# démesuré parte tel quel chez le fournisseur.
MAX_PROMPT_CHARS = 20_000

_STATUS = {
    companion_errors.COMPANION_UNKNOWN: 404,
    companion_errors.COMPANION_NOT_ACCEPTED: 403,
    companion_errors.COMPANION_TOKEN_MISSING: 409,
    companion_errors.COMPANION_TOKEN_EXPIRED: 409,
    companion_errors.COMPANION_TOKEN_REVOKED: 409,
    companion_errors.COMPANION_NO_LICENSE: 409,
    companion_errors.COMPANION_BUSY: 409,
    # Trois messages attendent déjà leur tour (ticket b44dd67c).
    companion_errors.COMPANION_QUEUE_FULL: 409,
    companion_errors.COMPANION_PROVIDER_UNAVAILABLE: 502,
    companion_errors.COMPANION_TURN_FAILED: 502,
    # N'arrive qu'en cours de tour (événement `error`) ; nommé pour ne jamais rendre un 500.
    companion_errors.COMPANION_TURN_STALLED: 502,
    # Moteur sur connexion (ticket 9ab86ed6) : rien de choisi, ou un choix qui n'est plus
    # utilisable — le volet demande de choisir. Les trois suivants n'arrivent d'ordinaire
    # qu'en cours de tour (événement `error`) ; nommés ici pour ne jamais rendre un 500.
    companion_errors.COMPANION_CHOICE_REQUIRED: 409,
    companion_errors.COMPANION_KEY_REFUSED: 502,
    companion_errors.COMPANION_MODEL_REFUSED: 502,
    companion_errors.COMPANION_LIMIT_REACHED: 502,
    # Liste des modèles du moteur illisible (ticket 6f84fe9f) : rendue par le choix du moteur.
    companion_errors.COMPANION_MODELS_UNAVAILABLE: 502,
    # L'espace de la conversation, inconnu, supprimé ou caché (ticket b8198b6f).
    companion_errors.SPACE_NOT_FOUND: 404,
}


def companion_status(code: str) -> int:
    """Le statut HTTP d'un refus nommé du compagnon (`_STATUS`), pour les autres routes du
    volet ; un code non rangé est une panne du fournisseur, jamais un 500."""
    return _STATUS.get(code, 502)


class ContextObject(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: str = Field(max_length=100)
    key: str = Field(max_length=500)


class MessageContext(BaseModel):
    """Ce que la personne regarde quand elle écrit : l'écran (chemin de l'IHM) et,
    s'il y en a un, l'objet sélectionné (type, clé ou chemin)."""

    model_config = ConfigDict(extra="forbid")
    screen: str = Field(max_length=500)
    object: ContextObject | None = None
    # L'espace regardé (choisi dans l'en-tête, absent du chemin) : la page regardée
    # (`get_current_page`) et les liens vers les documents le portent (08/12/2026), et le
    # message appartient à la conversation de cet espace (ticket b8198b6f).
    space_id: uuid.UUID | None = None


class MessageIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Bornes vérifiées dans la route, pour un refus nommé (jamais une troncature).
    text: str
    context: MessageContext | None = None
    # Fichiers texte joints, lus par le navigateur (demande de Gael du 07/12/2026).
    attachments: list[attached.Attachment] = Field(default_factory=list)
    # Identifiant donné par le navigateur à son envoi (08/12/2026) : revenu après une
    # coupure, il reconnaît son tour (`/turn`) — ou sait que l'envoi n'est pas arrivé.
    client_turn_id: str = Field(default="", max_length=100)


def _sessions(request: Request) -> CompanionSessions:
    sessions: CompanionSessions = request.app.state.companion_sessions
    return sessions


def _companion_or_404(companion_id: str) -> None:
    if companion_id not in BY_ID:
        raise ApiError(companion_errors.COMPANION_UNKNOWN, status_code=404)


async def _space_or_404(conn: ConnDep, user: User, space_id: uuid.UUID | None) -> GitSpace | None:
    """L'espace de la conversation demandée, si la personne le voit (ticket b8198b6f)."""
    try:
        return await resolve_space(conn, user, space_id)
    except CompanionError as exc:
        raise ApiError(exc.code, status_code=_STATUS[exc.code]) from None


async def _remember_page(conn: ConnDep, user: User, context: MessageContext) -> None:
    """La page d'où la personne écrit, pour `get_current_page`. Son espace vient du
    navigateur : l'appelant a vérifié que la personne le voit (`resolve_space`), sinon la
    page rendue révélerait le slug et le nom d'un espace caché (ticket 66be96c1)."""
    selected = context.object.model_dump() if context.object is not None else None
    await db_set_page(conn, user.id, context.screen, context.space_id, selected)


def _prompt(body: MessageIn, space: GitSpace | None, skills: str = "") -> str:
    """Le message tel que le compagnon le reçoit : précédé du contexte (l'espace de la
    conversation, l'écran), des skills d'analyse des fichiers joints, puis des fichiers."""
    files = skills + attached.prompt_block(body.attachments)
    if body.context is None:
        return files + body.text
    where = f"{space_context(space)}; screen {body.context.screen}"
    # Le document que montre la page, nommé comme read_document l'attend (08/12/2026).
    shown = page_document(body.context.screen)
    if shown is not None:
        where += f" (document {shown['document_type']} {json.dumps(shown['identity'])})"
    if body.context.object is not None:
        where += f"; selected {body.context.object.type} {body.context.object.key}"
    return f"[Ossie-studio context: {where}]\n\n{files}{body.text}"


async def _attachment_max_bytes(conn: ConnDep, request: Request) -> int:
    return await value_of(conn, await get_settings(request), COMPANION_ATTACHMENT_MAX_BYTES)


def _check_message(body: MessageIn, max_bytes: int) -> None:
    """Refus nommés, jamais une troncature. Un message peut n'être que des fichiers."""
    if not body.text.strip() and not body.attachments:
        raise ApiError("invalid_request", status_code=400, fields=[attached.EMPTY])
    if len(body.text) > MAX_PROMPT_CHARS:
        raise ApiError("invalid_request", status_code=400, fields=["companion_message_too_long"])
    refused = attached.check(body.attachments, max_bytes)
    if refused is not None:
        raise ApiError(
            "invalid_request",
            status_code=400,
            fields=[refused],
            max_kb=max_bytes // 1024,
            max_files=attached.MAX_ATTACHMENTS,
        )


def _space_of(body: MessageIn) -> uuid.UUID | None:
    """L'espace de la conversation d'un message : celui d'où il a été envoyé."""
    return body.context.space_id if body.context is not None else None


def _finisher(
    request: Request,
    user_id: uuid.UUID,
    companion_id: str,
    space_id: uuid.UUID | None,
    turn_id: uuid.UUID,
    started: float,
    message_id: int,
) -> Finish:
    """Ce que le tour range à sa fin, navigateur présent ou non : la réponse dans la
    conversation de l'espace d'où vient le message (même interrompue), et toujours dans le
    journal, même vide. Espace supprimé pendant la réponse : sa conversation est partie avec
    lui, seul le journal garde la réponse (ticket b8198b6f).

    Un tour fini sans que son message atteigne le moteur (`undelivered` : session fermée ou
    occupée au premier pas) marque le message (`message_id`) et sa réponse comme jamais
    envoyés : ils ne seront pas rejoués (ticket b44dd67c)."""

    async def finish(recorder: ReplyRecorder) -> None:
        # Le flux est fini : plus aucun appel d'outil n'appartient à ce tour (ticket
        # 88e928a7). Retiré d'abord, même si l'écriture ci-dessous échoue.
        journal.unfollow_turn(request.app.state, user_id, companion_id, turn_id)
        if recorder.error == companion_errors.COMPANION_TURN_STALLED:
            await _close_stalled(request, user_id, companion_id, space_id)
        end = journal.TurnEnd(
            turn_id=turn_id,
            user_id=user_id,
            companion_id=companion_id,
            content=recorder.content,
            tools=list(recorder.tools),
            error=recorder.error,
            duration_ms=_elapsed(started),
        )
        # La ligne « réponse » au journal suit la conversation ; pool épuisé, elle est
        # gardée pour le passage suivant (ticket bcdd77c6).
        async with journal.closing(request.app.state.pool, request.app.state, end) as conn:
            if recorder.content or recorder.tools or recorder.error:
                with _space_gone_is_fine(turn_id):
                    await db_add_message(
                        conn,
                        user_id,
                        companion_id,
                        space_id,
                        "assistant",
                        recorder.content,
                        recorder.tools,
                        recorder.error,
                        unsent=recorder.undelivered,
                        reply_to=message_id,
                    )
            if recorder.undelivered:
                await db_mark_unsent(conn, message_id)

    return finish


@contextlib.contextmanager
def _space_gone_is_fine(turn_id: uuid.UUID) -> Iterator[None]:
    """L'espace supprimé entre-temps (ticket b8198b6f) : sa conversation est partie avec
    lui, il n'y a plus où écrire. Ce n'est pas un échec, et le journal suit son cours."""
    try:
        yield
    except CompanionError as exc:
        if exc.code != companion_errors.SPACE_NOT_FOUND:
            raise
        log.info("companion_message_space_gone", turn_id=str(turn_id))


async def _close_stalled(
    request: Request, user_id: uuid.UUID, companion_id: str, space_id: uuid.UUID | None
) -> None:
    """Ferme la session d'un tour resté sans activité (ticket b44dd67c, 11/12/2026), avant
    que le tour suivant ne parte : le moteur figé, peut-être encore occupé par la demande
    abandonnée, n'est pas réutilisé — sa réponse tardive se mêlerait au tour suivant (la
    file d'événements de Copilot est celle de toute la session). Le tour suivant ouvre une
    session neuve, qui reçoit le fil stocké. Bornée : une fermeture qui traîne ne retient
    pas la file, la session étant déjà oubliée (`CompanionSessions.reset`)."""
    try:
        async with asyncio.timeout(STALLED_CLOSE_SECONDS):
            await _sessions(request).reset(
                user_id, companion_id, reason="stalled", scope=SpaceScope.one(space_id)
            )
    except Exception as exc:
        log.warning("companion_stalled_session_not_closed", error=type(exc).__name__)


Refuse = Callable[[str], journal.TurnEnd]


def _refuser(user_id: uuid.UUID, companion_id: str, turn_id: uuid.UUID, started: float) -> Refuse:
    """La fin au journal d'un message dont le tour n'a pas commencé : refus d'avant le flux,
    file pleine, lancement refusé ou message retiré de la file (ticket b44dd67c), ou pool
    épuisé avant son départ (ticket bcdd77c6). Le journal garde ainsi chaque message reçu,
    même jamais envoyé au compagnon."""

    def refused(code: str) -> journal.TurnEnd:
        return journal.TurnEnd(
            turn_id=turn_id,
            user_id=user_id,
            companion_id=companion_id,
            content="",
            tools=[],
            error=code,
            duration_ms=_elapsed(started),
        )

    return refused


def _unsender(request: Request, user_id: uuid.UUID, body: MessageIn, refuse: Refuse) -> Unsent:
    """Range un message en attente dont le tour ne commencera pas (lancement refusé, retiré
    de la file) comme un message dont le tour échoue : dans la conversation, le message puis
    une réponse vide qui porte l'erreur — les deux lignes qu'écrivent `_store_message` et
    `_finisher` pour un tour en échec, rendues de même par le volet —, puis au journal.
    Gael, 11/12/2026 : « je préfère qu'il apparaisse avec l'erreur » (ticket b44dd67c).

    Les deux lignes ensemble ou aucune : la conversation ne montre jamais le message sans sa
    raison. Toujours dans l'espace d'où il a été envoyé (ticket b8198b6f). La page d'où il a
    été écrit n'est pas retenue : le compagnon ne l'a jamais vu."""

    async def unsent(code: str, shown_in: str) -> None:
        await _store_unsent(request, user_id, shown_in, body, code, refuse(code))

    return unsent


async def _store_unsent(
    request: Request,
    user_id: uuid.UUID,
    companion_id: str,
    body: MessageIn,
    code: str,
    end: journal.TurnEnd,
) -> None:
    """Le message jamais envoyé au moteur et la réponse vide qui porte son erreur, ensemble
    ou pas du tout, marqués comme jamais envoyés : montrés, jamais rejoués au moteur. Puis
    la fin du tour au journal (`end`), gardée pour plus tard si le pool est épuisé."""
    state, space_id = request.app.state, _space_of(body)
    async with journal.closing(state.pool, state, end) as conn:
        with _space_gone_is_fine(end.turn_id):
            async with conn.transaction():
                message_id = await db_add_message(
                    conn,
                    user_id,
                    companion_id,
                    space_id,
                    "user",
                    body.text,
                    attachments=attached.summary(body.attachments),
                    unsent=True,
                )
                await db_add_message(
                    conn,
                    user_id,
                    companion_id,
                    space_id,
                    "assistant",
                    "",
                    (),
                    code,
                    unsent=True,
                    reply_to=message_id,
                )


def _kept_in_conversation(code: str) -> bool:
    """Un refus immédiat qui s'écrit dans la conversation (second tour de revue de Gael,
    11/12/2026) : tous, sauf un compagnon ou un espace inconnu (aucune conversation où
    l'écrire) et un refus de droit (403). Les refus du message lui-même (vide, trop long,
    fichier) ne sont jamais des `CompanionError` : ils partent avant, sans rien écrire."""
    return _STATUS[code] not in (403, 404)


async def _refused_now(
    request: Request,
    user_id: uuid.UUID,
    companion_id: str,
    body: MessageIn,
    refuse: Refuse,
    code: str,
    **args: object,
) -> ApiError:
    """Un refus avant tout tour, rendu en erreur ordinaire. S'il ne vient ni du message ni
    d'un droit, il est d'abord écrit dans la conversation, exactement comme un message en
    attente qui échoue (`_unsender`) ; `stored` le dit au volet, qui relit la conversation
    au lieu de rendre le texte à la saisie. Puis le journal, comme avant ; pool épuisé, sa
    ligne « réponse » est gardée pour le passage suivant (ticket bcdd77c6)."""
    state = request.app.state
    if _kept_in_conversation(code):
        await _store_unsent(request, user_id, companion_id, body, code, refuse(code))
        args["stored"] = True
    else:
        await journal.close_turn(state.pool, state, refuse(code))
    return ApiError(code, status_code=_STATUS[code], **args)


async def _store_message(request: Request, user: User, companion_id: str, body: MessageIn) -> int:
    """Écrit le message de la personne dans le fil, tel que tapé (sans le contexte), avec la
    page d'où elle écrit : au moment où son tour commence, jamais avant (ticket 6c37b0a7,
    et ticket b44dd67c pour un message en attente), donc une seule fois. Rend son
    identifiant.

    Le message puis la page, ensemble : le message écrit retient l'espace jusqu'à la fin,
    sa suppression attend. Déjà supprimé (`SPACE_NOT_FOUND`, ticket b8198b6f), la session
    tout juste ouverte pour lui ne servira plus : elle est fermée."""
    space_id = _space_of(body)
    try:
        async with request.app.state.pool.acquire() as conn, conn.transaction():
            message_id = await db_add_message(
                conn,
                user.id,
                companion_id,
                space_id,
                "user",
                body.text,
                attachments=attached.summary(body.attachments),
            )
            if body.context is not None:
                await _remember_page(conn, user, body.context)
    except CompanionError:
        await _sessions(request).reset(user.id, companion_id, scope=SpaceScope.one(space_id))
        raise
    return message_id


def _launcher(
    request: Request,
    user: User,
    companion_id: str,
    body: MessageIn,
    prompt: str,
    turn_id: uuid.UUID,
    mcp_url: str,
    job: TurnJob,
) -> Launch:
    """Ce qui se fait quand vient le tour d'un message en attente, et non à son envoi
    (ticket b44dd67c) : relire le fil pour la reprise d'une session neuve, ouvrir la
    session, écrire le message, rattacher les appels d'outils à ce tour. Les mêmes pas, dans
    le même ordre, que pour un message parti tout de suite (`send_message`).

    L'espace est revérifié (ticket b8198b6f) : supprimé, ou retiré à la personne pendant
    l'attente, le message ne part pas (`SPACE_NOT_FOUND`)."""
    space_id = _space_of(body)

    async def launch() -> tuple[AsyncIterator[CompanionEvent], Finish]:
        launched = time.perf_counter()
        async with request.app.state.pool.acquire() as conn:
            await resolve_space(conn, user, space_id)
            history = await db_list_messages(conn, user.id, companion_id, space_id)
        events = await _sessions(request).stream(
            user.id, companion_id, prompt, mcp_url, replay_prefix(history), space_id
        )
        message_id = job.question_id = await _store_message(request, user, companion_id, body)
        journal.follow_turn(request.app.state, user.id, companion_id, turn_id)
        finish = _finisher(request, user.id, companion_id, space_id, turn_id, launched, message_id)
        return events, finish

    return launch


async def _sse(job: TurnJob, after: int) -> AsyncIterator[str]:
    """Les fragments du tour en SSE, chacun avec son numéro (`seq`) : le navigateur coupé
    reprend au suivant. Sa déconnexion n'arrête que cette lecture, jamais le tour."""
    async for payload in job.follow(after):
        yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _turns(request: Request) -> TurnJobs:
    jobs: TurnJobs = request.app.state.companion_turn_jobs
    return jobs


_SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}

# Ce que « Nouvelle conversation » attend, au plus, qu'un tour interrompu ait fini de se
# ranger (deux écritures, après l'attente éventuelle d'une connexion du pool).
TURN_SETTLE_SECONDS = 15.0
# … et, avant cela, qu'un message accepté devienne le tour en cours (ticket b44dd67c) :
# l'ouverture de sa session dure jusqu'à 15 s, plus deux écritures.
TURN_LAUNCH_SECONDS = 20.0
# Ce qu'attend, au plus, la fermeture de la session d'un tour resté sans activité.
STALLED_CLOSE_SECONDS = 10.0
# Une minute du réglage `turn_idle_minutes`, en secondes (réduite par les tests).
MINUTE_SECONDS = 60.0


def _elapsed(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 1)


@router.get("")
async def list_available(
    conn: ConnDep, request: Request, user: CurrentUser
) -> list[dict[str, Any]]:
    """Les compagnons acceptés sur l'application, et si la personne y est reliée.
    Vide : le bouton du volet n'apparaît pas (ticket b4ebfb45)."""
    accepted = await db_list_accepted(conn)
    linked = {
        r["companion_id"]
        for r in await conn.fetch(
            "SELECT companion_id FROM companion_links "
            "WHERE user_id = $1 AND token_encrypted IS NOT NULL",
            user.id,
        )
    }
    # Un moteur sur connexion (Claude, ticket 9ab86ed6) n'a pas de compte à relier : il est
    # prêt dès que la personne peut utiliser au moins une connexion de son protocole.
    for c in CATALOG:
        if c.protocol and c.id in accepted:
            crypto = request.app.state.crypto
            if await resolve_usable_connections(conn, crypto, user.id, c.protocol):
                linked.add(c.id)
    max_bytes = await _attachment_max_bytes(conn, request)
    journal_days = await value_of(conn, await get_settings(request), COMPANION_JOURNAL_DAYS)
    return [
        {
            "id": c.id,
            "label": c.label,
            "linked": c.id in linked,
            # Vrai : le moteur se choisit par une connexion et un modèle dans le volet
            # (ticket 9ab86ed6), au lieu d'un compte à relier.
            "connection_engine": bool(c.protocol),
            "max_chars": MAX_PROMPT_CHARS,
            "max_attachment_bytes": max_bytes,
            "max_attachments": attached.MAX_ATTACHMENTS,
            # La mention du volet : les échanges sont conservés tant de jours (08/12/2026).
            "journal_days": journal_days,
        }
        for c in CATALOG
        if c.id in accepted
    ]


@router.get("/{companion_id}/conversation")
async def get_conversation(
    companion_id: str, conn: ConnDep, user: CurrentUser, space_id: uuid.UUID | None = None
) -> dict[str, Any]:
    """La conversation de la personne avec ce compagnon dans cet espace.

    `other_conversations` : elle en a une autre, dans un autre espace ou avec un autre
    compagnon. Changer de moteur ou de modèle les efface toutes : le volet le demande avant
    (ticket b8198b6f, décision 2). Rien n'est dit de l'espace, que la personne ne voit
    peut-être plus."""
    _companion_or_404(companion_id)
    await _space_or_404(conn, user, space_id)
    messages = await db_list_messages(conn, user.id, companion_id, space_id)
    return {
        "messages": [m.payload() for m in messages],
        "other_conversations": await db_has_other_messages(conn, user.id, companion_id, space_id),
    }


@router.delete("/{companion_id}/conversation", status_code=204)
async def clear_conversation(
    companion_id: str, request: Request, user: UserOnly, space_id: uuid.UUID | None = None
) -> None:
    """« Nouvelle conversation » dans cet espace : la session du moteur fermée pour que la
    suivante reparte sans les échanges précédents, et la conversation vidée en base. Celles
    des autres espaces, leur réponse en cours et leurs messages en attente ne changent pas
    (ticket b8198b6f)."""
    _companion_or_404(companion_id)
    async with request.app.state.pool.acquire() as conn:
        await _space_or_404(conn, user, space_id)
    await reset_conversations(
        request, user.id, [companion_id], companion_id, SpaceScope.one(space_id)
    )


async def reset_conversations(
    request: Request,
    user_id: uuid.UUID,
    companion_ids: Sequence[str],
    shown_in: str,
    scope: SpaceScope,
) -> None:
    """Le geste de « Nouvelle conversation » pour ces compagnons et ces espaces : le sien,
    dans l'espace regardé, pour le bouton ; chacun, dans tous les espaces, pour le changement
    de moteur ou de modèle (ticket 9ab86ed6, règle du ticket 6f84fe9f ; tous les espaces :
    ticket b8198b6f, décision 2). Ne tient aucune connexion pendant l'attente : la fin du
    tour en demande une au pool.

    Les messages qui attendaient leur tour sont retirés de la file d'abord (ticket
    b44dd67c) : sinon le suivant partirait dès la fin du tour interrompu, sur une session
    neuve, et répondrait dans la conversation qu'on vide. Ils sont écrits, avec leur raison
    (`companion_queue_dropped`), dans la conversation de `shown_in` une fois toutes vidées :
    celle que la personne a sous les yeux après la remise à zéro (Gael, 11/12/2026 : « je
    préfère qu'il apparaisse avec l'erreur »), chacun dans son espace. Écrits avant, ils
    partiraient avec le vidage, qui efface (aucune archive).

    Les refus rangés pendant le tour interrompu (file pleine) suivent la même règle : ils
    reparaissent, avec leur raison, dans la conversation de `shown_in`, avant les messages
    retirés — l'ordre qu'aurait eu le fil sans remise à zéro. Toujours jamais envoyés.
    Ceux des tours d'avant partent avec le vidage (troisième tour de revue de Gael,
    11/12/2026)."""
    turns = _turns(request)
    dropped: list[tuple[TurnKey, list[Waiting]]] = []
    refused: list[StoredMessage] = []
    try:
        for companion_id in companion_ids:
            key = (user_id, companion_id)
            dropped.append((key, turns.drop_waiting(key, scope)))
            refused.extend(await _reset_one(request, user_id, companion_id, scope))
    finally:
        try:
            if refused:
                async with request.app.state.pool.acquire() as conn, conn.transaction():
                    await db_copy_messages(conn, user_id, shown_in, refused)
        finally:
            # Même si le vidage a échoué : chaque message retiré est rangé, et son flux
            # finit au lieu de dire « en attente » pour toujours.
            for key, items in dropped:
                await turns.refuse_dropped(key, items, shown_in)


async def _reset_one(
    request: Request, user_id: uuid.UUID, companion_id: str, scope: SpaceScope
) -> list[StoredMessage]:
    """Interrompt le tour, ferme les sessions et vide les conversations visées ; rend les
    refus rangés pendant le tour interrompu, effacés avec elles, pour qu'ils soient récrits
    après. Un tour d'un espace qui n'est pas visé continue, et n'est pas attendu."""
    turns, key = _turns(request), (user_id, companion_id)

    def current() -> TurnJob | None:
        job = turns.get(key)
        return job if job is not None and scope.covers(job.space_id) else None

    try:
        # Un message entre son acceptation et le début de son tour (session qui s'ouvre)
        # écrirait son message et sa réponse après le vidage : on attend qu'il devienne le
        # tour en cours, pour l'interrompre et le ranger comme lui.
        async with asyncio.timeout(TURN_LAUNCH_SECONDS):
            await turns.launched(key, scope)
    except TimeoutError:
        log.warning("companion_turn_not_launched", companion_id=companion_id)
    # La session d'abord, puis la fin du tour qu'elle interrompt, puis le vidage (ticket
    # 1c640278) : un tour en cours — lancé d'un autre onglet — range sa réponse partielle
    # en se terminant ; vidée avant, la conversation la recevait après coup. Aucune
    # connexion n'est tenue pendant cette attente (`UserOnly`) : la fin du tour en demande
    # une au pool.
    running = current()
    question_id = running.question_id if running is not None and not running.done else None
    await _sessions(request).reset(user_id, companion_id, scope=scope)
    job = current()
    if job is not None:
        try:
            async with asyncio.timeout(TURN_SETTLE_SECONDS):
                await job.settled()
        except TimeoutError:
            # Le vidage a lieu quand même : la personne l'a demandé. Si ce tour finit par
            # se ranger, sa réponse reparaîtra dans la conversation — d'où cette trace.
            log.warning("companion_turn_not_settled", companion_id=companion_id)
    async with request.app.state.pool.acquire() as conn, conn.transaction():
        refused = (
            await db_unsent_since(conn, user_id, companion_id, question_id, scope)
            if question_id is not None
            else []
        )
        await db_clear_messages(conn, user_id, companion_id, scope)
    return refused


def _interrupted(request: Request, refuse: Refuse, exc: BaseException) -> None:
    """Un tour accepté qui ne démarre pas faute de connexion (ticket bcdd77c6) : sa fin au
    journal est gardée pour le passage suivant, sans nouvelle attente d'un pool épuisé."""
    if isinstance(exc, PoolBusyError):
        journal.defer(request.app.state, refuse(DATABASE_BUSY))


@router.post("/{companion_id}/messages")
async def send_message(
    companion_id: str, body: MessageIn, request: Request, user: UserOnly
) -> StreamingResponse:
    # Aucune connexion de requête ici (ticket 924b77ee) : chaque lot de lectures ou
    # d'écritures prend la sienne et la rend. Rien n'est tenu pendant l'ouverture de la
    # session (`stream`, jusqu'à 15 s, qui prend ses propres connexions : en tenir une ici
    # en demandait une seconde au pool, et se bloquait pool presque plein), ni surtout
    # pendant la diffusion, qui dure tout le tour.
    pool, space_id = request.app.state.pool, _space_of(body)
    async with pool.acquire() as conn:
        # D'abord l'espace (ticket b8198b6f) : inconnu, supprimé ou caché, rien n'est lu ni
        # écrit — le message n'a pas de conversation.
        space = await _space_or_404(conn, user, space_id)
        max_bytes = await _attachment_max_bytes(conn, request)
    # Fichiers bureautiques (08/12/2026) : un .pptx devient son texte avant les bornes,
    # texte borné par la taille des fichiers joints. Dans un fil à part et sans connexion
    # tenue (ticket 0f44e233) : l'extraction est synchrone et peut durer, la boucle
    # d'événements reste libre pour les autres requêtes.
    decoded, refused = await asyncio.to_thread(attached.decode, body.attachments, max_bytes)
    if refused is not None:
        raise ApiError(
            "invalid_request",
            status_code=400,
            fields=[refused],
            max_kb=max_bytes // 1024,
            max_files=attached.MAX_ATTACHMENTS,
        )
    body = body.model_copy(update={"attachments": decoded})
    async with pool.acquire() as conn:
        _check_message(body, max_bytes)
        history = await db_list_messages(conn, user.id, companion_id, space_id)
        # Skills d'analyse par type de fichier, données d'office (Gael, 08/12/2026).
        file_skills = await db_file_type_skills(
            conn, {attached.extension(a.name) for a in body.attachments}
        )
        prompt = _prompt(body, space, skills_block(file_skills))
        # Délai sans activité et longueur de la file, réglés dans le back-office du
        # compagnon (ticket b44dd67c, 11/12/2026) ; leurs défauts sans réglage.
        settings = await db_get_settings(conn, companion_id)
        # Journal (08/12/2026) : le message y est rangé dès sa réception, avant l'appel au
        # moteur — même s'il attend son tour ; un refus y est rangé aussi. D'abord les fins
        # de tours gardées faute de connexion (ticket bcdd77c6), pour qu'elles précèdent.
        await journal.catch_up(conn, request.app.state)
        started = time.perf_counter()
        turn_id = await journal.start_turn(
            conn,
            user_id=user.id,
            companion_id=companion_id,
            text=body.text,
            context=body.context.model_dump(mode="json") if body.context is not None else None,
            attachments=attached.summary(body.attachments),
            prompt=prompt,
            keep_days=await value_of(conn, await get_settings(request), COMPANION_JOURNAL_DAYS),
        )
    turns, key = _turns(request), (user.id, companion_id)
    job = TurnJob(
        turn_id=turn_id,
        text=body.text,
        attachments=attached.summary(body.attachments),
        client_turn_id=body.client_turn_id,
        space_id=space_id,
        idle_seconds=settings.turn_idle_minutes * MINUTE_SECONDS,
    )
    mcp_url = resource_url(request)
    refuse = _refuser(user.id, companion_id, turn_id, started)
    try:
        # Le tour est retenu avant l'ouverture de la session et avant toute écriture dans
        # la conversation (ticket 6c37b0a7). Si un tour tourne ou se prépare déjà — double
        # appui, second onglet, message tapé pendant la réponse —, ce message attend son
        # tour dans la file (ticket b44dd67c), sans rien écrire dans le fil.
        immediate = turns.admit(
            key,
            job,
            _launcher(request, user, companion_id, body, prompt, turn_id, mcp_url, job),
            _unsender(request, user.id, body, refuse),
            max_waiting=settings.queue_max,
        )
    except CompanionError as exc:
        # File pleine : le tour en cours se lance peut-être encore (session qui s'ouvre),
        # sa question pas encore rangée. Le refus attend qu'elle le soit, pour venir après
        # la réponse de ce tour dans le fil (troisième tour de revue de Gael, 11/12/2026 ;
        # `in_reply_order` fait le reste). Borné : un lancement qui traîne ne retient pas
        # le refus au-delà de ce qu'attend « Nouvelle conversation ».
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(TURN_LAUNCH_SECONDS):
                await turns.launched(key)
        raise await _refused_now(
            request, user.id, companion_id, body, refuse, exc.code, max=settings.queue_max
        ) from exc
    if not immediate:
        # Son flux s'ouvre tout de suite : `queued`, puis son tour quand il vient. Le
        # navigateur parti, le message part quand même (Gael, 08/12/2026, voir `turns.py`).
        return StreamingResponse(_sse(job, 0), media_type="text/event-stream", headers=_SSE_HEADERS)
    try:
        events = await _sessions(request).stream(
            user.id, companion_id, prompt, mcp_url, replay_prefix(history), space_id
        )
    except CompanionError as exc:
        # Le refus est écrit avant de rendre la réservation : un message qui attendait
        # derrière lui ne passe pas devant dans la conversation.
        try:
            refusal = await _refused_now(request, user.id, companion_id, body, refuse, exc.code)
        finally:
            turns.release(key)
        raise refusal from exc
    except BaseException as exc:
        _interrupted(request, refuse, exc)
        turns.release(key)
        raise
    try:
        message_id = job.question_id = await _store_message(request, user, companion_id, body)
        # Accepté et rangé : les appels d'outils de la personne avec ce compagnon se
        # rattachent désormais à ce tour — jamais à un envoi refusé ou qui attend son tour
        # (tickets 6c37b0a7, b44dd67c).
        journal.follow_turn(request.app.state, user.id, companion_id, turn_id)
        # Le tour tourne dans une tâche du serveur (08/12/2026) : il va au bout même si le
        # navigateur se coupe ; celui-ci lit les fragments et peut reprendre (`/turn/events`).
        finish = _finisher(request, user.id, companion_id, space_id, turn_id, started, message_id)
        turns.start(key, job, events, finish)
    except BaseException as exc:
        # Le tour accepté ne démarrera pas (base coupée, pool épuisé, requête annulée) : sa
        # réservation est rendue, sinon la personne resterait « occupée » pour toujours. Le
        # flux, jamais parcouru, n'a pas pris le verrou de la session.
        _interrupted(request, refuse, exc)
        turns.release(key)
        if isinstance(exc, CompanionError) and exc.code == companion_errors.SPACE_NOT_FOUND:
            # Espace supprimé pendant l'ouverture de la session (ticket b8198b6f) : le refus
            # nommé, pas une panne.
            raise await _refused_now(
                request, user.id, companion_id, body, refuse, exc.code
            ) from exc
        raise
    # Pas de mise en tampon par un relais : chaque fragment part aussitôt.
    return StreamingResponse(_sse(job, 0), media_type="text/event-stream", headers=_SSE_HEADERS)


@router.get("/{companion_id}/turn")
async def turn_state(
    companion_id: str,
    request: Request,
    conn: ConnDep,
    user: CurrentUser,
    client_turn_id: str = "",
) -> dict[str, Any]:
    """Le dernier tour de la personne avec ce compagnon : en cours, fini, ou aucun ; et les
    messages qui attendent leur tour (`queue`, absente s'il n'y en a pas). Le navigateur
    revenu (réseau rétabli, page rouverte) sait s'il doit reprendre la lecture.

    Avec `client_turn_id` (ticket b44dd67c) : le tour envoyé sous cet identifiant, en
    attente (avec son rang), en cours, fini — parmi les plus récents —, ou `unknown`. Le
    navigateur coupé à l'envoi sait ainsi si son message est arrivé, même s'il attendait
    derrière un autre, et ne le renvoie pas en double.

    Tous espaces confondus, chaque tour disant le sien (`space_id`, ticket b8198b6f) : le
    volet montre ceux de l'espace regardé, et sait que l'agent répond dans un autre. Un tour
    d'un espace que la personne ne voit plus n'est pas rendu, son texte non plus ; demandé
    par son identifiant, il reçoit le refus de tout espace caché."""
    _companion_or_404(companion_id)
    turns, key = _turns(request), (user.id, companion_id)
    if client_turn_id:
        found = turns.find(key, client_turn_id)
        if found is None:
            return {"state": "unknown"}
        await _space_or_404(conn, user, found.space_id)
        return found.state()
    visible = {None, *(space.id for space in await list_visible_spaces(conn, user))}
    job = turns.get(key)
    state: dict[str, Any] = (
        job.state() if job is not None and job.space_id in visible else {"state": "idle"}
    )
    queue = [waiting for waiting in turns.waiting(key) if waiting.space_id in visible]
    if queue:
        state["queue"] = [waiting.state() for waiting in queue]
    return state


@router.get("/{companion_id}/turn/events")
async def turn_events(
    companion_id: str, request: Request, user: UserOnly, after: int = 0, client_turn_id: str = ""
) -> StreamingResponse:
    """La suite du dernier tour — ou, avec `client_turn_id`, du tour envoyé sous cet
    identifiant, même encore en attente (ticket b44dd67c) — à partir du fragment `after` :
    les fragments manqués, puis le direct jusqu'à la fin. `UserOnly` : la lecture ne tient
    aucune connexion."""
    _companion_or_404(companion_id)
    turns, key = _turns(request), (user.id, companion_id)
    job = turns.find(key, client_turn_id) if client_turn_id else turns.get(key)
    if job is None:
        raise ApiError("not_found", status_code=404)
    async with request.app.state.pool.acquire() as conn:
        await _space_or_404(conn, user, job.space_id)
    return StreamingResponse(_sse(job, after), media_type="text/event-stream", headers=_SSE_HEADERS)


class DecisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    accepted: bool


@router.post("/{companion_id}/confirmations/{call_id}", status_code=204)
async def decide_write(
    companion_id: str, call_id: str, body: DecisionBody, request: Request, user: CurrentUser
) -> None:
    """« Accepter » ou « Refuser » une écriture demandée par SON compagnon (ticket
    33ce53bb). Plus rien n'attend sous ce numéro (déjà tranchée, tour terminé,
    session fermée) : 404, rien n'est écrit. Sans l'espace : le numéro désigne la demande,
    et l'écriture acceptée revérifie elle-même les droits de la personne."""
    if not _sessions(request).resolve_confirmation(user.id, companion_id, call_id, body.accepted):
        raise ApiError("not_found", status_code=404)


@router.delete("/{companion_id}/session", status_code=204)
async def end_session(companion_id: str, request: Request, user: CurrentUser) -> None:
    """Ferme les sessions de la personne avec ce compagnon, dans tous ses espaces."""
    await _sessions(request).reset(user.id, companion_id)
