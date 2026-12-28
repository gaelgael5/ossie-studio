"""Copie de travail **vue par un utilisateur** : la branche publiée, avec son
brouillon par-dessus. Façade aux mêmes signatures que l'ancien
`WorkdirManager.read_branch` / `commit_to_branch`, pour que les services
existants (sources, curation, collecte) n'aient rien d'autre à changer que le
type de l'objet reçu : toute écriture va désormais dans le brouillon de la
personne, jamais dans un commit."""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TypeVar

import asyncpg
import structlog

from ossie_studio.doc_index.service import (
    Comparison,
    compare_draft,
    compare_published,
    record_draft_write,
)
from ossie_studio.doc_index.store import View, ViewKey, db_get_view, db_view_outdated
from ossie_studio.drafts.migrations import DraftMigrationError, apply_write
from ossie_studio.drafts.review_store import db_renew_reviews_of
from ossie_studio.drafts.store import (
    DraftChange,
    DraftObject,
    DraftObjectTooLargeError,
    DraftPathError,
    db_get_draft,
    db_list_objects,
    db_replace_draft,
    db_set_objects,
)
from ossie_studio.errors import ApiError
from ossie_studio.read_timing import (
    DRAFT_DB,
    GIT_BLOB,
    INDEX_COMPARE,
    READ_FN,
    measured_read,
    note,
    step,
)
from ossie_studio.spaces.gitcli import read_blobs, run_git, show_blobs, tree_blobs
from ossie_studio.spaces.views import (
    DraftState,
    DraftViewManager,
    ViewContext,
    capture_changes,
)
from ossie_studio.spaces.workdir import (
    _COMMIT_PREFIX,
    _VERSION_FETCH_REFSPEC,
    _VERSION_PREFIX,
    PathCommit,
    UnpublishedCommit,
    VersionRestored,
    WorkdirError,
    WorkdirManager,
    run_to_end,
)
from ossie_studio.tree_guard import LinkedPathError, writing_under

log = structlog.get_logger(__name__)

_T = TypeVar("_T")


@dataclass(frozen=True)
class ObjectVersions:
    current_blob: str | None
    theirs: bytes | None
    base: bytes | None


async def _stale(conn: asyncpg.Connection, view: View | None, head: str) -> bool:
    """La vue de l'index est-elle à comparer de nouveau à Git (ticket 06171fd3) : jamais
    comparée, tirée d'une autre tête, ou indexée par une extraction plus ancienne ?"""
    if view is None or not view.compared or view.head != head:
        return True
    return await db_view_outdated(conn, view.id)


