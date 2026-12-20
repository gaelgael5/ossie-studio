"""Désigner l'espace, la branche et la version qu'un agent lit ou écrit.

Trois paramètres, un sens chacun (décision de Gael, 7 décembre 2026, sur une
proposition du compagnon : les agents se trompaient en recopiant deux UUID, et
confondaient `branch` — alors la version — avec `branch_id`) :

- `space` : l'espace, par son slug (`carto-acme`) ou son identifiant, parmi ceux
  que `list_spaces` donne à l'appelant. Un espace qu'il ne voit pas est introuvable.
- `branch` : la branche Git de l'espace, par son nom (`main`). Facultatif : la
  branche de base de l'espace, la seule dans l'usage courant.
- `view` (ticket aa19569b, alors nommé `branch`) :
  - **lecture** : absent ou `published` → la version publiée (le contenu validé, celui
    de tout le monde) ; `draft` → publiée + brouillon de la personne. Ce qui vient du
    brouillon est marqué `unpublished`. Décision de Gael : pas de brouillon sans l'avoir
    demandé, pour qu'un agent ne prenne pas pour acquis ce que la personne n'a pas validé ;
  - **écriture** : toujours le brouillon de la personne ; absent ou `draft`, `published`
    est refusé ;
  - **clé d'API** : personne derrière, donc aucun brouillon ; `draft` est refusé
    (`draft_requires_person`).

Les anciens noms (`space_id`, `branch_id`, `branch='draft'`) sont refusés avec le
nouveau nom (`parameter_renamed`), plutôt que d'en garder deux pour la même chose.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal, Self, TypeVar

import asyncpg
from pydantic import BaseModel, ConfigDict, Field, PrivateAttr

from ossie_studio.api.branches import space_credentials
from ossie_studio.contrats.raw import reread
from ossie_studio.doc_index.store import ViewKey
from ossie_studio.drafts.store import db_get_draft, db_list_objects
from ossie_studio.drafts.workdir import DraftWorkdir
from ossie_studio.errors import ApiError
from ossie_studio.mcp_surface.core import PrimitiveContext, PrimitiveError
from ossie_studio.models import GitSpace, SpaceBranch, User
from ossie_studio.sources.paths import is_valid_source_slug, source_rel_dir
from ossie_studio.spaces.branch_service import db_get_branch, db_list_branches
from ossie_studio.spaces.service import list_visible_spaces
from ossie_studio.spaces.workdir import WorkdirError

_T = TypeVar("_T")

View = Literal["draft", "published"]

DRAFT = "draft"
PUBLISHED = "published"
# Valeurs de `view` acceptées, citées dans le refus.
READ_VIEWS = (PUBLISHED, DRAFT)
WRITE_VIEWS = (DRAFT,)

# Une clé d'API n'a pas de personne : en vue publiée, l'identifiant de personne
# du lecteur n'est jamais consulté (aucun brouillon n'est lu).
_NO_PERSON = uuid.UUID(int=0)

VIEW_DESCRIPTION = (
    "Version to work on. Reading: omit it (or 'published') for the published content, "
    "validated and shared by everyone; 'draft' = the published content plus the unpublished "
    "draft of the user you act for (items marked unpublished). Writing: always that user's "
    "draft (omit it or pass 'draft')."
)
SPACE_DESCRIPTION = (
    "Space, by its slug (e.g. 'carto-acme') or its id, exactly as list_spaces gives them."
)
BRANCH_DESCRIPTION = (
    "Git branch of the space, by its name as list_spaces gives it (e.g. 'main'). Omit it "
    "for the base branch of the space: the usual case."
)

# Anciens noms de paramètres (avant le 7 décembre 2026) → le nouveau.
_RENAMED = {
    "space_id": (
        "space",
        "Pass the space by its slug (or id) in 'space', exactly as list_spaces gives it.",
    ),
    "branch_id": (
        "branch",
        "Omit 'branch' for the base branch of the space, or give a branch name from list_spaces.",
    ),
}


def renamed_parameter(arguments: dict[str, Any]) -> dict[str, str] | None:
    """Le détail du refus `parameter_renamed` si `arguments` emploie un ancien nom.

    `branch` reste un nom de paramètre mais désigne désormais la branche Git : les
    valeurs `draft` et `published` sont celles de l'ancien sens, devenu `view`. Elles
    ne peuvent donc pas désigner une branche Git ; Ossie n'en crée aucune de ce nom."""
    for old, (new, hint) in _RENAMED.items():
        if old in arguments:
            return {"parameter": old, "use": new, "hint": hint}
    value = arguments.get("branch")
    if value in (DRAFT, PUBLISHED):
        return {
            "parameter": "branch",
            "value": value,
            "use": "view",
            "hint": f"The version now goes in 'view' (view='{value}'); 'branch' names a Git "
            "branch of the space, and is omitted for its base branch.",
        }
    return None


