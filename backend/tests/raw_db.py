"""Raw d'un espace pour les tests de l'espace Contrats (epic « Raw hors du dépôt de
travail », ticket fe9b62bd) : ce que la collecte tient en base (`raw_objects`), sans
aucun fichier sous `sources/<source>/raw/` dans le dépôt. La vue ne porte que le
manifeste de la source."""

from __future__ import annotations

import json
import uuid

from fastapi import FastAPI

from ossie_studio.parsers.contract_copies import COPY_KINDS, copy_names
from ossie_studio.sources.raw_store import CollectionInfo, db_load_raw_files, db_store_collection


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


async def store_raw(
    app: FastAPI, space_id: str | uuid.UUID, source: str, files: dict[str, str]
) -> None:
    """Une collecte de la source : `files` (chemin relatif à raw/ → contenu) devient son
    état raw en base, comme l'inscrit le service de collecte."""
    space = uuid.UUID(str(space_id))
    async with app.state.pool.acquire() as conn:
        before = await db_load_raw_files(conn, space, source)
        await db_store_collection(
            conn, space, source, before=before, after=files, info=CollectionInfo()
        )
