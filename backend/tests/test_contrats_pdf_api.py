"""Télécharger le PDF d'une version de contrat (ticket docflow 93a2df79) par l'API : en
pièce jointe pour qui lit le contrat, « Brouillon » sur chaque page quand la vue montre un
brouillon non publié, mêmes octets pour une version figée, refusé pour un contrat d'API.

L'exemple est abstrait et inventé : « Contrat de test », « Partie A », `FICHIER_A`."""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import AsyncClient, Response
from pypdf import PdfReader

from ossie_studio.contrats.pdf import RENDERERS
from tests.raw_helpers import store_source_raw
from tests.space_fixture import ApiSpace, forge_edit, make_api_space
from tests.test_contrats_api import _as, _create

KEY = "CTR-PUBLIE"
_MANIFEST = """cle: CTR-PUBLIE
nom: Contrat de test
format: fichiers
versions:
- version: '1.0'
  contenu: fichiers/1.0.yaml
  note: Première diffusion.
  mis_a_jour_le: '2026-12-08T10:00:00+00:00'
- version: '1.1'
  contenu: fichiers/1.1.yaml
  mis_a_jour_le: '2026-12-09T08:30:00+00:00'
documents:
- cle: guide
  sujet: Guide d'échange
- cle: nouveautes
  sujet: Nouveautés de la 1.1
  version: '1.1'
"""
_CONTENT = """parties:
- cle: partie-a
  nom: Partie A
fichiers:
- cle: fichier-a
  nom: FICHIER_A
  emetteurs:
  - partie-a
  forme:
    type: separateur
    separateur: ;
    encodage: utf-8
  colonnes:
  - nom: Identifiant
    type: texte
    obligation: obligatoire
"""


@pytest.fixture
async def space(app: FastAPI, client: AsyncClient, tmp_path: Path) -> ApiSpace:
    sp = await make_api_space(client, app, tmp_path)
    forge_edit(
        sp,
        {
            "contrats/tests.ctr-publie.contrat.yaml": _MANIFEST,
            "contrats/tests.ctr-publie.1.0.fichiers.yaml": _CONTENT,
            "contrats/tests.ctr-publie.1.1.fichiers.yaml": _CONTENT,
            "contrats/tests.ctr-publie.guide.document.md": "# Principes\n\nDépôt chaque jour.\n",
            "contrats/tests.ctr-publie.nouveautes.document.md": "Colonne ajoutée.\n",
        },
    )
    return sp


def _url(space: ApiSpace, rest: str = "") -> str:
    return f"{space.base}/contrats/{KEY}{rest}"


async def _pdf(client: AsyncClient, space: ApiSpace, version: str) -> Response:
    response = await client.get(_url(space, f"/versions/{version}/pdf"))
    assert response.status_code == 200, response.text
    return response


def _pages(pdf: bytes) -> list[str]:
    return [page.extract_text() for page in PdfReader(io.BytesIO(pdf)).pages]


def _refused(response: Response, status: int, code: str) -> None:
    assert (response.status_code, response.json().get("error")) == (status, code), response.text


# --- Critère 1 : un PDF par version, en pièce jointe, avec le contenu de la version ----------


async def test_pdf_d_une_version_publiee(space: ApiSpace) -> None:
    response = await _pdf(space.client, space, "1.0")
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"] == 'attachment; filename="ctr-publie-1.0.pdf"'
    assert response.content.startswith(b"%PDF-")
    text = "\n".join(_pages(response.content))
    assert "Contrat de test" in text and "Version 1.0" in text
    assert "FICHIER_A" in text and "Première diffusion." in text
    # Les documents sans version et ceux de la version, pas ceux d'une autre version.
    assert "Guide d'échange" in text and "Dépôt chaque jour." in text
    assert "Nouveautés de la 1.1" not in text
    assert "Brouillon" not in text
    later = "\n".join(_pages((await _pdf(space.client, space, "1.1")).content))
    assert "Nouveautés de la 1.1" in later and "Colonne ajoutée." in later