def check_view(view: str | None, *, write: bool = False) -> bool:
    """Vrai si `view` demande le brouillon ; absent, vide ou `published` → faux.
    Toute autre valeur, ou `published` pour une écriture → `view_unsupported`."""
    accepted = WRITE_VIEWS if write else READ_VIEWS
    if not view or (view == PUBLISHED and not write):
        return False
    if view not in accepted:
        detail: dict[str, Any] = {"view": view, "accepted": list(accepted)}
        if write:
            detail["hint"] = "Writes always go to the draft of the user you act for."
        raise PrimitiveError("view_unsupported", **detail)
    return True


class ViewParam(BaseModel):
    """Le paramètre `view`, déclaré par chaque primitive (test de concordance)."""

    model_config = ConfigDict(extra="forbid")
    # Texte libre plutôt qu'un Literal : une valeur inconnue doit donner le refus
    # nommé `view_unsupported`, pas un `invalid_arguments` anonyme.
    view: str | None = Field(default=None, description=VIEW_DESCRIPTION)


@dataclass(frozen=True)
class Target:
    """L'espace et la branche désignés par `space` et `branch`, une fois résolus."""

    space_id: uuid.UUID
    branch_id: uuid.UUID


class BranchArgs(ViewParam):
    space: str = Field(min_length=1, max_length=200, description=SPACE_DESCRIPTION)
    branch: str | None = Field(default=None, max_length=300, description=BRANCH_DESCRIPTION)
    # Posée par le serveur (`resolve_target`) avant d'appeler la primitive.
    _target: Target | None = PrivateAttr(default=None)

    def aimed_at(self, target: Target) -> Self:
        self._target = target
        return self

    @property
    def target(self) -> Target:
        if self._target is None:  # défaut de montage : le serveur résout avant d'appeler
            raise RuntimeError("space and branch not resolved")
        return self._target

    @property
    def space_id(self) -> uuid.UUID:
        return self.target.space_id

    @property
    def branch_id(self) -> uuid.UUID:
        return self.target.branch_id


class SourceArgs(BranchArgs):
    source: str = Field(description="Source slug (list_documents, document type 'source').")


class ObjectArgs(SourceArgs):
    path: str = Field(description="Schema file name, e.g. 'customer.schema.yaml' (from the lists).")


async def visible_spaces(conn: asyncpg.Connection, user: User | None) -> list[GitSpace]:
    """Les espaces que `list_spaces` donne : ceux que voit la personne dont les droits
    bornent l'appelant (`PrimitiveContext.rights_user` : celle pour qui l'agent agit, ou
    celle qui a émis la clé d'API, ticket M1). Sans personne : aucun."""
    if user is None:
        return []
    return await list_visible_spaces(conn, user)


async def find_space(conn: asyncpg.Connection, user: User | None, value: str) -> GitSpace:
    """L'espace désigné par son slug ou son identifiant, parmi ceux que l'appelant voit.
    Introuvable → `space_not_found`, avec les slugs valides pour se corriger."""
    wanted = value.strip()
    spaces = await visible_spaces(conn, user)
    for space in spaces:
        if wanted.lower() == space.slug.lower() or wanted.lower() == str(space.id):
            return space
    raise PrimitiveError(
        "space_not_found",
        space=value,
        spaces=[s.slug for s in spaces],
        hint="Use a space slug (or id) exactly as list_spaces gives it.",
    )


async def find_branch(conn: asyncpg.Connection, space: GitSpace, value: str | None) -> SpaceBranch:
    """La branche désignée par son nom ; absente → la branche de base de l'espace.
    Introuvable → `branch_not_found`, avec les branches de l'espace pour se corriger."""
    branches = await db_list_branches(conn, space.id)
    wanted = (value or "").strip()
    for branch in branches:
        if branch.git_ref == wanted if wanted else branch.kind == "base":
            return branch
    raise PrimitiveError(
        "branch_not_found",
        space=space.slug,
        branch=value,
        branches=[{"name": b.git_ref, "kind": b.kind} for b in branches],
        hint="Omit branch for the base branch, or give a branch name of this space exactly "
        "as list_spaces gives it.",
    )


