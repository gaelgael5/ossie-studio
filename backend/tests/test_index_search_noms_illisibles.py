"""Ticket D6, cas 3 : un fichier poussé dans le dépôt sous un nom qui n'est pas de
l'UTF-8 faisait échouer la comparaison de la vue avec le disque, donc Validation, Publier
et la recherche de tout l'espace. La vue se compare ; le fichier est nommé par un
constat qui ne bloque pas."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from ossie_studio.db.text import REPLACEMENT as R
from ossie_studio.doc_index.service import storable_listing
from tests.space_fixture import ApiSpace, forge_edit, make_api_space, run_passes, set_credential

_ILLISIBLE = b"notes/caf\xe9.md".decode("utf-8", "surrogateescape")


@pytest.fixture
async def sp(client: AsyncClient, app: FastAPI, tmp_path: Path) -> ApiSpace:
    return await make_api_space(client, app, tmp_path)


async def _journal(app: FastAPI, sp: ApiSpace) -> dict[str, Any]:
    r = await sp.client.post(f"{sp.base}/draft/validation/passes")
    assert r.status_code == 200, r.text
    await run_passes(app)
    log = await sp.client.get(f"{sp.base}/draft/validation")
    assert log.status_code == 200, log.text
    body: dict[str, Any] = log.json()
    return body


async def test_un_nom_illisible_ne_bloque_plus_la_validation(app: FastAPI, sp: ApiSpace) -> None:
    forge_edit(sp, {_ILLISIBLE: "# Notes\n", "notes/ok.md": "# Ok\n"})
    await set_credential(app, sp)
    for _ in range(2):  # rejeu : le même journal
        body = await _journal(app, sp)
        assert body["blocking"] == 0
        assert [
            (e["path"], e["message_code"], e["args"], e["blocking"]) for e in body["entries"]
        ] == [(f"notes/caf{R}.md", "file_name_unreadable", {"name": "notes/caf\\xe9.md"}, False)]

    # Renommé dans le dépôt : plus aucun constat.
    forge_edit(sp, {_ILLISIBLE: None, "notes/café.md": "# Notes\n"})
    body = await _journal(app, sp)
    assert body["entries"] == []


def test_le_listing_garde_un_seul_nom_affichable() -> None:
    other = b"notes/caf\xe8.md".decode("utf-8", "surrogateescape")
    listing = {_ILLISIBLE: "b1", other: "b2", "notes/ok.md": "b3", "docs/été 😀.md": "b4"}
    assert storable_listing(listing) == {
        "notes/ok.md": "b3",
        "docs/été 😀.md": "b4",
        f"notes/caf{R}.md": "b2",  # le premier des noms d'origine, dans l'ordre
    }
    # Un vrai fichier qui porte déjà le nom affichable garde sa place.
    assert storable_listing({_ILLISIBLE: "b1", f"notes/caf{R}.md": "b9"}) == {
        f"notes/caf{R}.md": "b9"
    }
