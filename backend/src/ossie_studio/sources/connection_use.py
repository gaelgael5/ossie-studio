"""Ce que la connexion d'une source lit ne se choisit pas à la place de son propriétaire
(ticket 3bd09538, suite des connexions par personne du 08/12/2026).

Une source cite sa connexion par son slug, dans un manifeste que plusieurs voies
écrivent (écran, agent, sauvegarde de brouillon restaurée). Sans garde, quiconque
déclare et collecte fait lire au serveur, avec le jeton d'une connexion qu'il ne voit
pas, le dépôt ou la base de son choix.

La règle : avec une connexion qu'elle ne voit pas, une personne ne se sert que de la
**cible** déjà en place — le dépôt et la branche, ou la base et les schémas.

- à l'écriture (`source_actions.prepare_manifest`) : garder la connexion d'un autre en
  changeant la cible est refusé ; libellé, parseurs, répertoires, exclusions restent
  modifiables (une source d'un espace partagé reste modifiable, ticket 2539ed94) ;
- à la restauration d'une sauvegarde (`drafts/archive.py`) : un manifeste qui cite une
  connexion non visible n'entre au brouillon qu'avec la cible publiée ;
- à l'usage (collecte, recherches dans le dépôt, surveillance) : un manifeste non publié
  ne fait rien lire à la connexion d'un autre, quelle que soit la voie par laquelle il
  est arrivé dans le brouillon.

Ce qui est publié sur la branche fait foi, comme avant : une source publiée reste
collectable par tous, telle qu'elle est déclarée. Un manifeste poussé directement dans
le dépôt de l'espace n'est donc pas couvert ici (question ouverte du ticket : mémoriser
qui a approuvé quelle cible demanderait une table).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Mapping
from pathlib import Path

import asyncpg

from ossie_studio.connections import ownership
from ossie_studio.drafts.workdir import DraftWorkdir
from ossie_studio.models import GitSpace, User
from ossie_studio.sources.manifest import (
    DB_TYPES,
    GIT_TYPE,
    ManifestError,
    SourceManifest,
    parse_manifest,
)
from ossie_studio.sources.paths import MANIFEST_FILENAME, SOURCES_DIR, is_valid_source_slug
from ossie_studio.sources.source_error import SourceError

# Champ fautif du refus `invalid_request` : la cible d'une source dont on ne voit pas la
# connexion ne se change pas, et seule sa cible publiée se lit.
TARGET_LOCKED = "connection_target_locked"


def connection_table(source_type: str) -> str:
    """La table qui porte la connexion d'une source de ce type : forges pour Git, bases
    et orgs Salesforce pour les autres."""
    return "connections" if source_type == GIT_TYPE else "db_connections"


def source_target(manifest: SourceManifest) -> tuple[object, ...]:
    """Ce que la connexion lit pour cette source : son type et sa connexion, puis le
    dépôt et la branche (Git) ou la base et les schémas (base de données). Une org
    Salesforce est lue en entier : sa cible est sa connexion.

    Le reste du manifeste (libellé, répertoires, parseurs, exclusions, tri) choisit ce
    qu'on garde de cette cible, jamais une autre cible : il n'y figure pas."""
    params = manifest.parameters
    scope: tuple[object, ...] = ()
    if manifest.type == GIT_TYPE:
        scope = (params.get("repository"), params.get("branch"))
    elif manifest.type in DB_TYPES:
        schemas = params.get("schemas")
        # Sans schéma nommé (clé absente ou liste vide), la collecte lit tous les
        # schémas : les deux écritures sont la même cible, plus large que toute liste.
        named = tuple(sorted({str(s) for s in schemas})) if isinstance(schemas, list) else ()
        scope = (params.get("database"), named)
    # Le type fait partie de la cible : forges et bases ont chacune leur table de
    # connexions, un même slug y désigne deux connexions différentes.
    return (manifest.type, manifest.connection, *scope)


def read_manifest(root: Path, slug: str) -> SourceManifest | None:
    """Le manifeste d'une source dans une arborescence, tel que la collecte le lirait
    (`sources.service.read_sources_tree`) ; None s'il manque ou ne serait pas collecté
    (illisible, ou nommant une autre source que son répertoire)."""
    if not is_valid_source_slug(slug):
        return None
    file = root / SOURCES_DIR / slug / MANIFEST_FILENAME
    if not file.is_file():
        return None
    try:
        manifest = parse_manifest(file.read_text(encoding="utf-8"))
    except (ManifestError, UnicodeDecodeError):
        return None
    return manifest if manifest.slug == slug else None


async def published_manifests(
    workdir: DraftWorkdir,
    space_id: uuid.UUID,
    branch_slug: str,
    repo_url: str,
    username: str,
    token: str | None,
    slugs: Iterable[str],
) -> dict[str, SourceManifest | None]:
    """Le manifeste **publié** de chaque source nommée (None : pas publiée), sans le
    brouillon de la personne : c'est lui qui fait foi pour la cible d'une connexion
    qu'elle ne voit pas."""
    wanted = sorted(set(slugs))
    return await workdir.read_branch(
        space_id,
        branch_slug,
        repo_url,
        username,
        token,
        lambda root: {slug: read_manifest(root, slug) for slug in wanted},
        published=True,
    )


