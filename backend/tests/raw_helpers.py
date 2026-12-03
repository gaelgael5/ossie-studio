"""Raw en base dans les tests (epic « Raw hors du dépôt de travail », ticket 69c297b7) :
inscrire le raw d'une source comme le fait une collecte (`db_store_collection`), sans
passer par un dépôt de source ni écrire dans le dépôt de l'espace."""

from __future__ import annotations

import uuid
from collections.abc import Mapping

from fastapi import FastAPI

from ossie_studio.sources.raw_store import CollectionInfo, db_load_raw_files, db_store_collection
from tests.space_fixture import ApiSpace, forge_edit


def is_raw(path: str) -> bool:
    """Un chemin du dépôt sous `sources/<source>/raw/`."""
    parts = path.split("/", 3)
    return len(parts) == 4 and parts[0] == "sources" and parts[2] == "raw"


async def collect_raw(app: FastAPI, space: ApiSpace, files: Mapping[str, str | None]) -> None:
    """Une collecte de chaque source touchée : les fichiers raw donnés par leur chemin du
    dépôt (`sources/<source>/raw/<chemin>` → contenu, None pour le retirer) changent, les
    autres fichiers raw de la source restent."""
    by_source: dict[str, dict[str, str | None]] = {}
    for path, text in files.items():
        assert is_raw(path), path
        _sources, source, _raw, rel = path.split("/", 3)
        by_source.setdefault(source, {})[rel] = text
    space_id = uuid.UUID(space.space_id)
    async with app.state.pool.acquire() as conn:
        for source, changes in by_source.items():
            before = await db_load_raw_files(conn, space_id, source)
            after = dict(before)
            for rel, text in changes.items():
                if text is None:
                    after.pop(rel, None)
                else:
                    after[rel] = text
            await db_store_collection(
                conn, space_id, source, before=before, after=after, info=CollectionInfo()
            )


async def forge_and_collect(app: FastAPI, space: ApiSpace, files: Mapping[str, str]) -> None:
    """Les fichiers d'un espace après une collecte, une fois raw sorti du dépôt : le raw
    en base, le reste (manifestes, assets…) sur la forge."""
    rest = {p: t for p, t in files.items() if not is_raw(p)}
    if rest:
        forge_edit(space, dict(rest))
    await collect_raw(app, space, {p: t for p, t in files.items() if is_raw(p)})


async def raw_in_repo(app: FastAPI, space: ApiSpace, source: str) -> dict[str, str]:
    """Le raw d'une source en base, par chemin du dépôt (ce que la collecte recopiait
    dans `raw/` avant la bascule)."""
    async with app.state.pool.acquire() as conn:
        found = await db_load_raw_files(conn, uuid.UUID(space.space_id), source)
    return {f"sources/{source}/raw/{rel}": text for rel, text in found.items()}
