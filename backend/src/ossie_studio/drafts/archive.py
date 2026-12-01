"""Sauvegarde du brouillon personnel en archive zip (bouton de la page Publier).

L'archive ne contient que le brouillon, jamais le reste de la branche :

- `brouillon.json` : l'espace, la branche, le commit de base, la révision, la date
  de sauvegarde et la liste des objets (chemin, état, empreinte de base) ;
- `fichiers/<chemin>` : le contenu de chaque objet créé ou modifié, tel quel.

Un objet supprimé par le brouillon n'a pas de fichier : il n'est que dans le
manifeste (état `deleted`). Le manifeste suffit ainsi à rejouer le brouillon plus
tard, suppressions comprises.
"""

from __future__ import annotations

import asyncio
import json
import zipfile
from datetime import UTC, datetime
from typing import IO

import asyncpg

from ossie_studio.drafts.store import Draft, DraftObject
from ossie_studio.models import GitSpace, SpaceBranch

ARCHIVE_FORMAT = 1
MANIFEST_NAME = "brouillon.json"
FILES_DIR = "fichiers"


def archive_filename(space: GitSpace, branch: SpaceBranch, at: datetime) -> str:
    """`brouillon-<espace>-<branche>-<AAAAMMJJ-HHMMSS>.zip` (heure UTC)."""
    space_part = space.slug or str(space.id)
    return f"brouillon-{space_part}-{branch.slug}-{at.strftime('%Y%m%d-%H%M%S')}.zip"


def _manifest(
    draft: Draft,
    space: GitSpace,
    branch: SpaceBranch,
    at: datetime,
    objects: list[dict[str, str | None]],
) -> bytes:
    body = {
        "format": ARCHIVE_FORMAT,
        "saved_at": at.isoformat(),
        "space": {"id": str(space.id), "name": space.name, "slug": space.slug},
        "branch": {
            "id": str(branch.id),
            "label": branch.label,
            "slug": branch.slug,
            "git_ref": branch.git_ref,
        },
        "base_commit": draft.base_commit,
        "revision": draft.revision,
        "updated_at": draft.updated_at.isoformat(),
        "files_dir": FILES_DIR,
        "objects": objects,
    }
    return json.dumps(body, ensure_ascii=False, indent=2).encode("utf-8")


def _write_object(archive: zipfile.ZipFile, obj: DraftObject) -> None:
    if obj.content is not None:
        archive.writestr(f"{FILES_DIR}/{obj.path}", obj.content)


async def write_draft_archive(
    conn: asyncpg.Connection,
    draft: Draft,
    space: GitSpace,
    branch: SpaceBranch,
    out: IO[bytes],
    *,
    at: datetime | None = None,
) -> int:
    """Écrit l'archive du brouillon dans `out` ; rend le nombre d'objets.

    Les objets sont lus un à un (curseur) : un brouillon issu d'une collecte peut
    compter des milliers de fichiers, jamais tous chargés en mémoire. La
    compression tourne hors de la boucle d'événements.
    """
    at = at or datetime.now(UTC)
    objects: list[dict[str, str | None]] = []
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        async with conn.transaction():
            cursor = conn.cursor(
                "SELECT path, base_blob, content FROM draft_objects "
                "WHERE draft_id = $1 ORDER BY path",
                draft.id,
                prefetch=16,
            )
            async for row in cursor:
                obj = DraftObject(
                    path=row["path"],
                    base_blob=row["base_blob"],
                    content=bytes(row["content"]) if row["content"] is not None else None,
                )
                await asyncio.to_thread(_write_object, archive, obj)
                objects.append({"path": obj.path, "state": obj.state, "base_blob": obj.base_blob})
        archive.writestr(MANIFEST_NAME, _manifest(draft, space, branch, at, objects))
    return len(objects)