@dataclass(frozen=True)
class BranchView:
    """Une branche ouverte pour une lecture, dans la vue choisie."""

    space: GitSpace
    branch: SpaceBranch
    username: str
    token: str | None
    workdir: DraftWorkdir
    view: View
    # Chemins (depuis la racine du dépôt) modifiés dans le brouillon lu.
    draft_paths: frozenset[str]

    async def read(self, fn: Callable[..., _T], *, offload: bool = False) -> _T:
        """`offload` : `fn` tourne dans un fil, sous le verrou de la vue — pour une lecture
        lourde (espace Contrats, tickets cec00d29 et 04b5a07f)."""

        async def run() -> _T:
            return await self.workdir.read_branch(
                self.space.id,
                self.branch.git_ref,
                self.space.repo_url,
                self.username,
                self.token,
                fn,
                offload=offload,
            )

        try:
            # Un contenu raw lu en base (espace Contrats, ticket fe9b62bd) se charge à la
            # demande : la lecture est refaite une fois s'il manquait.
            return await reread(run)
        except WorkdirError as exc:
            raise PrimitiveError(exc.code) from None

    async def indexed_view(self) -> ViewKey:
        """La vue lue, dans l'index des documents, d'accord avec Git (ticket 06171fd3)."""
        try:
            return await self.workdir.indexed_view(
                self.space.id,
                self.branch.git_ref,
                self.space.repo_url,
                self.username,
                self.token,
            )
        except WorkdirError as exc:
            raise PrimitiveError(exc.code) from None

    def unpublished(self, repo_path: str) -> bool:
        return repo_path in self.draft_paths

    def unpublished_under(self, repo_dir: str) -> int:
        prefix = repo_dir.rstrip("/") + "/"
        return sum(1 for p in self.draft_paths if p.startswith(prefix))


async def branch_of(
    ctx: PrimitiveContext, space_id: uuid.UUID, branch_id: uuid.UUID
) -> tuple[GitSpace, SpaceBranch, str, str | None]:
    """Espace, branche et identifiants git ; erreurs nommées comme dans l'IHM."""
    try:
        space, username, token = await space_credentials(ctx.conn, ctx.state.crypto, space_id)
    except ApiError as exc:
        raise PrimitiveError(exc.code) from None
    branch = await db_get_branch(ctx.conn, branch_id)
    if branch is None or branch.space_id != space_id:
        # Résolue par le serveur juste avant : seule une branche supprimée entre-temps
        # mène ici. Les branches de l'espace accompagnent le refus pour se corriger.
        branches = await db_list_branches(ctx.conn, space_id)
        raise PrimitiveError(
            "branch_not_found",
            space=space.slug,
            branches=[{"name": b.git_ref, "kind": b.kind} for b in branches],
            hint="Omit branch for the base branch, or give a branch name of this space "
            "exactly as list_spaces gives it.",
        )
    return space, branch, username, token


async def open_branch(
    ctx: PrimitiveContext, args: BranchArgs, *, write: bool = False
) -> BranchView:
    """Branche ouverte selon `args.view` ; `write` : toujours le brouillon."""
    with_draft = check_view(args.view, write=write) or write
    return await open_view(ctx, args.space_id, args.branch_id, with_draft=with_draft)


async def open_view(
    ctx: PrimitiveContext, space_id: uuid.UUID, branch_id: uuid.UUID, *, with_draft: bool
) -> BranchView:
    if with_draft and ctx.user is None:
        raise PrimitiveError("draft_requires_person")
    resolved: View = "draft" if with_draft else "published"
    space, branch, username, token = await branch_of(ctx, space_id, branch_id)
    workdir = DraftWorkdir(
        ctx.state.workdir_manager,
        ctx.state.draft_views,
        ctx.state.pool,
        ctx.user.id if ctx.user is not None else _NO_PERSON,
        branch.id,
        published_only=resolved == "published",
        conn=ctx.conn,
    )
    paths: frozenset[str] = frozenset()
    if resolved == "draft" and ctx.user is not None:
        draft = await db_get_draft(ctx.conn, ctx.user.id, branch.id)
        if draft is not None and draft.space_id == space.id:
            paths = frozenset(o.path for o in await db_list_objects(ctx.conn, draft.id))
    return BranchView(space, branch, username, token, workdir, resolved, paths)


def source_dir(slug: str) -> str:
    """Répertoire d'une source dans le dépôt ; slug invalide → erreur nommée."""
    if not is_valid_source_slug(slug):
        raise PrimitiveError("source_not_found", source=slug)
    return source_rel_dir(slug)
