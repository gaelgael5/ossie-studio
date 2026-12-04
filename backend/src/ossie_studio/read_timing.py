"""Chronométrage des lectures, étape par étape (ticket b1063fe5, epic « Métriques de
lecture » 9ad3c32a).

Gael (03/12/2026) : le temps de lecture « quand on charge un document » est trop long ;
avant de décider d'une refonte (lire depuis la base plutôt que depuis un `git worktree`),
il veut savoir **où part le temps**. Chaque lecture de haut niveau émet donc **un seul**
événement de journal `read_timing`, à la fin, y compris en échec : qui lit (étiquette de
l'écran ou de la primitive), la durée totale et la durée de chaque étape franchie
(attente des verrous, réalignement de la copie, worktree, comparaison de l'index, lecture
sur le disque…).

Mécanique : un `ContextVar` porte la mesure en cours.
- `measured_read` ouvre une mesure, ou rejoint celle déjà ouverte : une lecture qui en
  appelle une autre (`indexed_view` → `run_in_view`) ne produit pas deux événements, ses
  étapes s'ajoutent à la lecture englobante ;
- `step` et `note` ne font rien hors d'une lecture mesurée : les mêmes chemins de code
  servent aux écritures, qui n'émettent rien (hors de l'epic) ;
- l'étiquette est posée une fois par requête (`label_request` : gabarit de la route HTTP,
  lu à l'émission, quand le routage est fait ; `label_as` : nom de la primitive MCP) ;
- une étape imbriquée dans la même étape n'est comptée qu'une fois (une lecture du raw en
  base qui en appelle une autre) ;
- depuis la bascule raw (ticket 1e5b3664), le raw des sources se lit en base, plus dans
  Git : `raw_db_read` compte ces lectures dans l'étape `raw_db`, dans la lecture en cours
  ou, hors de toute lecture mesurée, dans une lecture à elle seule (ticket 558ea09f) ;
  sans cela, une comparaison avant / après la bascule ferait disparaître le temps du raw
  au lieu de le montrer en base.

Contraintes du ticket : aucun travail ajouté pour la mesure (rien que l'horloge), aucun
contenu ni secret dans l'événement (jamais l'environnement git, qui porte des
identifiants), et une mesure qui échoue ne fait jamais échouer la lecture.
"""

from __future__ import annotations

import asyncio
import functools
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, MutableMapping
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

import structlog

log = structlog.get_logger(__name__)

EVENT = "read_timing"
UNLABELED = "sans_etiquette"

# Étapes mesurées (suffixe `_ms` dans l'événement).
COPY_LOCK_WAIT = "copy_lock_wait"
ALIGN = "align"
VIEW_LOCK_WAIT = "view_lock_wait"
DRAFT_LOAD = "draft_load"
WORKTREE = "worktree"
INDEX_COMPARE = "index_compare"
READ_FN = "read_fn"
DRAFT_DB = "draft_db"
GIT_BLOB = "git_blob"
RAW_DB = "raw_db"

# Motifs de préparation du worktree d'une vue.
WT_UP_TO_DATE = "up_to_date"
WT_CREATED = "created"
WT_MISSING_STAMP = "missing_stamp"
WT_HEAD_MOVED = "head_moved"
WT_DRAFT_CHANGED = "draft_changed"


@dataclass
class _Timing:
    function: str
    started: float = field(default_factory=time.perf_counter)
    steps: dict[str, float] = field(default_factory=dict)
    attrs: dict[str, Any] = field(default_factory=dict)
    # Étapes en cours : une étape imbriquée dans elle-même n'est pas comptée deux fois.
    open: set[str] = field(default_factory=set)


@dataclass
class _Label:
    """L'étiquette de la requête : fixée (`label_as`), ou lue dans le scope ASGI à
    l'émission (le gabarit de route n'existe qu'une fois le routage fait)."""

    fixed: str | None = None
    scope: MutableMapping[str, Any] | None = None

    def resolve(self) -> str | None:
        if self.fixed:
            return self.fixed
        if self.scope is None:
            return None
        route = self.scope.get("route")
        path = getattr(route, "path", None) or self.scope.get("path", "")
        return f"{self.scope.get('method', '')} {path}".strip()


_current: ContextVar[_Timing | None] = ContextVar("read_timing", default=None)
_label: ContextVar[_Label | None] = ContextVar("read_timing_label", default=None)


def label_request(scope: MutableMapping[str, Any]) -> None:
    """Étiquette les lectures d'une requête HTTP par son gabarit de route."""
    _label.set(_Label(scope=scope))


def label_as(name: str) -> None:
    """Étiquette les lectures de la tâche en cours (une primitive MCP : `mcp:<nom>`)."""
    _label.set(_Label(fixed=name))


