"""Une passe de validation sur une vue (enabler 6b171b74), et le travailleur qui
vide la file une passe à la fois.

Ce que fait une passe :
1. comparer le disque à l'index (`service.compare_view`) : les fichiers nouveaux ou
   changés passent `a_valider` ;
2. valider les fichiers `a_valider` : le **document seul** d'abord, réutilisé s'il est
   déjà validé pour cette empreinte et cette version des règles (`RULES_VERSION`) ;
   puis les **règles entre fichiers** sur la vue ;
3. poser l'état de chaque fichier : `valide` ou `en_erreur`, avec ses problèmes ;
4. publier sa progression au fil de l'eau (`queue.report_progress`).

Les règles : celles que chaque type de document déclare dans le registre, appliquées
par `rules.py` (ticket d7139b17) : document seul, références, règles entre fichiers.
Raw vit en base, hors de la vue (ticket 8e38a05e) : la passe charge l'état raw de
l'espace et le donne aux règles qui le lisent (assets orphelins, domaines, valeurs
des référentiels) ; un raw changé (collecte, exclusion) relance les règles entre
fichiers même si la vue n'a pas bougé.

Une passe qui échoue libère la file, marque la vue comme non validée et l'écrit dans
le journal d'audit (auteur « system ») ; la demande suivante démarre.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from pathlib import Path

import asyncpg
import structlog

from ossie_studio.app_settings.service import VALIDATION_INTERVAL_MINUTES, value_of
from ossie_studio.audit.service import UPDATED, AuditEntry, record
from ossie_studio.config import Settings
from ossie_studio.connections.service import resolve_connection_token
from ossie_studio.connections.space_connections import db_space_repo_connection
from ossie_studio.contrats.raw import db_raw_contracts, raw_scope
from ossie_studio.crypto import CryptoService
from ossie_studio.doc_index import queue, store
from ossie_studio.doc_index.rules import (
    RULES_VERSION,
    document_findings,
    problem,
    reference_findings,
    view_rules,
)
from ossie_studio.doc_index.service import blob_reader, compare_view, tree_listing
from ossie_studio.doc_index.store import EN_ERREUR, VALIDE, View, ViewKey
from ossie_studio.drafts.store import git_blob_sha
from ossie_studio.drafts.validation import Finding, raw_wanted, run_rules
from ossie_studio.forges.registry import get_strategy
from ossie_studio.sources.pending import db_pending_sources
from ossie_studio.sources.raw_reads import db_raw_state, db_raw_texts
from ossie_studio.spaces.branch_service import db_get_branch
from ossie_studio.spaces.service import db_get_space
from ossie_studio.spaces.views import DraftState, DraftViewManager, ViewContext
from ossie_studio.spaces.workdir import WorkdirManager

log = structlog.get_logger(__name__)

# Une progression publiée tous les N fichiers.
PROGRESS_EVERY = 25
# Le travailleur regarde la file toutes les N secondes quand elle est vide.
POLL_SECONDS = 2.0
# Attendre une passe (`Validation.ensure`) : on regarde la file toutes les N secondes,
# au plus WAIT_SECONDS.
POLL_WAIT_SECONDS = 0.2
WAIT_SECONDS = 300.0


class ValidationBusy(Exception):
    """La passe attendue n'a pas eu son tour à temps (position dans la file)."""

    def __init__(self, position: int) -> None:
        super().__init__(f"position {position}")
        self.position = position


class ValidationFailed(Exception):
    """La passe de la vue a échoué ; la vue n'est pas validée."""


Problem = dict[str, object]
Progress = Callable[[int, int], Awaitable[None]]


def _blocking(problems: list[Problem]) -> bool:
    return any(p.get("level") == "error" for p in problems)


# Vues dont une passe complète a tourné depuis le démarrage du processus, avec
# l'empreinte du raw de l'espace qu'elle a lu. Une passe sans fichier changé n'est
# raccourcie que pour elles, et si le raw n'a pas changé depuis : après un
# déploiement, les règles entre fichiers ont pu changer, la première passe relance
# tout ; après une collecte, un asset a pu devenir orphelin sans que la vue bouge.
_FULL_PASS_DONE: dict[ViewKey, str] = {}