# --- Critères 5 et 6 : version figée identique, brouillon marqué sur chaque page -------------


async def test_une_ecriture_met_la_derniere_version_en_brouillon(space: ApiSpace) -> None:
    frozen = (await _pdf(space.client, space, "1.0")).content
    noted = await space.client.put(_url(space, "/versions/1.1/note"), json={"note": "Ajout."})
    assert noted.status_code == 200, noted.text
    draft = _pages((await _pdf(space.client, space, "1.1")).content)
    assert draft and all("Brouillon" in page for page in draft)
    assert "Ajout." in "\n".join(draft)
    again = (await _pdf(space.client, space, "1.0")).content
    assert again == frozen
    assert all("Brouillon" not in page for page in _pages(again))


async def test_un_document_modifie_dans_le_brouillon_marque_le_pdf(space: ApiSpace) -> None:
    written = await space.client.put(
        _url(space, "/documents/guide/texte"), json={"text": "Dépôt chaque heure.\n"}
    )
    assert written.status_code == 200, written.text
    pages = _pages((await _pdf(space.client, space, "1.0")).content)
    assert all("Brouillon" in page for page in pages)
    assert "Dépôt chaque heure." in "\n".join(pages)


# --- Critère 7 : qui lit le contrat télécharge le PDF ----------------------------------------


async def test_lecteur_du_contrat_seulement(app: FastAPI, space: ApiSpace) -> None:
    reader = await _as(app, "ana@example.org", ["spaces:read", "contrats:read"])
    outsider = await _as(app, "omar@example.org", ["spaces:read"])
    try:
        assert (await _pdf(reader, space, "1.0")).content.startswith(b"%PDF-")
        refused = await outsider.get(_url(space, "/versions/1.0/pdf"))
        assert refused.status_code == 403, refused.text
    finally:
        await reader.aclose()
        await outsider.aclose()


# --- Critère 8 : un format sans rendu est refusé, une version inconnue introuvable ------------
# (Le test retire le rendu d'Avro, pour rester juste quel que soit `WITHOUT_PDF` ; le format
# `messages`, déclaré sans PDF, a son propre test dans test_contrats_messages_api, ticket bd6228f5.)


