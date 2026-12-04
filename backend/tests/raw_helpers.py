"""Raw en base dans les tests (epic « Raw hors du dépôt de travail ») : ce qu'une collecte
inscrit en base, sans lancer de collecte.

La collecte n'écrit que dans la base (`raw_objects`), jamais sous `sources/<source>/raw/`
du dépôt de travail (ticket 1e5b3664), et tous les lecteurs du raw (Explorateur,
curation, contrats, surface MCP…) le lisent là. Un test pose donc le raw en base, et les
autres fichiers (manifeste, assets, ancres des modules, gouvernance) sur la forge, comme
après une vraie collecte.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping

from fastapi import FastAPI

from ossie_studio.parsers.contract_copies import COPY_KINDS, copy_names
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


async def store_source_raw(
    app: FastAPI, space_id: str | uuid.UUID, source: str, files: Mapping[str, str]
) -> None:
    """Une collecte d'une source : `files` (chemin relatif à `raw/` → contenu) devient
    tout son état raw en base, comme l'inscrit le service de collecte (un objet absent
    de `files` est retiré)."""
    space = uuid.UUID(str(space_id))
    async with app.state.pool.acquire() as conn:
        before = await db_load_raw_files(conn, space, source)
        await db_store_collection(
            conn, space, source, before=before, after=dict(files), info=CollectionInfo()
        )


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
    app: FastAPI | None,
    space: ApiSpace,
    edits: Mapping[str, str | None],
    ref: str = "work/principale",
) -> None:
    """Comme `forge_edit`, mais raw part en base (`store_raw`) : seuls les fichiers hors
    `raw/` vont sur la forge, comme après une collecte. `app` : celle de l'espace si
    None (`make_api_space`)."""
    app = space.app if app is None else app
    assert app is not None, "espace sans application (make_api_space)"
    _raw, other = split_raw(edits)
    if other:
        forge_edit(space, other, ref)
    await store_raw(app, space.space_id, edits)


async def forge_and_collect(app: FastAPI, space: ApiSpace, files: Mapping[str, str]) -> None:
    """`forge_collect` sur la branche de travail principale."""
    await forge_collect(app, space, files)


async def raw_in_repo(app: FastAPI, space: ApiSpace, source: str) -> dict[str, str]:
    """Le raw d'une source en base, par chemin du dépôt (ce que la collecte recopiait
    dans `raw/` avant la bascule)."""
    async with app.state.pool.acquire() as conn:
        found = await db_load_raw_files(conn, uuid.UUID(space.space_id), source)
    return {f"sources/{source}/raw/{rel}": text for rel, text in found.items()}


# --- Contrats copiés dans raw (espace Contrats, ticket fe9b62bd) ------------------------------


def source_manifest(source: str) -> dict[str, str]:
    """Le manifeste d'une source Git, seul fichier de la source dans la vue."""
    return {f"sources/{source}/manifest.yaml": f"slug: {source}\ntype: git\n"}


def raw_copies(
    files: dict[str, tuple[str, str]], versions: dict[str, str] | None = None
) -> dict[str, str]:
    """Les objets raw que la collecte écrit pour des contrats trouvés dans le dépôt
    (chemin source → (format, contenu)) : copies intégrales et index, par format, en
    chemins relatifs à raw/. `versions` : version déclarée par chemin source."""
    out: dict[str, str] = {}
    by_format: dict[str, list[dict[str, object]]] = {}
    for path, (fmt, content) in files.items():
        kind = COPY_KINDS[fmt]
        [rel] = copy_names([path], kind=kind).values()
        out[f"contracts/{rel}"] = content
        version = (versions or {}).get(path, "")
        by_format.setdefault(fmt, []).append({"path": rel, "source": path, "version": version})
    for fmt, rows in by_format.items():
        out[COPY_KINDS[fmt].index] = json.dumps({"version": 1, "contracts": rows})
    return out