async def _unchanged(
    conn: asyncpg.Connection,
    key: ViewKey,
    touched: int,
    trigger: str | None = None,
    raw_fingerprint: str = "",
) -> PassResult | None:
    """Le résultat inchangé de la vue si rien n'est à revalider ; sinon None."""
    if touched or _FULL_PASS_DONE.get(key) != raw_fingerprint:
        return None
    view = await store.db_ensure_view(conn, key)
    files = await store.db_view_files(conn, view.id)
    if any(row.status == store.A_VALIDER for row in files.values()):
        return None
    await store.db_mark_validated(conn, view.id, trigger)
    errors = sum(row.status == EN_ERREUR for row in files.values())
    return PassResult(key, len(files), 0, errors)


@dataclass(frozen=True)
class PassResult:
    key: ViewKey
    files: int
    validated: int
    errors: int


async def validate_view(
    conn: asyncpg.Connection,
    view: View,
    root: Path,
    findings: list[Finding],
    progress: Progress,
    trigger: str | None = None,
) -> PassResult:
    """Étapes 2 et 3 d'une passe, une fois la vue comparée au disque : `root` est la
    vue sur disque, `findings` ce que les règles entre fichiers y ont trouvé, `trigger`
    ce qui a demandé la passe."""
    files = await store.db_view_files(conn, view.id)
    todo = sorted(p for p, row in files.items() if row.status == store.A_VALIDER)
    results = await store.db_document_results(conn, (row.content_id for row in files.values()))
    total = len(todo)
    await progress(0, total)
    for done, path in enumerate(todo, start=1):
        row = files[path]
        cached = results.get(row.content_id)
        if cached is None or cached[1] != RULES_VERSION:
            file = root / path
            data = file.read_bytes() if file.is_file() else b""
            if git_blob_sha(data) == row.blob:
                problems = [
                    problem(f, path, row.documents)
                    for f in document_findings(path, data, row.documents)
                ]
                await store.db_set_document_result(conn, row.content_id, problems, RULES_VERSION)
                results[row.content_id] = (problems, RULES_VERSION)
        if done % PROGRESS_EVERY == 0 or done == total:
            await progress(done, total)
    by_path: dict[str, list[Problem]] = {}
    for finding in [*findings, *reference_findings(files)]:
        row_or_none = files.get(finding.path)
        documents = row_or_none.documents if row_or_none is not None else []
        by_path.setdefault(finding.path, []).append(problem(finding, finding.path, documents))
    statuses: dict[str, tuple[str, list[Problem]]] = {}
    errors = 0
    for path, row in files.items():
        problems = [*results.get(row.content_id, ([], None))[0], *by_path.get(path, [])]
        blocking = _blocking(problems)
        errors += blocking
        statuses[path] = (EN_ERREUR if blocking else VALIDE, problems)
    # La transaction ne couvre que le verdict, pas la boucle (ticket ef5af30c) : la passe
    # tourne sur la connexion qui écrit sa progression ; une transaction autour de la
    # boucle cacherait ce signe de vie, et `recover` (300 s, sans le verrou de passe)
    # reprendrait une passe vivante. Les résultats du document seul écrits avant un échec
    # restent : ils valent pour leur empreinte et leur version des règles.
    async with conn.transaction():
        await store.db_set_statuses(conn, view.id, statuses)
        await store.db_mark_validated(conn, view.id, trigger)
    return PassResult(view.key, len(files), total, errors)


# La connexion qui tient le verrou de passe (`run_next`), le temps de la passe : la
# progression s'y écrit plutôt que sur une connexion de plus, prise au pool pendant que
# la passe en tient déjà deux (ticket 649c96a5 ; avec quatre connexions, deux « Publier »
# simultanés s'y figeaient, test du ticket 91befa23).
_PASS_CONN: ContextVar[asyncpg.Connection | None] = ContextVar("validation_pass_conn", default=None)