async def test_contrat_d_api_et_version_inconnue(
    space: ApiSpace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delitem(RENDERERS, "avro")
    await _create(space, "CTR-API", "avro")
    _refused(
        await space.client.get(f"{space.base}/contrats/CTR-API/versions/v1/pdf"),
        422, "contract_pdf_unsupported",
    )  # fmt: skip
    _refused(await space.client.get(_url(space, "/versions/9.9/pdf")),
             404, "contract_version_not_found")  # fmt: skip
    _refused(await space.client.get(f"{space.base}/contrats/CTR-INCONNU/versions/1.0/pdf"),
             404, "contract_not_found")  # fmt: skip


# --- Le PDF d'un document seul (Gael, 24/12/2026) --------------------------------------------
# Un en-tête (sujet, contrat, version désignée, date) puis le markdown ; « Brouillon » sur
# chaque page quand le document est lu dans un brouillon non publié.


async def _document_pdf(client: AsyncClient, space: ApiSpace, document: str) -> Response:
    response = await client.get(_url(space, f"/documents/{document}/pdf"))
    assert response.status_code == 200, response.text
    return response


async def test_pdf_d_un_document_publie(space: ApiSpace) -> None:
    response = await _document_pdf(space.client, space, "guide")
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"] == 'attachment; filename="ctr-publie-guide.pdf"'
    text = "\n".join(_pages(response.content))
    assert "DOCUMENT DU CONTRAT" in text and "Guide d'échange" in text
    assert "Contrat de test" in text and KEY in text
    assert "Principes" in text and "Dépôt chaque jour." in text
    # La date du dernier commit publié qui touche le fichier du document.
    assert "Mise à jour le" in text and "UTC" in text
    assert "Brouillon" not in text and "Version du contrat" not in text
    # Un document qui désigne une version la nomme ; un autre document n'y entre pas.
    later = "\n".join(_pages((await _document_pdf(space.client, space, "nouveautes")).content))
    assert "Version du contrat" in later and "1.1" in later and "Colonne ajoutée." in later
    assert "Dépôt chaque jour." not in later


async def test_le_pdf_d_un_document_publie_est_le_meme_a_chaque_fois(space: ApiSpace) -> None:
    first = (await _document_pdf(space.client, space, "guide")).content
    assert (await _document_pdf(space.client, space, "guide")).content == first


async def test_un_document_modifie_ou_renomme_dans_le_brouillon_porte_brouillon(
    space: ApiSpace,
) -> None:
    written = await space.client.put(
        _url(space, "/documents/guide/texte"), json={"text": "Dépôt chaque heure.\n"}
    )
    assert written.status_code == 200, written.text
    pages = _pages((await _document_pdf(space.client, space, "guide")).content)
    assert pages and all("Brouillon" in page for page in pages)
    assert "Dépôt chaque heure." in "\n".join(pages)
    assert "Mise à jour le" not in "\n".join(pages)
    # Seul le sujet change (le manifeste est modifié, pas le fichier) : brouillon aussi.
    renamed = await space.client.patch(
        _url(space, "/documents/nouveautes"), json={"subject": "Ce qui change", "version": "1.1"}
    )
    assert renamed.status_code == 200, renamed.text
    pages = _pages((await _document_pdf(space.client, space, "nouveautes")).content)
    assert all("Brouillon" in page for page in pages) and "Ce qui change" in "\n".join(pages)


async def test_un_document_vide_et_un_document_indisponible(space: ApiSpace) -> None:
    emptied = await space.client.put(_url(space, "/documents/guide/texte"), json={"text": ""})
    assert emptied.status_code == 200, emptied.text
    assert "Document vide." in "\n".join(
        _pages((await _document_pdf(space.client, space, "guide")).content)
    )
    _refused(await space.client.get(_url(space, "/documents/inconnu/pdf")),
             404, "contract_document_not_found")  # fmt: skip
    forge_edit(
        space,
        {
            "contrats/tests.ctr-publie.contrat.yaml": _MANIFEST
            + "- cle: perdu\n  sujet: Fichier manquant\n"
        },
    )
    _refused(await space.client.get(_url(space, "/documents/perdu/pdf")),
             409, "contract_document_unavailable")  # fmt: skip


async def test_un_document_marque_depuis_raw_est_date_de_sa_collecte(
    app: FastAPI, space: ApiSpace
) -> None:
    await store_source_raw(app, space.space_id, "depot", {"docs/docs/README.md": "# Dépôt\n"})
    forge_edit(
        space,
        {
            "sources/depot/manifest.yaml": "slug: depot\ntype: git\n",
            "contrats/tests.ctr-publie.contrat.yaml": _MANIFEST
            + "- cle: readme\n  sujet: Lisez-moi\n  source: depot\n  chemin: docs/README.md\n",
        },
    )
    text = "\n".join(_pages((await _document_pdf(space.client, space, "readme")).content))
    assert "Lisez-moi" in text and "Dépôt" in text
    assert "Mise à jour le" in text and "UTC" in text and "Brouillon" not in text


async def test_pdf_d_un_document_pour_le_lecteur_du_contrat_seulement(
    app: FastAPI, space: ApiSpace
) -> None:
    reader = await _as(app, "ana@example.org", ["spaces:read", "contrats:read"])
    outsider = await _as(app, "omar@example.org", ["spaces:read"])
    try:
        assert (await _document_pdf(reader, space, "guide")).content.startswith(b"%PDF-")
        refused = await outsider.get(_url(space, "/documents/guide/pdf"))
        assert refused.status_code == 403, refused.text
    finally:
        await reader.aclose()
        await outsider.aclose()
