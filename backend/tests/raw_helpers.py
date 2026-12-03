"""Raw en base dans les tests (epic « Raw hors du dépôt de travail », tickets e9016242 et
69c297b7) : ce qu'une collecte inscrit en base, sans lancer de collecte.

Les lecteurs du raw (Explorateur, surface MCP…) lisent `raw_objects`, plus
`sources/<source>/raw/` du dépôt de travail : un test pose donc le raw en base, et les
autres fichiers (manifeste, assets, gouvernance) sur la forge, comme après une vraie
collecte suivie de la bascule (aucun fichier sous `raw/` dans le dépôt).
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping

from fastapi import FastAPI

from ossie_studio.sources.raw_store import CollectionInfo, db_load_raw_files, db_store_collection
from tests.space_fixture import ApiSpace, forge_edit

_INFO = CollectionInfo(branch_slug="work/principale", collected_by="test")


def is_raw(path: str) -> bool:
    """Un chemin du dépôt sous `sources/<source>/raw/`."""
    parts = path.split("/", 3)
    return len(parts) == 4 and parts[0] == "sources" and parts[2] == "raw"


def split_raw(
    edits: Mapping[str, str | None],
) -> tuple[dict[str, dict[str, str | None]], dict[str, str | None]]:
    """(raw par source : chemin sous `raw/` → contenu, autres fichiers du dépôt)."""
    raw: dict[str, dict[str, str | None]] = {}
    other: dict[str, str | None] = {}
    for path, text in edits.items():
        if is_raw(path):
            _sources, slug, _raw, rel = path.split("/", 3)
            raw.setdefault(slug, {})[rel] = text
        else:
            other[path] = text
    return raw, other


async def store_raw(
    app: FastAPI, space_id: str | uuid.UUID, edits: Mapping[str, str | None]
) -> None:
    """Inscrit en base, comme une collecte de chaque source touchée, les fichiers
    `sources/<source>/raw/<chemin>` de `edits` (contenu, ou None pour le retirer) :
    l'état d'avant est celui de la base ; les autres fichiers raw de la source y
    restent, inchangés. Les fichiers hors `raw/` sont ignorés."""
    raw, _other = split_raw(edits)
    space = uuid.UUID(str(space_id))
    async with app.state.pool.acquire() as conn:
        for slug, changes in sorted(raw.items()):
            before = await db_load_raw_files(conn, space, slug)
            after = dict(before)
            for path, text in changes.items():
                if text is None:
                    after.pop(path, None)
                else:
                    after[path] = text
            await db_store_collection(conn, space, slug, before=before, after=after, info=_INFO)


async def collect_raw(app: FastAPI, space: ApiSpace, files: Mapping[str, str | None]) -> None:
    """`store_raw` pour un espace de test : tous les chemins donnés doivent être raw."""
    for path in files:
        assert is_raw(path), path
    await store_raw(app, space.space_id, files)


async def recollect(app: FastAPI, space_id: str | uuid.UUID, slug: str) -> None:
    """Une collecte qui ne change rien : les objets de la source passent tous
    « inchangé » (plus de pastille « nouveau » / « modifié »)."""
    space = uuid.UUID(str(space_id))
    async with app.state.pool.acquire() as conn:
        files = await db_load_raw_files(conn, space, slug)
        await db_store_collection(conn, space, slug, before=files, after=files, info=_INFO)


async def forge_collect(
    app: FastAPI,
    space: ApiSpace,
    edits: Mapping[str, str | None],
    ref: str = "work/principale",
    *,
    mirror: bool = False,
) -> None:
    """Comme `forge_edit`, mais raw part en base (`store_raw`) : seuls les fichiers hors
    `raw/` vont sur la forge. `mirror` : raw aussi sur la forge, comme la collecte le
    recopie encore jusqu'à la bascule (ticket 1e5b3664), pour un test qui passe aussi
    par un lecteur pas encore passé à la base (curation…)."""
    _raw, other = split_raw(edits)
    if mirror:
        forge_edit(space, dict(edits), ref)
    elif other:
        forge_edit(space, other, ref)
    await store_raw(app, space.space_id, edits)


async def forge_edit_with_raw(
    space: ApiSpace, edits: Mapping[str, str | None], ref: str = "work/principale"
) -> None:
    """`forge_collect` avec l'application de l'espace et le raw recopié aussi sur la forge,
    comme la collecte le fait jusqu'à la bascule (ticket 1e5b3664) ; à la bascule, ce
    miroir disparaît et cette aide se confond avec `forge_collect`."""
    assert space.app is not None, "espace sans application (make_api_space)"
    await forge_collect(space.app, space, edits, ref, mirror=True)


async def forge_and_collect(app: FastAPI, space: ApiSpace, files: Mapping[str, str]) -> None:
    """`forge_collect` sur la branche de travail principale, sans recopie de raw."""
    await forge_collect(app, space, files)


async def raw_in_repo(app: FastAPI, space: ApiSpace, source: str) -> dict[str, str]:
    """Le raw d'une source en base, par chemin du dépôt (ce que la collecte recopiait
    dans `raw/` avant la bascule)."""
    async with app.state.pool.acquire() as conn:
        found = await db_load_raw_files(conn, uuid.UUID(space.space_id), source)
    return {f"sources/{source}/raw/{rel}": text for rel, text in found.items()}
