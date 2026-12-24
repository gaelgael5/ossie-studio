"""Les contrats documentés, en répertoires virtuels dans l'arborescence Documentation
(ticket docflow cdebc9cc, epic « Documentation » 7609b4d5).

L'arborescence rend `contracts` : les contrats qui ont au moins un document, avec leurs
documents. Rien n'est écrit sous `documentation/` ; la documentation des contrats reste
où elle est.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from tests.raw_helpers import source_manifest, store_raw
from tests.space_fixture import ApiSpace, forge_edit, make_api_space
from tests.test_documentation_api import _as

RAW = "sources/crm/raw/docs/guides/crm.md"


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    api_space = await make_api_space(client, app, tmp_path)
    forge_edit(api_space, source_manifest("crm"))
    await store_raw(app, api_space.space_id, {RAW: "# Guide du CRM\n"})
    return api_space


async def _contract(space: ApiSpace, key: str, name: str) -> None:
    made = await space.client.post(
        f"{space.base}/contrats",
        json={"key": key, "name": name, "format": "openapi", "domain": "ventes"},
    )
    assert made.status_code == 201, made.text


async def _document(space: ApiSpace, contract: str, **body: Any) -> None:
    added = await space.client.post(f"{space.base}/contrats/{contract}/documents", json=body)
    assert added.status_code == 201, added.text


async def _tree(client: AsyncClient, space: ApiSpace) -> Any:
    answer = await client.get(f"{space.base}/documentation")
    assert answer.status_code == 200, answer.text
    return answer.json()


async def _draft(space: ApiSpace) -> list[str]:
    draft = (await space.client.get(f"{space.base}/draft")).json()
    return sorted(o["path"] for o in draft["objects"])


async def test_un_contrat_sans_document_n_apparait_pas(space: ApiSpace) -> None:
    """Critère 1 ; sans aucun contrat, la liste est vide."""
    assert (await _tree(space.client, space))["contracts"] == []
    await _contract(space, "CTR-VIDE", "Sans document")
    assert (await _tree(space.client, space))["contracts"] == []


async def test_un_document_ajoute_apparait_sans_autre_action(space: ApiSpace) -> None:
    """Critères 2 et 4 : le document ajouté au contrat est dans l'arborescence à la
    lecture suivante, avec sa nature ; aucun fichier n'est créé sous `documentation/`."""
    await _contract(space, "CTR-VIDE", "Sans document")
    await _contract(space, "CTR-COMMANDES", "Commandes")
    await _document(space, "CTR-COMMANDES", key="authentification", subject="S'authentifier")
    await _document(
        space, "CTR-COMMANDES", key="guide", subject="Guide", source="crm", path="guides/crm.md"
    )
    # Un fichier joint (Gael, 24/12/2026) : un document du contrat comme les autres, de nature
    # locale, qui donne son nom d'origine.
    joined = await space.client.post(
        f"{space.base}/contrats/CTR-COMMANDES/fichiers-joints",
        data={"document": "tarifs", "subject": "Tarifs", "version": ""},
        files={"file": ("tarifs.csv", b"titre;prix\n")},
    )
    assert joined.status_code == 201, joined.text
    tree = await _tree(space.client, space)
    assert tree["contracts"] == [
        {
            "key": "CTR-COMMANDES",
            "name": "Commandes",
            "documents": [
                {
                    "key": "authentification",
                    "subject": "S'authentifier",
                    "nature": "local",
                    "source": "",
                    "path": "",
                    "file": "",
                    "available": True,
                },
                {
                    "key": "guide",
                    "subject": "Guide",
                    "nature": "raw_copy",
                    "source": "crm",
                    "path": "guides/crm.md",
                    "file": "",
                    "available": True,
                },
                {
                    "key": "tarifs",
                    "subject": "Tarifs",
                    "nature": "local",
                    "source": "",
                    "path": "",
                    "file": "tarifs.csv",
                    "available": True,
                },
            ],
        }
    ]
    # Les vrais répertoires et documents ne changent pas : rien sous `documentation/`.
    assert (tree["directories"], tree["documents"]) == ([], [])
    assert not [path for path in await _draft(space) if path.startswith("documentation/")]
    # Le dernier document retiré, le contrat disparaît de l'arborescence.
    for key in ("authentification", "guide", "tarifs"):
        gone = await space.client.delete(f"{space.base}/contrats/CTR-COMMANDES/documents/{key}")
        assert gone.status_code == 200, gone.text
    assert (await _tree(space.client, space))["contracts"] == []


async def test_document_marque_dont_l_original_a_disparu(app: FastAPI, space: ApiSpace) -> None:
    """Un document marqué depuis raw dont la cible n'est plus là reste listé, signalé
    indisponible."""
    await _contract(space, "CTR-COMMANDES", "Commandes")
    await _document(
        space, "CTR-COMMANDES", key="guide", subject="Guide", source="crm", path="guides/crm.md"
    )
    await store_raw(app, space.space_id, {RAW: None})
    (contract,) = (await _tree(space.client, space))["contracts"]
    assert [(d["key"], d["available"]) for d in contract["documents"]] == [("guide", False)]


async def test_sans_le_droit_de_lire_les_contrats(app: FastAPI, space: ApiSpace) -> None:
    """Qui lit la Documentation sans lire l'espace Contrats ne voit pas leurs documents.
    Le contrat est publié (posé sur la forge) : chacun le lit dans sa propre vue."""
    forge_edit(
        space,
        {
            "contrats/ventes.ctr-commandes.contrat.yaml": (
                "cle: CTR-COMMANDES\nnom: Commandes\nformat: openapi\n"
                "documents:\n  - cle: authentification\n    sujet: S'authentifier\n"
            ),
            "contrats/ventes.ctr-commandes.authentification.document.md": "# S'authentifier\n",
        },
    )
    reader = await _as(app, "ana@example.org", ["spaces:read", "documentation:read"])
    both = await _as(app, "bob@example.org", ["spaces:read", "documentation:read", "contrats:read"])
    try:
        assert (await _tree(reader, space))["contracts"] == []
        assert [c["key"] for c in (await _tree(both, space))["contracts"]] == ["CTR-COMMANDES"]
    finally:
        await reader.aclose()
        await both.aclose()
