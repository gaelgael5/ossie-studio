"""Ticket 00e3c301 : supprimer une grosse source (plusieurs milliers de fichiers créés
dans le brouillon) tient en quelques secondes.

Mesure sur la machine de test, 3 000 fichiers : 15,6 s, dont 14,8 s pour relire la version publiée
de chaque fichier retiré du brouillon, un `git cat-file` par fichier (index des
documents, `DraftWorkdir._index`). Lus en un seul processus : 1,4 s. Une source plus
grosse dépassait le délai du proxy (504, « (unknown) » à l'écran)."""

from __future__ import annotations

import time
import uuid
from pathlib import Path

from fastapi import FastAPI
from httpx import AsyncClient

from tests.space_fixture import admin_workdir, make_api_space
from tests.test_raw_explorer import _manifest

FILES = 3000
# Avant la correction : 15 s sur la machine de test pour 3 000 fichiers ; après : 1,4 s.
DEADLINE_S = 8


async def test_grosse_source_supprimee_en_quelques_secondes(
    client: AsyncClient, app: FastAPI, tmp_path: Path
) -> None:
    sp = await make_api_space(client, app, tmp_path)
    workdir = await admin_workdir(app, sp)

    def write(root: Path) -> None:
        src = root / "sources" / "big"
        (src / "manifest.yaml").parent.mkdir(parents=True)
        (src / "manifest.yaml").write_text(_manifest("big"), encoding="utf-8")
        for i in range(FILES):
            file = src / "raw" / f"d{i % 30}" / f"f{i}.json"
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(f'{{"a": {i}}}', encoding="utf-8")

    await workdir.commit_to_branch(
        uuid.UUID(sp.space_id), "work/principale", sp.url, "x", None, "a", "a", "écrit", write
    )
    started = time.perf_counter()
    answer = await sp.client.delete(f"{sp.base}/sources/big")
    elapsed = time.perf_counter() - started
    assert answer.status_code == 204, answer.text
    assert elapsed < DEADLINE_S, f"{elapsed:.1f} s"
    assert (await sp.client.get(f"{sp.base}/sources")).json()["sources"] == []
    # Créée puis supprimée dans le brouillon : il n'en reste rien.
    draft = (await sp.client.get(f"{sp.base}/draft")).json()["objects"]
    assert not [o for o in draft if o["path"].startswith("sources/big/")]
    # Second essai (cas de Gael) : refus nommé, rien d'écrit.
    again = await sp.client.delete(f"{sp.base}/sources/big")
    assert (again.status_code, again.json()["error"]) == (404, "source_not_found")