class ReadTimingLabelMiddleware:
    """Middleware ASGI : étiquette les lectures de chaque requête HTTP par son gabarit de
    route, posé une fois pour toutes plutôt que chez chacun des appelants de
    `read_branch` (ticket b1063fe5). Ne lit ni n'écrit rien d'autre."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: MutableMapping[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") == "http":
            label_request(scope)
        await self.app(scope, receive, send)


def outcome_of(exc: BaseException) -> str:
    """Le code d'un refus nommé (`WorkdirError.code`…), sinon le nom de l'exception."""
    code = getattr(exc, "code", None)
    return code if isinstance(code, str) and code else type(exc).__name__


@asynccontextmanager
async def measured_read(function: str, **attrs: Any) -> AsyncIterator[None]:
    """Mesure une lecture de haut niveau ; rejoint la mesure en cours s'il y en a une."""
    if _current.get() is not None:
        note(**attrs)
        yield
        return
    timing = _Timing(function=function, attrs={k: v for k, v in attrs.items() if v is not None})
    token = _current.set(timing)
    outcome = "ok"
    try:
        yield
    except BaseException as exc:
        outcome = outcome_of(exc)
        raise
    finally:
        _current.reset(token)
        _emit(timing, outcome)


@contextmanager
def step(name: str) -> Iterator[None]:
    """Ajoute la durée du bloc à l'étape `name` de la lecture en cours (cumulée si
    l'étape revient) ; sans lecture mesurée, ne fait rien. Dans la même étape déjà en
    cours, ne compte rien de plus : la durée est déjà dans celle qui l'englobe."""
    timing = _current.get()
    if timing is None or name in timing.open:
        yield
        return
    timing.open.add(name)
    started = time.perf_counter()
    try:
        yield
    finally:
        timing.open.discard(name)
        timing.steps[name] = timing.steps.get(name, 0.0) + (time.perf_counter() - started)


def raw_db_read[**P, R](fn: Callable[P, Awaitable[R]]) -> Callable[P, Awaitable[R]]:
    """Décore une lecture du raw en base (ticket 558ea09f) : sa durée va dans l'étape
    `raw_db` de la lecture en cours ; hors de toute lecture mesurée, elle est une lecture
    à elle seule (fonction : son nom). Les écritures du raw (collecte, retrait) ne sont
    pas décorées ; une lecture faite pendant une écriture émet comme toute lecture
    (règle de b1063fe5 : `read_branch` d'une collecte émet déjà)."""

    @functools.wraps(fn)
    async def measured(*args: P.args, **kwargs: P.kwargs) -> R:
        async with measured_read(fn.__name__):
            with step(RAW_DB):
                return await fn(*args, **kwargs)

    return measured


@asynccontextmanager
async def locked(lock: asyncio.Lock, wait_step: str) -> AsyncIterator[None]:
    """`async with lock`, l'attente d'acquisition comptée dans l'étape `wait_step` : une
    lecture qui attend derrière une écriture (ou derrière un autre utilisateur, pour la
    copie partagée d'une branche) le montre."""
    with step(wait_step):
        await lock.acquire()
    try:
        yield
    finally:
        lock.release()


def note(**attrs: Any) -> None:
    """Complète la lecture en cours (motif du worktree, taille du brouillon…) ; une
    valeur déjà notée n'est pas écrasée : la lecture englobante garde la sienne."""
    timing = _current.get()
    if timing is None:
        return
    for key, value in attrs.items():
        if value is not None:
            timing.attrs.setdefault(key, value)


def _emit(timing: _Timing, outcome: str) -> None:
    try:
        holder = _label.get()
        label = holder.resolve() if holder is not None else None
        log.info(
            EVENT,
            read_label=label or f"{UNLABELED}:{timing.function}",
            read_function=timing.function,
            outcome=outcome,
            total_ms=_ms(time.perf_counter() - timing.started),
            **{f"{name}_ms": _ms(seconds) for name, seconds in timing.steps.items()},
            **timing.attrs,
        )
    except Exception:  # la mesure ne fait jamais échouer la lecture (ticket b1063fe5)
        log.warning("read_timing_failed", read_function=timing.function, exc_info=True)


def _ms(seconds: float) -> float:
    return round(seconds * 1000, 1)


def worktree_reason(created: bool, current_stamp: str, wanted_stamp: str) -> str:
    """Pourquoi la vue a été (re)construite. Les témoins valent « <tête> <brouillon>
    <révision> » (`DraftState.stamp`) ; un témoin vide : vue purgée après inactivité,
    écriture échouée, ou `replace_objects` qui le laisse périmé exprès."""
    if created:
        return WT_CREATED
    if current_stamp == wanted_stamp:
        return WT_UP_TO_DATE
    if not current_stamp:
        return WT_MISSING_STAMP
    if current_stamp.split(" ", 1)[0] != wanted_stamp.split(" ", 1)[0]:
        return WT_HEAD_MOVED
    return WT_DRAFT_CHANGED