@dataclass
class Validation:
    """De quoi faire une passe : la base, les accès aux dépôts, les vues."""

    pool: asyncpg.Pool
    crypto: CryptoService
    workdirs: WorkdirManager
    views: DraftViewManager
    settings: Settings

    @asynccontextmanager
    async def _db(self) -> AsyncIterator[asyncpg.Connection]:
        """Pendant une passe, la connexion qui tient son verrou ; hors passe, une du pool.

        Ticket ef5af30c : la passe ne prend plus rien au pool. Faite pour une requête qui
        attend (`ensure`), elle tourne sur la connexion de cette requête ; chaque prise de
        plus, avec autant de requêtes que de connexions, finissait en `database_busy`."""
        held = _PASS_CONN.get()
        if held is not None:
            yield held
            return
        async with self.pool.acquire() as conn:
            yield conn

    async def _access(self, key: ViewKey) -> tuple[str, str, str, str | None]:
        """(branche, dépôt, identifiant, jeton) de la vue."""
        async with self._db() as conn:
            space = await db_get_space(conn, key.space_id)
            branch = await db_get_branch(conn, key.branch_id)
            if space is None or branch is None or branch.space_id != key.space_id:
                raise LookupError("espace ou branche introuvable")
            connection = await db_space_repo_connection(conn, space)
            if connection is None:
                raise LookupError("connexion de l'espace introuvable")
            token = (await resolve_connection_token(conn, self.crypto, connection)).reveal()
        return branch.git_ref, space.repo_url, get_strategy(connection.forge).git_username(), token

    async def run(self, request: queue.Request) -> PassResult:
        """La passe d'une demande (sans toucher à la file)."""
        key = request.key
        slug, repo_url, username, token = await self._access(key)

        async def progress(done: int, total: int) -> None:
            held = _PASS_CONN.get()
            if held is not None:
                await queue.report_progress(held, request.id, done, total)
                return
            async with self.pool.acquire() as conn:
                await queue.report_progress(conn, request.id, done, total)

        async def validate(
            root: Path, env: dict[str, str], head: str, overrides: dict[str, bytes | None]
        ) -> PassResult:
            listing = await tree_listing(root, env, head)
            known: dict[str, bytes] = {}
            for path, content in overrides.items():
                if content is None:
                    listing.pop(path, None)
                else:
                    known[git_blob_sha(content)] = content
                    listing[path] = git_blob_sha(content)
            async with self._db() as conn:
                comparison = await compare_view(
                    conn, key, head, listing, blob_reader(root, env), known
                )
                # Les sources en attente de publication pour cette vue (ticket 15183a72) :
                # les règles ne les disent ni disparues ni orphelines.
                pending = await db_pending_sources(conn, key.space_id, key.branch_id, key.user_id)
                raw = replace(await db_raw_state(conn, key.space_id), pending=pending)
                fingerprint = raw.fingerprint()
                unchanged = await _unchanged(
                    conn, key, comparison.touched, request.trigger, fingerprint
                )
                # Les contrats marqués depuis raw (relations Flux) se lisent en base
                # (ticket fe9b62bd) : les règles les trouvent dans la portée.
                contracts_raw = (await db_raw_contracts(conn, key.space_id)).with_pending(pending)
            if unchanged is not None:
                # Rien n'a bougé depuis la dernière passe complète de ce processus :
                # les règles rendraient le même verdict. Sans ce raccourci, une passe
                # « pour rien » relisait toute la vue (6 s pour 2 700 fichiers) en
                # tenant le verrou de la vue, et les pages attendaient (bug c6a4ab74).
                return unchanged
            rules = view_rules()
            # Le contenu des seuls fichiers raw que les règles liront (ticket 8e38a05e).
            wanted = await asyncio.to_thread(raw_wanted, root, rules)
            if wanted:
                async with self._db() as conn:
                    raw = replace(raw, texts=await db_raw_texts(conn, key.space_id, wanted))
            with raw_scope(contracts_raw):  # `to_thread` copie le contexte : le fil la voit
                findings = await asyncio.to_thread(run_rules, root, rules, raw)
            async with self._db() as conn:
                view = await store.db_ensure_view(conn, key)
                result = await validate_view(conn, view, root, findings, progress, request.trigger)
            _FULL_PASS_DONE[key] = fingerprint
            return result

        if key.user_id is None:
            async with self.workdirs.read_copy(key.space_id, slug, repo_url, username, token) as (
                root,
                env,
                head,
            ):
                return await validate(root, env, head, {})
        # Import local : le brouillon importe l'index (écriture), et la passe le brouillon.
        from ossie_studio.drafts.workdir import DraftWorkdir

        workdir = DraftWorkdir(
            self.workdirs, self.views, self.pool, key.user_id, key.branch_id, conn=_PASS_CONN.get()
        )

        async def in_view(ctx: ViewContext, state: DraftState) -> PassResult:
            overrides = {o.path: o.content for o in state.objects}
            if None in overrides.values():
                # La page Publier nomme un élément supprimé d'après la version publiée
                # (`doc_index/labels.py`) : la passe du brouillon seul ne la lisait pas, et ce
                # nom manquait tant qu'aucune autre page ne l'avait remise à jour (ticket
                # 24e04c21 : jamais comparée, ou indexée avant une livraison).
                await workdir.refresh_published(key, ctx)
            return await validate(ctx.path, ctx.env, ctx.head, overrides)

        return await workdir.run_in_view(key.space_id, slug, repo_url, username, token, in_view)

    async def run_next(self, conn: asyncpg.Connection | None = None) -> queue.Request | None:
        """Prend la prochaine demande et fait sa passe ; None si la file est vide ou
        qu'une passe tourne déjà (ici ou dans un autre processus). `conn` : la connexion
        de la requête qui attend (`ensure`), qui porte alors le verrou et toute la passe
        (ticket ef5af30c) ; sans elle (travailleur de fond), une connexion du pool."""
        if conn is not None:
            return await self._next_on(conn)
        async with self.pool.acquire() as taken:
            return await self._next_on(taken)

    async def _next_on(self, conn: asyncpg.Connection) -> queue.Request | None:
        # Ticket 649c96a5 : la passe tient le verrou de passe sur cette connexion de bout
        # en bout. Une ligne « en cours » sans ce verrou tenu est celle d'un processus
        # arrêté : elle est reprise tout de suite, sans attendre que son signe de vie
        # vieillisse (300 s) ni le tic périodique. Le verrou plutôt qu'une reprise sans
        # seuil au démarrage : celle-ci reprendrait la passe vivante d'un autre processus.
        if not await queue.hold_pass(conn):
            return None
        try:
            request = await queue.claim_next(conn)
            if request is None and await queue.recover(conn, stale_seconds=None):
                request = await queue.claim_next(conn)
            if request is None:
                return None
            return await self._pass(conn, request)
        finally:
            await queue.release_pass(conn)

    async def _pass(self, conn: asyncpg.Connection, request: queue.Request) -> queue.Request:
        started = time.monotonic()
        held = _PASS_CONN.set(conn)
        try:
            result = await self.run(request)
            log.info(
                "validation_pass_done",
                space_id=str(request.key.space_id),
                trigger=request.trigger,
                files=result.files,
                validated=result.validated,
                errors=result.errors,
                # Durée : une passe tient le verrou de la vue (bug c6a4ab74).
                duration_ms=round((time.monotonic() - started) * 1000),
            )
        except Exception as exc:  # une passe qui échoue ne bloque jamais la file
            log.exception("validation_pass_failed", space_id=str(request.key.space_id))
            await self._failed(request, exc, conn)
        finally:
            # Sur la connexion déjà tenue, pas une nouvelle prise au pool : à l'arrêt,
            # `pool.close()` refuse toute nouvelle prise mais attend que celle-ci soit
            # rendue ; la ligne est ainsi retirée même quand la passe est annulée.
            _PASS_CONN.reset(held)
            await queue.finish(conn, request.id)
        return request

    async def _failed(
        self, request: queue.Request, exc: Exception, conn: asyncpg.Connection
    ) -> None:
        # Sur la connexion de la passe, comme `finish` (ticket ef5af30c).
        key = request.key
        view = "publiee" if key.user_id is None else str(key.user_id)
        await store.db_mark_failed(conn, key, f"{type(exc).__name__} : {exc}")
        await record(
            conn,
            None,
            AuditEntry(
                action=UPDATED,
                object_type="validation_pass",
                object_id=f"{key.branch_id}/{view}",
                object_label=f"validation {view}",
                detail={
                    "outcome": "failed",
                    "trigger": request.trigger,
                    "error": type(exc).__name__,
                },
            ),
        )

    async def ensure(
        self,
        key: ViewKey,
        trigger: str = queue.PUBLICATION_PAGE,
        wait: float = WAIT_SECONDS,
        conn: asyncpg.Connection | None = None,
    ) -> None:
        """Une passe à jour sur la vue `key`, avant d'en lire le journal (page de
        publication, agent, conditions de publication). La demande passe par la file :
        une seule passe à la fois ; en attendant son tour, on fait celles qui
        précèdent (le travailleur de fond fait de même). Lève ValidationFailed si la
        passe de la vue échoue, ValidationBusy si l'attente dépasse `wait` secondes.

        `conn` : la connexion que tient déjà la requête. L'attente et les passes faites
        en attendant n'en prennent alors aucune autre (ticket ef5af30c)."""
        if conn is None:
            async with self.pool.acquire() as taken:
                return await self._ensure_on(taken, key, trigger, wait)
        # Interdit par le ticket ef5af30c : la passe dans la transaction de la requête.
        # Elle est longue et tiendrait ses verrous ; la demande, la progression et le
        # verdict, invisibles jusqu'à la fin de la transaction, feraient croire la passe
        # morte aux autres processus.
        if conn.is_in_transaction():
            raise RuntimeError("une passe de validation ne s'attend pas dans une transaction")
        return await self._ensure_on(conn, key, trigger, wait)

    async def _ensure_on(
        self, conn: asyncpg.Connection, key: ViewKey, trigger: str, wait: float
    ) -> None:
        await queue.request_pass(conn, key, trigger)
        deadline = time.monotonic() + wait
        while True:
            state = await queue.queue_state(conn)
            if state.position(key) is None:
                break
            if await self.run_next(conn) is None:
                if time.monotonic() > deadline:
                    raise ValidationBusy(state.position(key) or 0)
                await asyncio.sleep(POLL_WAIT_SECONDS)
        summary = await store.db_view_summary(conn, key)
        if summary is None or summary.validation_error:
            raise ValidationFailed(summary.validation_error if summary else "")

    async def request_periodic(self) -> int:
        """Demande une passe pour chaque vue qui a des fichiers à valider ; rend le
        nombre de demandes ajoutées."""
        async with self.pool.acquire() as conn:
            added = 0
            for key in await queue.views_to_validate(conn):
                added += await queue.request_pass(conn, key, queue.PERIODIC)
        return added

    async def interval_seconds(self) -> float:
        async with self.pool.acquire() as conn:
            minutes = await value_of(conn, self.settings, VALIDATION_INTERVAL_MINUTES)
        return float(minutes) * 60

    async def recover_stopped(self) -> int:
        """Remet en attente la passe laissée « en cours » par un processus arrêté ; 0 si
        une passe tourne (son processus tient le verrou de passe). Rend leur nombre."""
        async with self.pool.acquire() as conn:
            if not await queue.hold_pass(conn):
                return 0
            try:
                return await queue.recover(conn, stale_seconds=None)
            finally:
                await queue.release_pass(conn)

    async def forever(self) -> None:
        """Le travailleur : une passe à la fois, et toutes les N minutes une demande
        pour les vues qui ont des fichiers à valider."""
        try:
            recovered = await self.recover_stopped()
            if recovered:
                log.info("validation_passes_recovered", count=recovered)
        except Exception:
            # Critère 5 du ticket 649c96a5 : une base injoignable au démarrage ne tue pas
            # le travailleur ; la reprise se refait à chaque `run_next` de toute façon.
            log.exception("validation_recover_failed")
        last_periodic = time.monotonic()
        while True:
            try:
                if time.monotonic() - last_periodic >= await self.interval_seconds():
                    last_periodic = time.monotonic()
                    await self.request_periodic()
                    async with self.pool.acquire() as conn:
                        await queue.recover(conn)
                if await self.run_next() is not None:
                    continue
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("validation_worker_error")
                # Une erreur levée pendant l'annulation (un `finally` qui échoue) remplace
                # le CancelledError : avalée ici, le travailleur bouclait sans fin à
                # l'arrêt au lieu de s'arrêter (ticket 649c96a5).
                task = asyncio.current_task()
                if task is not None and task.cancelling():
                    raise
            await asyncio.sleep(POLL_SECONDS)


def view_key(space_id: uuid.UUID, branch_id: uuid.UUID, user_id: uuid.UUID | None) -> ViewKey:
    return ViewKey(space_id, branch_id, user_id)