async def check_connection_use(
    conn: asyncpg.Connection,
    user: User,
    workdir: DraftWorkdir,
    space: GitSpace,
    branch_slug: str,
    username: str,
    token: str | None,
    manifest: SourceManifest,
) -> None:
    """Garde d'usage, à appeler AVANT de lire le jeton de la connexion du manifeste
    (collecte, recherches dans le dépôt, surveillance) : `user` voit la connexion, ou le
    manifeste a la cible publiée. Sinon refus `invalid_request` / `TARGET_LOCKED`.

    Elle est rejouée à chaque usage plutôt que confiée aux seuls contrôles d'écriture :
    un manifeste entre au brouillon par plusieurs voies, et un brouillon écrit avant ces
    contrôles existe peut-être déjà. La branche publiée n'est lue que pour une connexion
    cachée : le cas courant (sa connexion, une connexion partagée) coûte une requête.

    Une connexion absente passe : l'appelant la refuse ensuite (`connection_invalid`),
    ce qui dit la vraie raison."""
    who = await ownership.viewer(conn, user)
    table = connection_table(manifest.type)
    if not await ownership.db_hidden_slug(conn, table, manifest.connection, who):
        return
    published = await published_manifests(
        workdir, space.id, branch_slug, space.repo_url, username, token, [manifest.slug]
    )
    in_place = published[manifest.slug]
    if in_place is None or source_target(in_place) != source_target(manifest):
        raise SourceError("invalid_request", 400, fields=[TARGET_LOCKED])


async def foreign_manifests(
    conn: asyncpg.Connection,
    user: User,
    workdir: DraftWorkdir,
    space_id: uuid.UUID,
    branch_slug: str,
    repo_url: str,
    username: str,
    token: str | None,
    brought: Mapping[str, SourceManifest],
) -> list[str]:
    """Parmi des manifestes apportés dans un brouillon sans passer par l'écran (slug du
    répertoire → manifeste : une sauvegarde restaurée), les slugs de ceux que `user` n'a
    pas le droit d'apporter : leur connexion ne lui est pas visible et leur cible n'est
    pas celle qui est publiée.

    Une connexion **absente** est refusée comme une connexion cachée, à la différence de
    la garde d'usage : la réponse ne dit pas si le slug existe, et un manifeste déposé
    d'avance ne servira pas à la connexion privée créée plus tard sous ce slug."""
    who = await ownership.viewer(conn, user)
    unseen = {
        slug: manifest
        for slug, manifest in brought.items()
        if not await ownership.db_visible_slug(
            conn, connection_table(manifest.type), manifest.connection, who
        )
    }
    if not unseen:
        return []
    published = await published_manifests(
        workdir, space_id, branch_slug, repo_url, username, token, unseen
    )
    return [
        slug
        for slug, manifest in unseen.items()
        if (in_place := published[slug]) is None
        or source_target(in_place) != source_target(manifest)
    ]