class DraftWorkdir:
    """Lectures et écritures d'**un** utilisateur sur **une** branche."""

    def __init__(
        self,
        manager: WorkdirManager,
        views: DraftViewManager,
        pool: asyncpg.Pool,
        user_id: uuid.UUID,
        branch_id: uuid.UUID,
        *,
        published_only: bool = False,
        conn: asyncpg.Connection | None = None,
    ) -> None:
        self._manager = manager
        self._views = views
        self._pool = pool
        self.user_id = user_id
        self.branch_id = branch_id
        # Vue « publiée » demandée par l'écran (?view=published) : les lectures
        # ignorent le brouillon. Les écritures, elles, vont toujours au brouillon.
        self.published_only = published_only
        # Connexion de la requête, réutilisée : en prendre une seconde au pool
        # pendant que la requête tient déjà la sienne épuiserait le pool sous
        # charge (interblocage). Hors requête (tests, outils), le pool sert.
        self._conn = conn

    def merged(self) -> DraftWorkdir:
        """La même personne sur la même branche, vue avec son brouillon quoi qu'ait demandé
        l'écran : ce qui va être publié (clichés à resynchroniser, ticket 417b9411)."""
        if not self.published_only:
            return self
        return DraftWorkdir(
            self._manager, self._views, self._pool, self.user_id, self.branch_id, conn=self._conn
        )

    @asynccontextmanager
    async def _db(self) -> AsyncIterator[asyncpg.Connection]:
        if self._conn is not None:
            yield self._conn
        else:
            async with self._pool.acquire() as conn:
                yield conn

    def db(self) -> AbstractAsyncContextManager[asyncpg.Connection]:
        """La connexion de la requête (une du pool hors requête), pour lire en base ce
        qui accompagne la vue : le raw de l'espace, que la curation retient et compare
        (ticket 8e38a05e). À ne pas tenir pendant une lecture ou une écriture de la vue."""
        return self._db()

    async def _state(self) -> DraftState:
        async with self._db() as conn:
            draft = await db_get_draft(conn, self.user_id, self.branch_id)
            if draft is None:
                return DraftState(draft_id=None, revision=0, objects=[])
            return DraftState(
                draft_id=draft.id,
                revision=draft.revision,
                objects=await db_list_objects(conn, draft.id),
            )

    @property
    def manager(self) -> WorkdirManager:
        return self._manager

    def draft_lock(self, space_id: uuid.UUID, slug: str) -> asyncio.Lock:
        return self._views.lock_for(space_id, slug, self.user_id)

    async def discard_view(self, space_id: uuid.UUID, slug: str) -> None:
        await self._views.discard(space_id, slug, self.user_id)

    async def view_signature(
        self, space_id: uuid.UUID, slug: str, repo_url: str, username: str, token: str | None
    ) -> tuple[str, str]:
        """(vue, signature) de ce que verrait une lecture : `published` ou
        `merged`, et une empreinte qui change dès que le contenu lu peut changer
        (tête publiée de la branche, brouillon). Bon marché : la tête vient d'un
        fetch limité dans le temps (`published_head`), le brouillon d'une ligne
        de `drafts` — sans charger ses objets ni matérialiser la vue. Sert aux
        caches dérivés (index de l'explorateur raw)."""
        head = await self._manager.published_head(space_id, slug, repo_url, username, token)
        if self.published_only:
            return "published", head
        async with self._db() as conn:
            draft = await db_get_draft(conn, self.user_id, self.branch_id)
        if draft is None:
            return "merged", f"{head}:-"
        # L'identifiant du brouillon en plus de sa révision : un brouillon publié
        # puis recréé repart à une révision déjà vue.
        return "merged", f"{head}:{draft.id}:{draft.revision}"

    async def prefix_signature(
        self,
        space_id: uuid.UUID,
        slug: str,
        repo_url: str,
        username: str,
        token: str | None,
        prefix: str,
    ) -> tuple[str, list[str]]:
        """Empreinte de ce qu'une lecture verrait sous `prefix`, et les chemins du
        brouillon sous ce préfixe (ticket 0373780f, index de la liste des référentiels).

        Plus fine que `view_signature` : celle-ci change à chaque révision du
        brouillon, donc à chaque collecte de source ou tag posé, alors que la liste
        des référentiels ne dépend que de `referentiels/`. Ici : la tête publiée
        (fetch limité dans le temps) et l'empreinte des seuls objets du brouillon
        sous le préfixe, calculée par la base (`md5`) sans rapatrier les contenus.
        Les chemins sont rendus quel que soit le mode : « non publié » se lit
        toujours sur le brouillon, même en vue publiée."""
        head = await self._manager.published_head(space_id, slug, repo_url, username, token)
        async with self._db() as conn:
            draft = await db_get_draft(conn, self.user_id, self.branch_id)
            rows = (
                []
                if draft is None
                else await conn.fetch(
                    "SELECT path, md5(content) AS digest FROM draft_objects "
                    "WHERE draft_id = $1 AND starts_with(path, $2) ORDER BY path",
                    draft.id,
                    prefix,
                )
            )
        paths = [r["path"] for r in rows]
        if self.published_only:
            return f"published:{head}", paths
        digest = hashlib.sha256(
            "\n".join(f"{r['path']} {r['digest'] or '-'}" for r in rows).encode()
        ).hexdigest()
        return f"merged:{head}:{digest}", paths

    async def read_file(
        self,
        space_id: uuid.UUID,
        slug: str,
        repo_url: str,
        username: str,
        token: str | None,
        rel_path: str,
    ) -> str | None:
        """Un fichier tel que le voit l'utilisateur, **sans matérialiser la vue** :
        sa version de brouillon s'il l'a modifié (None s'il l'a supprimé), sinon
        celle de la tête publiée, lue dans les objets git de la copie. Pour les
        lectures fréquentes d'un seul fichier (aperçu de l'explorateur raw)."""
        async with measured_read(
            "read_file",
            space_id=str(space_id),
            branch=slug,
            published_only=self.published_only,
        ):
            head = await self._manager.published_head(space_id, slug, repo_url, username, token)
            if not self.published_only:
                with step(DRAFT_DB):
                    async with self._db() as conn:
                        draft = await db_get_draft(conn, self.user_id, self.branch_id)
                        note(has_draft=draft is not None)
                        row = (
                            None
                            if draft is None
                            else await conn.fetchrow(
                                "SELECT content FROM draft_objects "
                                "WHERE draft_id = $1 AND path = $2",
                                draft.id,
                                rel_path,
                            )
                        )
                if row is not None:
                    content = row["content"]
                    # `is None`, pas un test de vérité (ticket 61e73494) : un fichier
                    # vidé dans le brouillon est vide, pas supprimé.
                    return None if content is None else bytes(content).decode("utf-8", "replace")
            with step(GIT_BLOB):
                return await self._manager.local_file_at(space_id, slug, head, rel_path)

    async def has_draft(self) -> bool:
        async with self._db() as conn:
            found = await db_get_draft(conn, self.user_id, self.branch_id) is not None
        note(has_draft=found)  # la lecture mesurée en cours le dit (ticket b1063fe5)
        return found

    async def _store(
        self, space_id: uuid.UUID, ctx: ViewContext, before: DraftState
    ) -> tuple[bool, DraftState]:
        """Capte la vue, remplace le brouillon ; rend (modifié ?, nouvel état)."""
        changes = await capture_changes(ctx)
        previous = {o.path: o.content for o in before.objects}
        current = {c.path: c.content for c in changes}
        if previous == current:
            return False, before
        try:
            async with self._db() as conn:
                draft = await db_replace_draft(
                    conn,
                    user_id=self.user_id,
                    space_id=space_id,
                    branch_id=self.branch_id,
                    head_commit=ctx.head,
                    changes=changes,
                )
                await self._index(conn, space_id, ctx, before, changes)
                await self._renew_review(conn)
                if draft is None:
                    return True, DraftState(draft_id=None, revision=0, objects=[])
                objects = await db_list_objects(conn, draft.id)
        except DraftPathError:
            raise WorkdirError("draft_path_invalid") from None
        except DraftObjectTooLargeError:
            raise WorkdirError("draft_object_too_large") from None
        return True, DraftState(draft_id=draft.id, revision=draft.revision, objects=objects)

    async def _index(
        self,
        conn: asyncpg.Connection,
        space_id: uuid.UUID,
        ctx: ViewContext,
        before: DraftState,
        changes: list[DraftChange],
    ) -> None:
        """L'index des documents (enabler 15863091) suit chaque enregistrement, par
        n'importe quel écrivain (écran, agent, import, collecte) : c'est le seul point
        où les services écrivent dans le brouillon. Les fichiers dont le contenu a
        changé prennent leur nouvelle empreinte et passent `a_valider`, comme ceux qui
        les citent. Un cache : son échec est journalisé, jamais celui de l'écriture."""
        previous = {o.path: o for o in before.objects}
        current = {c.path: c for c in changes}
        writes: dict[str, bytes | None] = {}
        reverted: list[str] = []
        for path in previous.keys() | current.keys():
            old, new = previous.get(path), current.get(path)
            if new is not None:
                if old is None or old.content != new.content:
                    writes[path] = new.content
            elif old is not None:
                reverted.append(path)
        # Retour à la version publiée : son contenu est celui de la tête, lu en UN seul
        # processus pour tous les fichiers (ticket 00e3c301). Un `git cat-file` par
        # fichier faisait 95 % de la suppression d'une source de 3 000 fichiers créée
        # dans le brouillon (15 s ; une source plus grosse dépassait le délai du proxy).
        writes.update(await show_blobs(ctx.path, ctx.env, ctx.head, sorted(reverted)))
        if not writes:
            return
        key = ViewKey(space_id, self.branch_id, self.user_id)
        overrides = {c.path: c.content for c in changes}
        try:
            async with conn.transaction():
                await record_draft_write(conn, key, ctx.head, writes, overrides)
        except Exception:  # un cache ne fait jamais échouer une écriture
            log.exception("doc_index_write_failed", space_id=str(space_id))

    async def _renew_review(self, conn: asyncpg.Connection) -> None:
        """Ticket 0e6d9c61 : une écriture dans le brouillon de la personne sur la
        branche renouvelle le bail du traitement qu'elle y tient. « Éditer » l'envoie
        corriger hors de la page Publier, dont le battement s'arrête alors ; après 10
        minutes, un autre relecteur reprenait et vidait ses corrections. L'écriture
        plutôt qu'un battement porté par l'écran : elle prouve qu'il travaille (un
        onglet oublié bat aussi) et couvre l'agent qui écrit pour lui. Jamais sur une
        lecture : les pages relisent seules, un onglet ouvert garderait le traitement
        indéfiniment."""
        try:
            # Point de sauvegarde dans `replace_objects` : un échec ici n'annule pas la
            # transaction de l'écriture.
            async with conn.transaction():
                await db_renew_reviews_of(conn, self.user_id, self.branch_id)
        except asyncpg.PostgresError:  # le bail ne fait jamais échouer l'écriture rangée
            log.exception("review_lease_renew_failed", branch_id=str(self.branch_id))

    # --- Lectures ------------------------------------------------------------

    async def compare_index(
        self,
        space_id: uuid.UUID,
        slug: str,
        repo_url: str,
        username: str,
        token: str | None,
    ) -> tuple[Comparison, Comparison]:
        """Compare à Git, dans l'index des documents (enabler 15863091), la vue publiée
        de la branche puis celle du brouillon de la personne : un fichier nouveau ou
        changé est indexé et passe `a_valider`, un fichier disparu est retiré ; ceux
        qui les citent passent `a_valider`. Rend (publiée, brouillon)."""

        async def fn(ctx: ViewContext, state: DraftState) -> tuple[Comparison, Comparison]:
            overrides = {o.path: o.content for o in state.objects}
            key = ViewKey(space_id, self.branch_id, self.user_id)
            async with self._db() as conn, conn.transaction():
                published = await compare_published(conn, key, ctx.path, ctx.env, ctx.head)
                draft = await compare_draft(conn, key, ctx.path, ctx.env, ctx.head, overrides)
            return published, draft

        return await self.run_in_view(space_id, slug, repo_url, username, token, fn)

    async def indexed_view(
        self,
        space_id: uuid.UUID,
        slug: str,
        repo_url: str,
        username: str,
        token: str | None,
    ) -> ViewKey:
        """La vue que lit la personne, dans l'index des documents, d'accord avec Git
        (ticket 06171fd3) : comparée de nouveau seulement si la tête de la branche a
        bougé depuis (ou jamais comparée). Les écritures du brouillon la tiennent à
        jour d'elles-mêmes. Sans brouillon, ou en lecture publiée : la vue publiée
        (comme `read_branch`)."""
        async with measured_read(
            "indexed_view",
            space_id=str(space_id),
            branch=slug,
            published_only=self.published_only,
        ):
            return await self._indexed_view(space_id, slug, repo_url, username, token)

    async def _indexed_view(
        self,
        space_id: uuid.UUID,
        slug: str,
        repo_url: str,
        username: str,
        token: str | None,
    ) -> ViewKey:
        published = ViewKey(space_id, self.branch_id)
        if self.published_only or not await self.has_draft():
            async with self._manager.read_copy(space_id, slug, repo_url, username, token) as (
                root,
                env,
                head,
            ):
                async with self._db() as conn:
                    with step(INDEX_COMPARE):
                        stale = await _stale(conn, await db_get_view(conn, published), head)
                        note(compared="published" if stale else "none")
                        if stale:
                            async with conn.transaction():
                                await compare_published(conn, published, root, env, head)
            return published
        note(has_draft=True)
        key = ViewKey(space_id, self.branch_id, self.user_id)

        async def fn(ctx: ViewContext, state: DraftState) -> ViewKey:
            overrides = {o.path: o.content for o in state.objects}
            async with self._db() as conn:
                with step(INDEX_COMPARE):
                    base_stale = await _stale(conn, await db_get_view(conn, published), ctx.head)
                    mine_stale = await _stale(conn, await db_get_view(conn, key), ctx.head)
                    sides = [n for n, s in (("published", base_stale), ("draft", mine_stale)) if s]
                    note(compared="+".join(sides) or "none")
                    async with conn.transaction():
                        if base_stale:
                            await compare_published(conn, key, ctx.path, ctx.env, ctx.head)
                        if mine_stale:
                            await compare_draft(conn, key, ctx.path, ctx.env, ctx.head, overrides)
            return key

        return await self.run_in_view(space_id, slug, repo_url, username, token, fn)

    async def refresh_published(self, key: ViewKey, ctx: ViewContext) -> None:
        """Met la vue publiée d'accord avec Git, seulement si elle est en retard (`_stale`)."""
        async with self._db() as conn:
            if await _stale(conn, await db_get_view(conn, key.published), ctx.head):
                async with conn.transaction():
                    await compare_published(conn, key, ctx.path, ctx.env, ctx.head)

    async def run_in_view(
        self,
        space_id: uuid.UUID,
        slug: str,
        repo_url: str,
        username: str,
        token: str | None,
        fn: Callable[[ViewContext, DraftState], Awaitable[_T]],
    ) -> _T:
        """Exécute `fn` dans la vue de la personne (branche publiée + son brouillon),
        sous le verrou de la vue, avec l'état de son brouillon. Rien n'est écrit dans
        le brouillon (une passe de validation, enabler 6b171b74)."""

        async def run(ctx: ViewContext) -> tuple[_T, None]:
            return await fn(ctx, await self._state()), None

        async with measured_read("run_in_view", space_id=str(space_id), branch=slug):
            return await self._views.run(
                space_id=space_id,
                slug=slug,
                repo_url=repo_url,
                username=username,
                token=token,
                user_id=self.user_id,
                load=self._state,
                fn=run,
            )

    async def read_branch(
        self,
        space_id: uuid.UUID,
        slug: str,
        repo_url: str,
        username: str,
        token: str | None,
        read_fn: Callable[[Path], _T],
        *,
        published: bool = False,
        offload: bool = False,
    ) -> _T:
        """Lit la branche telle que la voit l'utilisateur (avec son brouillon),
        ou telle qu'elle est publiée (`published=True`, ou pas de brouillon).
        `offload` : `read_fn` tourne dans un fil, sous le verrou de la vue — pour une
        lecture lourde (espace Contrats, ticket cec00d29) ; les autres modules lisent
        toujours dans la boucle (changement transversal laissé à Gael)."""
        async with measured_read(
            "read_branch",
            space_id=str(space_id),
            branch=slug,
            published_only=published or self.published_only,
        ):
            if published or self.published_only or not await self.has_draft():
                return await self._manager.read_branch(
                    space_id, slug, repo_url, username, token, read_fn, offload=offload
                )
            note(has_draft=True)

            async def fn(ctx: ViewContext) -> tuple[_T, DraftState | None]:
                with step(READ_FN):
                    if offload:
                        return await run_to_end(read_fn, ctx.path), None
                    return read_fn(ctx.path), None

            return await self._views.run(
                space_id=space_id,
                slug=slug,
                repo_url=repo_url,
                username=username,
                token=token,
                user_id=self.user_id,
                load=self._state,
                fn=fn,
            )

    async def review_inputs(
        self,
        space_id: uuid.UUID,
        slug: str,
        repo_url: str,
        username: str,
        token: str | None,
        tree_fn: Callable[[Path], _T],
    ) -> tuple[str, _T]:
        """Voir `_review_inputs` ; lecture mesurée (ticket b1063fe5)."""
        async with measured_read(
            "review_inputs",
            space_id=str(space_id),
            branch=slug,
            published_only=self.published_only,
        ):
            return await self._review_inputs(space_id, slug, repo_url, username, token, tree_fn)

    async def _review_inputs(
        self,
        space_id: uuid.UUID,
        slug: str,
        repo_url: str,
        username: str,
        token: str | None,
        tree_fn: Callable[[Path], _T],
    ) -> tuple[str, _T]:
        """Entrées d'une revue (ticket docflow aad1d3c6) : la tête publiée et ce que
        `tree_fn` lit dans ma vue (assets, règles de tri), pris sur une seule copie
        cohérente. Le brut de la revue vient de la base (ticket 8e38a05e) : plus rien
        à relire sous `raw/` de la branche publiée (ticket 1e5b3664)."""
        if self.published_only or not await self.has_draft():
            return await self._manager.review_inputs(
                space_id, slug, repo_url, username, token, tree_fn
            )

        async def fn(ctx: ViewContext) -> tuple[tuple[str, _T], None]:
            with step(READ_FN):
                return (ctx.head, tree_fn(ctx.path)), None

        return await self._views.run(
            space_id=space_id,
            slug=slug,
            repo_url=repo_url,
            username=username,
            token=token,
            user_id=self.user_id,
            load=self._state,
            fn=fn,
        )

    async def published_blobs(
        self,
        space_id: uuid.UUID,
        slug: str,
        repo_url: str,
        username: str,
        token: str | None,
        paths: list[str],
    ) -> dict[str, str]:
        """Blob actuel de chaque chemin à la tête publiée (absent = n'y existe pas)."""
        if not paths:
            return {}
        async with self._manager.read_copy(space_id, slug, repo_url, username, token) as (
            copy,
            env,
            _head,
        ):
            # Par lots bornés (ticket b74745bf) : un brouillon très volumineux dépassait
            # la limite des arguments d'un seul processus.
            return await tree_blobs(copy, env, "HEAD", paths)

    async def object_versions(
        self,
        space_id: uuid.UUID,
        slug: str,
        repo_url: str,
        username: str,
        token: str | None,
        objects: list[DraftObject],
    ) -> dict[str, ObjectVersions]:
        """Pour chaque objet du brouillon : blob et contenu actuels côté publié,
        et contenu de sa version de base (lus dans la copie de lecture)."""
        out: dict[str, ObjectVersions] = {}
        if not objects:
            return out
        async with self._manager.read_copy(space_id, slug, repo_url, username, token) as (
            copy,
            env,
            _head,
        ):
            # Par lots bornés (ticket b74745bf), comme `published_blobs`.
            current = await tree_blobs(copy, env, "HEAD", [o.path for o in objects])
            # Ticket e8ad7ffa : tous les contenus en une lecture groupée, au lieu de deux
            # processus par objet tenus sous le verrou de la copie, partagé par la branche.
            wanted = [*current.values(), *(o.base_blob for o in objects if o.base_blob)]
            contents = await read_blobs(copy, env, wanted)
            for obj in objects:
                blob = current.get(obj.path)
                out[obj.path] = ObjectVersions(
                    current_blob=blob,
                    theirs=contents.get(blob) if blob else None,
                    base=contents.get(obj.base_blob) if obj.base_blob else None,
                )
        return out

    async def file_history(
        self,
        space_id: uuid.UUID,
        slug: str,
        repo_url: str,
        username: str,
        token: str | None,
        rel_path: str | list[str],
        limit: int = 50,
    ) -> list[UnpublishedCommit]:
        # L'historique est celui du travail publié : un brouillon n'a pas d'histoire.
        return await self._manager.file_history(
            space_id, slug, repo_url, username, token, rel_path, limit
        )

    async def path_log(
        self,
        space_id: uuid.UUID,
        slug: str,
        repo_url: str,
        username: str,
        token: str | None,
        rel_path: str,
        limit: int = 200,
    ) -> list[PathCommit]:
        # Historique publié : un brouillon n'a pas d'histoire.
        return await self._manager.path_log(
            space_id, slug, repo_url, username, token, rel_path, limit
        )

    async def file_at(
        self,
        space_id: uuid.UUID,
        slug: str,
        repo_url: str,
        username: str,
        token: str | None,
        sha: str,
        rel_path: str,
    ) -> str | None:
        return await self._manager.file_at(space_id, slug, repo_url, username, token, sha, rel_path)

    # --- Écritures : toujours dans le brouillon ---------------------------------

    async def commit_to_branch(
        self,
        space_id: uuid.UUID,
        slug: str,
        repo_url: str,
        username: str,
        token: str | None,
        author_name: str,
        author_email: str,
        message: str,
        write_fn: Callable[[Path], None],
        *,
        expect_head: str | None = None,
        offload: bool = False,
    ) -> str | None:
        """Applique `write_fn` dans la vue de l'utilisateur et range le résultat
        dans son brouillon. Rend un repère de révision (`draft:<n>`) si le
        brouillon a changé, None sinon (jamais de « commit vide »). Aucun commit,
        aucun push. `expect_head` : tête publiée attendue (revue) ; si elle a
        bougé, refus `review_stale` avant d'écrire. `offload` : `write_fn` tourne dans
        un fil (voir `read_branch`)."""

        async def fn(ctx: ViewContext) -> tuple[str | None, DraftState | None]:
            if expect_head is not None and ctx.head != expect_head:
                raise WorkdirError("review_stale")
            before = await self._state()
            # Encadrée par les migrations de format (`drafts/migrations.py`).
            try:
                with writing_under(ctx.path):
                    if offload:
                        # Dans un fil mais toujours sous le verrou de la vue : `fn` est
                        # attendue par `self._views.run`, qui le tient jusqu'au retour
                        # (ticket cec00d29). Le fil hérite du contexte, donc de la garde
                        # `writing_under` contre les liens symboliques (ticket 280c9dc9).
                        await run_to_end(apply_write, ctx.path, write_fn)
                    else:
                        apply_write(ctx.path, write_fn)
            except (LinkedPathError, NotADirectoryError, IsADirectoryError, FileExistsError):
                # Un écrivain a refusé un lien symbolique du dépôt (tickets 280c9dc9,
                # 15e80eea) : refus nommé, comme un chemin de brouillon invalide, plutôt
                # qu'une OSError qui finirait en erreur 500. De même quand un fichier
                # occupe la place d'un dossier du chemin (ou l'inverse) : depuis
                # `core.symlinks=false` (décision de Gael, ticket 15e80eea), un lien vers un
                # dossier poussé sur la forge est extrait en fichier texte.
                raise WorkdirError("draft_path_invalid") from None
            except DraftMigrationError as exc:
                # Décision de Gael (ticket 29dcd999) : refus nommé qui désigne le fichier,
                # rendu par le gestionnaire global d'`ApiError` sur toute route d'écriture
                # (pas une `WorkdirError` : chaque route la traduit à sa façon, sans ses
                # arguments, et le fichier ne serait pas nommé). Rien n'est rangé : la vue
                # sera reconstruite (`DraftViewManager.run`).
                log.warning("draft_migration_failed", path=exc.path, detail=exc.detail)
                raise ApiError(
                    "draft_migration_failed", status_code=409, path=exc.path, detail=exc.detail
                ) from None
            changed, state = await self._store(space_id, ctx, before)
            log.info(
                "draft_write",
                space_id=str(space_id),
                slug=slug,
                changed=changed,
                intent=message[:80],
            )
            return (f"draft:{state.revision}" if changed else None), state

        return await self._views.run(
            space_id=space_id,
            slug=slug,
            repo_url=repo_url,
            username=username,
            token=token,
            user_id=self.user_id,
            load=self._state,
            fn=fn,
        )

    async def replace_objects(
        self,
        space_id: uuid.UUID,
        slug: str,
        repo_url: str,
        username: str,
        token: str | None,
        plan: Callable[
            [ViewContext, DraftState, asyncpg.Connection],
            Awaitable[tuple[_T, list[DraftObject] | None]],
        ],
    ) -> _T:
        """Remplace d'un bloc les objets du brouillon, **empreintes de base comprises**,
        par ce que rend `plan` (None : rien ne change) : mise de côté, rappel,
        publication fusionnée ou refusée (ticket e1825225). Sous le verrou de la vue et
        dans une transaction que `plan` partage pour ses propres écritures ; l'index des
        documents suit, comme pour toute écriture du brouillon."""

        async def fn(ctx: ViewContext) -> tuple[_T, DraftState | None]:
            before = await self._state()
            async with self._db() as conn, conn.transaction():
                result, objects = await plan(ctx, before, conn)
                if objects is None:
                    return result, None
                try:
                    await db_set_objects(
                        conn,
                        user_id=self.user_id,
                        space_id=space_id,
                        branch_id=self.branch_id,
                        head_commit=ctx.head,
                        objects=objects,
                    )
                except DraftPathError:
                    raise WorkdirError("draft_path_invalid") from None
                except DraftObjectTooLargeError:
                    raise WorkdirError("draft_object_too_large") from None
                changes = [
                    DraftChange(o.path, None, o.content)
                    for o in objects
                    if o.content is not None or o.base_blob is not None
                ]
                await self._index(conn, space_id, ctx, before, changes)
                await self._renew_review(conn)
            # La vue sur le disque ne reflète pas encore le brouillon : sans nouveau
            # témoin, elle est reconstruite au prochain usage.
            return result, None

        return await self._views.run(
            space_id=space_id,
            slug=slug,
            repo_url=repo_url,
            username=username,
            token=token,
            user_id=self.user_id,
            load=self._state,
            fn=fn,
        )

    async def restore_version(
        self,
        space_id: uuid.UUID,
        slug: str,
        repo_url: str,
        username: str,
        token: str | None,
        number: int,
        author_name: str,
        author_email: str,
        accepted_lost: frozenset[str] = frozenset(),
    ) -> VersionRestored:
        """Revenir à une version = remettre son arbre **dans le brouillon** (il se
        publie ensuite comme toute modification). L'historique n'est pas réécrit.
        `accepted_lost` : les fichiers créés au brouillon dont la personne a confirmé la
        perte ; s'il en manque un, rien n'est fait (`needs_confirmation`)."""

        async def fn(ctx: ViewContext) -> tuple[VersionRestored, DraftState | None]:
            await run_git(["fetch", "-q", "origin", _VERSION_FETCH_REFSPEC], ctx.path, ctx.env)
            tag = f"{_VERSION_PREFIX}{number}"
            code, commit_out, _ = await run_git(["rev-list", "-n", "1", tag], ctx.path, ctx.env)
            if code != 0 or not commit_out.strip():
                raise WorkdirError("version_not_found")
            reach, _, _ = await run_git(
                ["merge-base", "--is-ancestor", commit_out.strip(), "HEAD"], ctx.path, ctx.env
            )
            if reach != 0:
                raise WorkdirError("version_not_found")
            _, subject, _ = await run_git(
                ["tag", "-l", "--format=%(contents:subject)", tag], ctx.path, ctx.env
            )
            label = subject.strip()
            before = await self._state()
            # Décision de Gael (ticket 35c565de) : la perte des fichiers créés au brouillon
            # est confirmée avant, comme `created_lost` à l'annulation. Lue ici, sous le
            # verrou de la vue : un fichier créé entre l'écran et ce point redemande la
            # confirmation au lieu de partir en silence. Tous les fichiers créés sont
            # listés, même ceux que la version porte au même chemin : leur contenu de
            # brouillon est remplacé (lecture prudente). Rendu sans état plutôt que levé :
            # une exception ferait reconstruire la vue pour un simple « à confirmer ».
            lost = tuple(sorted(o.path for o in before.objects if o.base_blob is None))
            if not set(lost) <= accepted_lost:
                return VersionRestored(
                    number,
                    label,
                    already_current=False,
                    created=False,
                    created_lost=lost,
                    needs_confirmation=True,
                ), None
            # Ticket 35c565de : `read-tree --reset -u` ne retire que les fichiers connus
            # de l'index. Un fichier créé par le brouillon n'y entre qu'à la première
            # écriture dans la vue : une vue reconstruite le gardait, une vue déjà écrite
            # le retirait. L'indexer d'abord donne toujours l'arbre de la version. `-f`,
            # comme la capture (ticket C4) : un fichier au chemin ignoré par le
            # `.gitignore` du dépôt serait sinon gardé, puis capté comme créé.
            await run_git(["add", "-A", "-f"], ctx.path, ctx.env)
            await run_git(["read-tree", "--reset", "-u", f"{tag}^{{tree}}"], ctx.path, ctx.env)
            changed, state = await self._store(space_id, ctx, before)
            if not changed and not state.objects:
                return VersionRestored(
                    number, label, already_current=True, created=False, created_lost=lost
                ), state
            log.info(
                "version_restored_to_draft",
                space_id=str(space_id),
                number=number,
                intent=f"{_COMMIT_PREFIX}Retour à la version {number}",
            )
            return VersionRestored(
                number, label, already_current=False, created=changed, created_lost=lost
            ), state

        return await self._views.run(
            space_id=space_id,
            slug=slug,
            repo_url=repo_url,
            username=username,
            token=token,
            user_id=self.user_id,
            load=self._state,
            fn=fn,
        )
