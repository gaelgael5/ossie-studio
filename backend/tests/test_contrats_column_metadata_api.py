"""Métadonnées des colonnes d'un contrat de fichiers côté serveur (epic 5be349e8, ticket
f48544d8) : enregistrer une colonne enregistre ses métadonnées, la fiche les relit, un
renommage les garde ; les cibles proposées suivent les droits de la personne.

L'exemple est inventé : le contrat d'une librairie, un fichier `livres`, et dans l'espace un
auteur de la cartographie, une définition et un référentiel."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient, Response

from tests.space_fixture import ApiSpace, forge_edit, make_api_space
from tests.test_contrats_api import _as, _draft_paths

KEY = "CTR-LIVRES"
AUTHOR = {"type": "reference", "target": "objet", "ref": "auteur/AUT-01"}
TERM = {"type": "reference", "target": "definition", "ref": "isbn"}
COUNTRIES = {"type": "reference", "target": "referentiel", "ref": "pays"}
_METADATA_FILE = "contrats/librairie.ctr-livres.metadonnees.yaml"


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    sp = await make_api_space(client, app, tmp_path)
    forge_edit(
        sp,
        {
            "cartographie/types/auteur.schema.yaml": (
                "title: Auteur\nx-archimate: BusinessActor\ntype: object\n"
            ),
            "cartographie/objets/auteur/aut-01.yaml": (
                "cle: AUT-01\ntype: auteur\nnom: Auteur invité\n"
            ),
            "definitions/isbn.yaml": "cle: isbn\nterme: ISBN\ndefinition: Numéro d'un livre.\n",
            "referentiels/pays/modele.schema.yaml": "title: Pays\ntype: object\n",
        },
    )
    created = await sp.client.post(
        f"{sp.base}/contrats",
        json={
            "key": KEY,
            "name": "Échanges librairie",
            "format": "fichiers",
            "domain": "Librairie",
        },
    )
    assert created.status_code == 201, created.text
    base = f"{sp.base}/contrats/{KEY}/versions"
    assert (await sp.client.post(base, json={"name": "v1"})).status_code == 201
    made = await sp.client.put(
        f"{base}/v1/fichiers/livres", json={"name": "LIVRES", "create": True}
    )
    assert made.status_code == 200, made.text
    for name in ("Isbn", "Auteur"):
        added = await _column(sp, name)
        assert added.status_code == 200, added.text
    return sp


async def _column(
    space: ApiSpace, name: str, *, previous: str = "", metadata: list[dict[str, str]] | None = None
) -> Response:
    body: dict[str, Any] = {"column": {"name": name}, "previous": previous}
    if metadata is not None:
        body["metadata"] = metadata
    return await space.client.put(
        f"{space.base}/contrats/{KEY}/versions/v1/fichiers/livres/colonnes", json=body
    )


async def _metadata(space: ApiSpace) -> list[dict[str, Any]]:
    spec = await space.client.get(f"{space.base}/contrats/{KEY}/versions/v1/specification")
    assert spec.status_code == 200, spec.text
    found: list[dict[str, Any]] = spec.json()["metadata"]
    return found


async def test_enregistrer_la_colonne_enregistre_ses_references(space: ApiSpace) -> None:
    assert await _metadata(space) == []
    assert _METADATA_FILE not in await _draft_paths(space)
    saved = await _column(space, "Auteur", previous="Auteur", metadata=[AUTHOR, TERM, COUNTRIES])
    assert saved.status_code == 200, saved.text
    expected = [{"file": "livres", "column": "Auteur", "items": [AUTHOR, TERM, COUNTRIES]}]
    assert saved.json()["specification"]["metadata"] == expected
    assert await _metadata(space) == expected
    assert _METADATA_FILE in await _draft_paths(space)
    # Une colonne enregistrée sans `metadata` garde les siennes, et un renommage les suit.
    renamed = await _column(space, "Auteur principal", previous="Auteur")
    assert renamed.status_code == 200, renamed.text
    assert await _metadata(space) == [{**expected[0], "column": "Auteur principal"}]


async def test_reference_mal_formee_refusee_rien_n_est_ecrit(space: ApiSpace) -> None:
    refused = await _column(
        space, "Auteur", previous="Auteur",
        metadata=[{"type": "reference", "target": "objet", "ref": "AUT-01"}],
    )  # fmt: skip
    assert (refused.status_code, refused.json()["error"]) == (422, "contract_metadata_invalid")
    assert await _metadata(space) == []


async def test_cibles_proposees_selon_les_droits(app: FastAPI, space: ApiSpace) -> None:
    url = f"{space.base}/contrats/-/cibles-de-reference"
    every = await space.client.get(url)
    assert every.status_code == 200, every.text
    assert {(c["kind"], c["ref"]) for c in every.json()["choices"]} == {
        ("objet", "auteur/AUT-01"),
        ("definition", "isbn"),
        ("referentiel", "pays"),
    }
    assert every.json()["types"] == [{"slug": "auteur", "title": "Auteur"}]
    reader = await _as(app, "ana@example.org", ["spaces:read", "contrats:read", "definitions:read"])
    try:
        shown = await reader.get(url)
        assert shown.status_code == 200, shown.text
        assert shown.json()["kinds"] == ["definition"]
        assert [c["ref"] for c in shown.json()["choices"]] == ["isbn"]
    finally:
        await reader.aclose()
    outsider = await _as(app, "eli@example.org", ["spaces:read"])
    try:
        assert (await outsider.get(url)).status_code == 403
    finally:
        await outsider.aclose()


async def test_fichier_retouche_illisible_le_contrat_s_ouvre(space: ApiSpace) -> None:
    forge_edit(space, {_METADATA_FILE: "colonnes: [illisible\n"})
    spec = await space.client.get(f"{space.base}/contrats/{KEY}/versions/v1/specification")
    assert spec.status_code == 200, spec.text
    assert spec.json()["metadata"] == []
    assert spec.json()["metadata_problem"]["code"] == "contract_metadata_unreadable"
    # Modifier la colonne sans toucher à ses métadonnées passe ; les modifier est refusé.
    assert (await _column(space, "Auteur", previous="Auteur")).status_code == 200
    refused = await _column(space, "Auteur", previous="Auteur", metadata=[TERM])
    assert (refused.status_code, refused.json()["error"]) == (422, "contract_metadata_unreadable")
